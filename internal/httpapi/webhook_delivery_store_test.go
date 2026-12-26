package httpapi

import (
	"context"
	"errors"
	"testing"
	"time"
)

type fakeWebhookDeliveryStore struct {
	job *WebhookDeliveryJob
	claimErr error
	completeErr error
	completed bool
	result WebhookDeliveryResult
	pruneCalls int
	pruneRetentionDays int
}

func (s *fakeWebhookDeliveryStore) ClaimNextWebhookDelivery(context.Context, string, string, time.Duration) (*WebhookDeliveryJob, error) {
	if s.claimErr != nil { return nil, s.claimErr }
	job := s.job
	s.job = nil
	return job, nil
}
func (s *fakeWebhookDeliveryStore) CompleteWebhookDelivery(_ context.Context, _, _, _ string, result WebhookDeliveryResult) error {
	s.completed, s.result = true, result
	return s.completeErr
}
func (s *fakeWebhookDeliveryStore) ListWebhookDeliveries(context.Context, string, string, string, *WebhookDeliveryCursor, int) ([]WebhookDelivery, error) {
	return nil, nil
}
func (s *fakeWebhookDeliveryStore) GetWebhookDelivery(context.Context, string, string, string) (WebhookDeliveryDetail, error) {
	return WebhookDeliveryDetail{}, ErrNotFound
}
func (s *fakeWebhookDeliveryStore) ReplayWebhookDelivery(context.Context, string, string, string) (WebhookDelivery, error) {
	return WebhookDelivery{}, ErrNotFound
}
func (s *fakeWebhookDeliveryStore) PruneWebhookDeliveries(_ context.Context, _ string, retentionDays, _ int) (int64, error) {
	s.pruneCalls++
	s.pruneRetentionDays = retentionDays
	return 0, nil
}

type fixedWebhookSender struct {
	status int
	err error
	calls int
	event map[string]any
}
func (s *fixedWebhookSender) Send(_ context.Context, _, _, _ string, event map[string]any) (int, error) {
	s.calls++
	s.event = event
	return s.status, s.err
}

func TestWebhookDeliveryRetryDelayIsBoundedAndHonorsRetryAfter(t *testing.T) {
	for attempt := 1; attempt <= 8; attempt++ {
		base := 5 * time.Second * time.Duration(1<<(attempt-1))
		if base > maxWebhookDeliveryBackoff { base = maxWebhookDeliveryBackoff }
		got := webhookDeliveryRetryDelay(attempt, 0)
		if got < base*4/5 || got > base*6/5 {
			t.Fatalf("attempt %d jitter %s outside bounded range around %s", attempt, got, base)
		}
	}
	if got := webhookDeliveryRetryDelay(1, 30*time.Second); got < 30*time.Second {
		t.Fatalf("Retry-After must be a lower bound, got %s", got)
	}
	if got := webhookDeliveryRetryDelay(8, 2*maxWebhookDeliveryBackoff); got > maxWebhookDeliveryBackoff {
		t.Fatalf("retry delay exceeded hard cap: %s", got)
	}
}

func TestWebhookDeliveryWorkerPersistsSuccessAndRetryableFailure(t *testing.T) {
	secret := "0123456789abcdef0123456789abcdef"
	vault, err := NewWebhookSecretVault([]byte(secret))
	if err != nil { t.Fatal(err) }
	ciphertext, nonce, err := vault.Encrypt(secret)
	if err != nil { t.Fatal(err) }
	job := &WebhookDeliveryJob{
		TenantID: "11111111-1111-4111-8111-111111111111",
		DeliveryID: "22222222-2222-4222-8222-222222222222",
		EventID: "33333333-3333-4333-8333-333333333333",
		SubscriptionID: "44444444-4444-4444-8444-444444444444",
		AttemptID: "55555555-5555-4555-8555-555555555555",
		WorkerID: "66666666-6666-4666-8666-666666666666",
		AttemptNumber: 1, MaxAttempts: 8, EndpointURL: "https://hooks.example.com",
		KeyID: "whk_0123456789abcdef", SecretCiphertext: ciphertext, SecretNonce: nonce,
		Event: WebhookEvent{SchemaVersion: "1.0.0", ID: "33333333-3333-4333-8333-333333333333", DeliveryID: "22222222-2222-4222-8222-222222222222", EventType: "ingestion.created", OccurredAt: time.Now().UTC()},
	}
	store := &fakeWebhookDeliveryStore{job: job}
	sender := &fixedWebhookSender{status: 204}
	worker, err := NewWebhookDeliveryWorker(store, vault, sender, WebhookDeliveryWorkerConfig{
		WorkerID: job.WorkerID, PollInterval: time.Second, LeaseDuration: 10*time.Second,
	})
	if err != nil { t.Fatal(err) }
	processed, err := worker.RunOnce(context.Background(), job.TenantID)
	if err != nil || !processed { t.Fatalf("RunOnce success: processed=%v err=%v", processed, err) }
	if !store.completed || !store.result.Delivered || sender.calls != 1 {
		t.Fatalf("success was not committed: completed=%v result=%+v calls=%d", store.completed, store.result, sender.calls)
	}
	if sender.event["delivery_id"] != job.DeliveryID {
		t.Fatalf("stable delivery ID missing from signed event: %#v", sender.event)
	}

	job2 := *job
	job2.AttemptID = "77777777-7777-4777-8777-777777777777"
	store = &fakeWebhookDeliveryStore{job: &job2}
	sender = &fixedWebhookSender{status: 503, err: &WebhookSendError{Code: "WEBHOOK_REMOTE_REJECTED", StatusCode: 503, Retryable: true, RetryAfter: 15*time.Second}}
	worker, err = NewWebhookDeliveryWorker(store, vault, sender, WebhookDeliveryWorkerConfig{
		WorkerID: job.WorkerID, PollInterval: time.Second, LeaseDuration: 10*time.Second,
	})
	if err != nil { t.Fatal(err) }
	processed, err = worker.RunOnce(context.Background(), job.TenantID)
	if err != nil || !processed { t.Fatalf("RunOnce retryable: processed=%v err=%v", processed, err) }
	if !store.completed || store.result.Delivered || !store.result.Retryable || store.result.RetryAfter != 15*time.Second {
		t.Fatalf("retryable failure was not persisted: %+v", store.result)
	}
}

