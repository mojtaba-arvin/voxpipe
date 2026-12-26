package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"time"
)

type WebhookDeliveryWorkerConfig struct {
	WorkerID      string
	PollInterval  time.Duration
	LeaseDuration time.Duration
	RetentionDays int
}

type WebhookDeliveryWorker struct {
	store         WebhookDeliveryWorkerStore
	vault         *WebhookSecretVault
	sender        WebhookSender
	workerID      string
	pollInterval  time.Duration
	leaseDuration time.Duration
	retentionDays int
}

func NewWebhookDeliveryWorker(store WebhookDeliveryWorkerStore, vault *WebhookSecretVault, sender WebhookSender, config WebhookDeliveryWorkerConfig) (*WebhookDeliveryWorker, error) {
	if store == nil || vault == nil || sender == nil {
		return nil, fmt.Errorf("webhook delivery worker dependencies are required")
	}
	if config.WorkerID == "" {
		value, err := newUUID()
		if err != nil {
			return nil, err
		}
		config.WorkerID = value
	}
	if !isUUID(config.WorkerID) {
		return nil, fmt.Errorf("webhook delivery worker ID must be a UUID")
	}
	if config.PollInterval == 0 {
		config.PollInterval = time.Second
	}
	if config.PollInterval < 100*time.Millisecond || config.PollInterval > 30*time.Second {
		return nil, fmt.Errorf("webhook delivery poll interval is outside the allowed range")
	}
	if config.LeaseDuration == 0 {
		config.LeaseDuration = 45 * time.Second
	}
	if config.LeaseDuration < minWebhookDeliveryLease || config.LeaseDuration > maxWebhookDeliveryLease {
		return nil, fmt.Errorf("webhook delivery lease duration is outside the allowed range")
	}
	if config.RetentionDays == 0 {
		config.RetentionDays = 90
	}
	if config.RetentionDays < 1 || config.RetentionDays > 3650 {
		return nil, fmt.Errorf("webhook delivery retention must be between 1 and 3650 days")
	}
	return &WebhookDeliveryWorker{
		store: store, vault: vault, sender: sender, workerID: config.WorkerID,
		pollInterval: config.PollInterval, leaseDuration: config.LeaseDuration,
		retentionDays: config.RetentionDays,
	}, nil
}

// Run processes only the explicit tenant allowlist. Each claim uses the
// tenant-scoped PostgresStore transaction and RLS policy; no global queue scan
// or BYPASSRLS database role is used.
func (w *WebhookDeliveryWorker) Run(ctx context.Context, tenantIDs []string) error {
	if len(tenantIDs) == 0 {
		return fmt.Errorf("at least one webhook worker tenant ID is required")
	}
	seen := make(map[string]struct{}, len(tenantIDs))
	for _, tenantID := range tenantIDs {
		if !isUUID(tenantID) {
			return fmt.Errorf("webhook worker tenant allowlist contains an invalid UUID")
		}
		if _, exists := seen[tenantID]; exists {
			return fmt.Errorf("webhook worker tenant allowlist contains duplicates")
		}
		seen[tenantID] = struct{}{}
	}
	log.Printf("webhook delivery worker started worker_id=%s tenant_count=%d retention_days=%d", w.workerID, len(tenantIDs), w.retentionDays)
	lastPruned := make(map[string]time.Time, len(tenantIDs))
	for {
		didWork := false
		for _, tenantID := range tenantIDs {
			if ctx.Err() != nil {
				return nil
			}
			if lastPruned[tenantID].IsZero() || time.Since(lastPruned[tenantID]) >= 24*time.Hour {
				pruned, pruneErr := w.store.PruneWebhookDeliveries(ctx, tenantID, w.retentionDays, 10000)
				if pruneErr != nil {
					if ctx.Err() != nil {
						return nil
					}
					return fmt.Errorf("prune terminal webhook deliveries for tenant: %w", pruneErr)
				}
				if pruned > 0 {
					log.Printf("webhook delivery retention pruned=%d retention_days=%d", pruned, w.retentionDays)
				}
				lastPruned[tenantID] = time.Now().UTC()
			}
			processed, err := w.RunOnce(ctx, tenantID)
			if err != nil {
				if ctx.Err() != nil {
					return nil
				}
				return err
			}
			didWork = didWork || processed
		}
		if didWork {
			continue
		}
		timer := time.NewTimer(w.pollInterval)
		select {
		case <-ctx.Done():
			timer.Stop()
			return nil
		case <-timer.C:
		}
	}
}

func (w *WebhookDeliveryWorker) RunOnce(ctx context.Context, tenantID string) (bool, error) {
	job, err := w.store.ClaimNextWebhookDelivery(ctx, tenantID, w.workerID, w.leaseDuration)
	if err != nil {
		return false, err
	}
	if job == nil {
		return false, nil
	}
	result := WebhookDeliveryResult{}
	secret, err := w.vault.Decrypt(job.SecretCiphertext, job.SecretNonce)
	if err != nil {
		result.ErrorCode = "WEBHOOK_SECRET_DECRYPT_FAILED"
	} else {
		encoded, marshalErr := json.Marshal(job.Event)
		if marshalErr != nil {
			result.ErrorCode = "WEBHOOK_EVENT_SERIALIZATION_FAILED"
		} else {
			var event map[string]any
			if unmarshalErr := json.Unmarshal(encoded, &event); unmarshalErr != nil {
				result.ErrorCode = "WEBHOOK_EVENT_SERIALIZATION_FAILED"
			} else {
				status, sendErr := w.sender.Send(ctx, job.EndpointURL, job.KeyID, secret, event)
				result.HTTPStatus = status
				if sendErr == nil {
					result.Delivered = status >= 200 && status < 300
					if !result.Delivered {
						result.ErrorCode = "WEBHOOK_REMOTE_REJECTED"
					}
				} else {
					if ctx.Err() != nil {
						// Leave the lease to expire. A replacement worker will
						// record the abandoned attempt and reuse the stable IDs.
						return true, ctx.Err()
					}
					var typed *WebhookSendError
					if errors.As(sendErr, &typed) {
						result.ErrorCode = typed.Code
						result.HTTPStatus = typed.StatusCode
						result.Retryable = typed.Retryable
						result.RetryAfter = typed.RetryAfter
					} else {
						result.ErrorCode = "WEBHOOK_DELIVERY_FAILED"
						result.Retryable = true
					}
				}
			}
		}
	}
	if ctx.Err() != nil {
		return true, ctx.Err()
	}
	if err := w.store.CompleteWebhookDelivery(ctx, tenantID, w.workerID, job.AttemptID, result); err != nil {
		if errors.Is(err, ErrLeaseLost) {
			log.Printf("webhook delivery lease lost delivery_id=%s attempt=%d", job.DeliveryID, job.AttemptNumber)
			return true, nil
		}
		return true, err
	}
	outcome := "retry_or_terminal_failure"
	if result.Delivered {
		outcome = "delivered"
	}
	log.Printf("webhook delivery completed delivery_id=%s event_id=%s attempt=%d outcome=%s error_code=%s http_status=%d",
		job.DeliveryID, job.EventID, job.AttemptNumber, outcome, result.ErrorCode, result.HTTPStatus)
	return true, nil
}
