package main

import (
	"context"
	"fmt"
	"log"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/mojtaba-arvin/voxpipe/internal/httpapi"
)

func main() {
	if len(os.Args) > 1 && os.Args[1] == "healthcheck" {
		if err := healthcheck(); err != nil {
			log.Fatal(err)
		}
		return
	}
	if err := run(); err != nil {
		log.Fatal(err)
	}
}

func healthcheck() error {
	dsn := strings.TrimSpace(os.Getenv("VOXPIPE_DATABASE_DSN"))
	if dsn == "" {
		return fmt.Errorf("VOXPIPE_DATABASE_DSN is required")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	store, err := httpapi.NewPostgresStore(ctx, dsn)
	if err != nil {
		return err
	}
	defer store.Close()
	return store.Ready(ctx)
}

func run() error {
	dsn := strings.TrimSpace(os.Getenv("VOXPIPE_DATABASE_DSN"))
	key := strings.TrimSpace(os.Getenv("VOXPIPE_WEBHOOK_ENCRYPTION_KEY"))
	tenantValue := strings.TrimSpace(os.Getenv("VOXPIPE_WEBHOOK_WORKER_TENANT_IDS"))
	if dsn == "" || key == "" || tenantValue == "" {
		return fmt.Errorf("database DSN, webhook encryption key and tenant allowlist are required")
	}
	tenantIDs := make([]string, 0)
	for _, value := range strings.Split(tenantValue, ",") {
		value = strings.TrimSpace(value)
		if value != "" {
			tenantIDs = append(tenantIDs, value)
		}
	}
	pollInterval, err := durationSecondsEnv("VOXPIPE_WEBHOOK_WORKER_POLL_INTERVAL_SECONDS", 1, 0.1, 30)
	if err != nil {
		return err
	}
	leaseDuration, err := durationSecondsEnv("VOXPIPE_WEBHOOK_WORKER_LEASE_SECONDS", 45, 5, 120)
	if err != nil {
		return err
	}
	retentionDays := 90
	if raw := strings.TrimSpace(os.Getenv("VOXPIPE_WEBHOOK_DELIVERY_RETENTION_DAYS")); raw != "" {
		retentionDays, err = strconv.Atoi(raw)
		if err != nil || retentionDays < 1 || retentionDays > 3650 {
			return fmt.Errorf("VOXPIPE_WEBHOOK_DELIVERY_RETENTION_DAYS must be between 1 and 3650")
		}
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	store, err := httpapi.NewPostgresStore(ctx, dsn)
	if err != nil {
		return err
	}
	defer store.Close()
	if err := store.Ready(ctx); err != nil {
		return err
	}
	vault, err := httpapi.NewWebhookSecretVaultFromBase64(key)
	if err != nil {
		return err
	}
	worker, err := httpapi.NewWebhookDeliveryWorker(store, vault, httpapi.PinnedWebhookSender{}, httpapi.WebhookDeliveryWorkerConfig{
		WorkerID: strings.TrimSpace(os.Getenv("VOXPIPE_WEBHOOK_WORKER_ID")),
		PollInterval: pollInterval, LeaseDuration: leaseDuration, RetentionDays: retentionDays,
	})
	if err != nil {
		return err
	}
	return worker.Run(ctx, tenantIDs)
}

func durationSecondsEnv(name string, fallback, minimum, maximum float64) (time.Duration, error) {
	value := strings.TrimSpace(os.Getenv(name))
	if value == "" {
		value = strconv.FormatFloat(fallback, 'f', -1, 64)
	}
	seconds, err := strconv.ParseFloat(value, 64)
	if err != nil || seconds < minimum || seconds > maximum {
		return 0, fmt.Errorf("%s must be between %.1f and %.0f seconds", name, minimum, maximum)
	}
	return time.Duration(seconds * float64(time.Second)), nil
}