func TestWebhookDeliveryWorkerRunsTenantScopedRetentionPrune(t *testing.T) {
	store := &fakeWebhookDeliveryStore{}
	vault, err := NewWebhookSecretVault([]byte("0123456789abcdef0123456789abcdef"))
	if err != nil { t.Fatal(err) }
	worker, err := NewWebhookDeliveryWorker(store, vault, &fixedWebhookSender{}, WebhookDeliveryWorkerConfig{
		WorkerID: "66666666-6666-4666-8666-666666666666",
		PollInterval: 100*time.Millisecond, RetentionDays: 30,
	})
	if err != nil { t.Fatal(err) }
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Millisecond)
	defer cancel()
	if err := worker.Run(ctx, []string{"11111111-1111-4111-8111-111111111111"}); err != nil {
		t.Fatalf("worker should stop cleanly on context cancellation: %v", err)
	}
	if store.pruneCalls != 1 || store.pruneRetentionDays != 30 {
		t.Fatalf("worker did not apply tenant retention policy: calls=%d days=%d", store.pruneCalls, store.pruneRetentionDays)
	}
}

func TestWebhookDeliveryWorkerValidatesRetentionPolicy(t *testing.T) {
	vault, err := NewWebhookSecretVault([]byte("0123456789abcdef0123456789abcdef"))
	if err != nil { t.Fatal(err) }
	base := WebhookDeliveryWorkerConfig{WorkerID: "66666666-6666-4666-8666-666666666666"}
	worker, err := NewWebhookDeliveryWorker(&fakeWebhookDeliveryStore{}, vault, &fixedWebhookSender{}, base)
	if err != nil { t.Fatal(err) }
	if worker.retentionDays != 90 { t.Fatalf("default retention should be 90 days, got %d", worker.retentionDays) }
	for _, days := range []int{-1, 3651} {
		config := base
		config.RetentionDays = days
		if _, err := NewWebhookDeliveryWorker(&fakeWebhookDeliveryStore{}, vault, &fixedWebhookSender{}, config); err == nil {
			t.Fatalf("retention %d should be rejected", days)
		}
	}
}

func TestWebhookDeliveryWorkerRejectsInvalidTenantAndLeaseLoss(t *testing.T) {
	if _, err := NewWebhookDeliveryWorker(&fakeWebhookDeliveryStore{}, nil, &fixedWebhookSender{}, WebhookDeliveryWorkerConfig{}); err == nil {
		t.Fatal("worker must require a secret vault")
	}
	vault, err := NewWebhookSecretVault([]byte("0123456789abcdef0123456789abcdef"))
	if err != nil { t.Fatal(err) }
	worker, err := NewWebhookDeliveryWorker(&fakeWebhookDeliveryStore{}, vault, &fixedWebhookSender{}, WebhookDeliveryWorkerConfig{
		WorkerID: "66666666-6666-4666-8666-666666666666",
	})
	if err != nil { t.Fatal(err) }
	if err := worker.Run(context.Background(), []string{"not-a-tenant"}); err == nil {
		t.Fatal("worker must reject malformed tenant allowlist")
	}
	store := &fakeWebhookDeliveryStore{job: &WebhookDeliveryJob{
		TenantID: "11111111-1111-4111-8111-111111111111",
		DeliveryID: "22222222-2222-4222-8222-222222222222",
		EventID: "33333333-3333-4333-8333-333333333333",
		SubscriptionID: "44444444-4444-4444-8444-444444444444",
		AttemptID: "55555555-5555-4555-8555-555555555555",
		WorkerID: "66666666-6666-4666-8666-666666666666",
	}}
	store.completeErr = ErrLeaseLost
	worker, err = NewWebhookDeliveryWorker(store, vault, &fixedWebhookSender{status: 204}, WebhookDeliveryWorkerConfig{
		WorkerID: "66666666-6666-4666-8666-666666666666",
	})
	if err != nil { t.Fatal(err) }
	processed, err := worker.RunOnce(context.Background(), store.job.TenantID)
	if err != nil || !processed || !errors.Is(store.completeErr, ErrLeaseLost) {
		t.Fatalf("lease loss should be treated as a stale worker outcome: processed=%v err=%v", processed, err)
	}
}
