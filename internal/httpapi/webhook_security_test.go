package httpapi

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/netip"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

type staticWebhookResolver struct {
	addresses []net.IPAddr
	err       error
}

func (r staticWebhookResolver) LookupIPAddr(context.Context, string) ([]net.IPAddr, error) {
	return append([]net.IPAddr(nil), r.addresses...), r.err
}

type memoryWebhookReplayGuard struct {
	mu      sync.Mutex
	claimed map[string]time.Time
}

func (g *memoryWebhookReplayGuard) Claim(_ context.Context, eventID string, expiresAt time.Time) (bool, error) {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.claimed == nil {
		g.claimed = make(map[string]time.Time)
	}
	if expiry, exists := g.claimed[eventID]; exists && expiry.After(time.Now()) {
		return false, nil
	}
	g.claimed[eventID] = expiresAt
	return true, nil
}

func TestWebhookSecretVaultEncryptsAndAuthenticates(t *testing.T) {
	vault, err := NewWebhookSecretVault([]byte(strings.Repeat("k", 32)))
	if err != nil {
		t.Fatal(err)
	}
	ciphertext, nonce, err := vault.Encrypt("secret-value")
	if err != nil {
		t.Fatal(err)
	}
	plain, err := vault.Decrypt(ciphertext, nonce)
	if err != nil || plain != "secret-value" {
		t.Fatalf("decrypt: %q, %v", plain, err)
	}
	ciphertext[0] ^= 0xff
	if _, err := vault.Decrypt(ciphertext, nonce); err == nil {
		t.Fatal("tampered ciphertext was accepted")
	}
	if _, err := vault.Decrypt([]byte("bad"), []byte("short")); err == nil {
		t.Fatal("invalid nonce was accepted")
	}
}

func TestWebhookSignatureMatchesPublishedVector(t *testing.T) {
	event := map[string]any{
		"schema_version": "1.1.0",
		"event_id": "11111111-1111-4111-8111-111111111111",
		"delivery_id": "22222222-2222-4222-8222-222222222222",
		"event_type": "ingestion.created",
		"occurred_at": "2026-12-26T10:00:00Z",
	}
	signature, err := signWebhookEvent(event, "0123456789abcdef0123456789abcdef", 1800000000)
	if err != nil {
		t.Fatal(err)
	}
	const expected = "v1=b10b8a4d8dbffc5f57eaa0f612b4383782a3cec642b03181c789fd7e5206ca28"
	if signature != expected {
		t.Fatalf("signature vector changed: got %s want %s", signature, expected)
	}
}

func TestWebhookCanonicalSignatureIsDeterministic(t *testing.T) {
	first := map[string]any{"event_id": "11111111-1111-4111-8111-111111111111", "event_type": "ingestion.created", "data": map[string]any{"z": 2, "a": 1}}
	second := map[string]any{"data": map[string]any{"a": 1, "z": 2}, "event_type": "ingestion.created", "event_id": "11111111-1111-4111-8111-111111111111"}
	firstBytes, err := canonicalWebhookBytes(first)
	if err != nil {
		t.Fatal(err)
	}
	secondBytes, err := canonicalWebhookBytes(second)
	if err != nil {
		t.Fatal(err)
	}
	if string(firstBytes) != string(secondBytes) {
		t.Fatalf("canonical JSON differs: %s != %s", firstBytes, secondBytes)
	}
	firstSignature, err := signWebhookEvent(first, strings.Repeat("s", 32), 1800000000)
	if err != nil {
		t.Fatal(err)
	}
	secondSignature, err := signWebhookEvent(second, strings.Repeat("s", 32), 1800000000)
	if err != nil {
		t.Fatal(err)
	}
	if firstSignature != secondSignature {
		t.Fatal("equivalent event maps produced different signatures")
	}
}

func TestVerifyWebhookDeliveryRequiresStableDeliveryAndIdempotencyHeaders(t *testing.T) {
	secret := "0123456789abcdef0123456789abcdef"
	now := time.Now().UTC().Truncate(time.Second)
	event := map[string]any{
		"schema_version": "1.1.0",
		"event_id": "11111111-1111-4111-8111-111111111111",
		"delivery_id": "22222222-2222-4222-8222-222222222222",
		"event_type": "ingestion.created",
		"occurred_at": now.Format(time.RFC3339Nano),
	}
	timestamp := strconv.FormatInt(now.Unix(), 10)
	signature, err := signWebhookEvent(event, secret, now.Unix())
	if err != nil { t.Fatal(err) }
	guard := &memoryWebhookReplayGuard{}
	verify := func(deliveryHeader, idempotencyHeader string) error {
		return VerifyWebhookDelivery(context.Background(), event, secret, timestamp, signature,
			event["event_id"].(string), event["event_type"].(string), now, guard, deliveryHeader, idempotencyHeader)
	}
	if err := verify(event["delivery_id"].(string), event["delivery_id"].(string)); err != nil {
		t.Fatalf("matching stable delivery and idempotency headers should pass: %v", err)
	}
	if err := verify(event["delivery_id"].(string), event["delivery_id"].(string)); !errors.Is(err, ErrWebhookReplay) {
		t.Fatalf("duplicate event/delivery identity must be rejected, got %v", err)
	}
	guard = &memoryWebhookReplayGuard{}
	if err := verify(event["delivery_id"].(string), "99999999-9999-4999-8999-999999999999"); err != ErrWebhookSignature {
		t.Fatalf("mismatched Idempotency-Key must be rejected, got %v", err)
	}
	guard = &memoryWebhookReplayGuard{}
	if err := verify(event["delivery_id"].(string), ""); err != ErrWebhookSignature {
		t.Fatalf("missing Idempotency-Key must be rejected for durable deliveries, got %v", err)
	}
}

func TestVerifyWebhookDeliveryRejectsReplayAndStaleTimestamp(t *testing.T) {
	now := time.Unix(1800000000, 0).UTC()
	secret := strings.Repeat("s", 32)
	event := map[string]any{
		"schema_version": webhookEventSchemaVersion,
		"event_id": "11111111-1111-4111-8111-111111111111",
		"event_type": "ingestion.created",
		"occurred_at": now.Format(time.RFC3339Nano),
	}
	timestamp := now.Unix()
	signature, err := signWebhookEvent(event, secret, timestamp)
	if err != nil {
		t.Fatal(err)
	}
	guard := &memoryWebhookReplayGuard{}
	verify := func(ts int64, sig string, payload map[string]any) error {
		return VerifyWebhookDelivery(context.Background(), payload, secret, strconv.FormatInt(ts, 10), sig,
			"11111111-1111-4111-8111-111111111111", "ingestion.created", now, guard)
	}
	if err := verify(timestamp, signature, event); err != nil {
		t.Fatalf("first delivery rejected: %v", err)
	}
	if err := verify(timestamp, signature, event); !errors.Is(err, ErrWebhookReplay) {
		t.Fatalf("duplicate delivery should be rejected as replay, got %v", err)
	}
	staleSignature, err := signWebhookEvent(event, secret, now.Add(-webhookReplayWindow-time.Second).Unix())
	if err != nil {
		t.Fatal(err)
	}
	if err := verify(now.Add(-webhookReplayWindow-time.Second).Unix(), staleSignature, event); !errors.Is(err, ErrWebhookTimestamp) {
		t.Fatalf("stale timestamp should be rejected, got %v", err)
	}
	futureSignature, err := signWebhookEvent(event, secret, now.Add(webhookReplayWindow+time.Second).Unix())
	if err != nil {
		t.Fatal(err)
	}
	if err := verify(now.Add(webhookReplayWindow+time.Second).Unix(), futureSignature, event); !errors.Is(err, ErrWebhookTimestamp) {
		t.Fatalf("future timestamp should be rejected, got %v", err)
	}
}

func TestVerifyWebhookDeliveryRejectsTamperingAndHeaderMismatch(t *testing.T) {
	now := time.Unix(1800000000, 0).UTC()
	secret := strings.Repeat("s", 32)
	event := map[string]any{"event_id": "22222222-2222-4222-8222-222222222222", "event_type": "ingestion.created"}
	timestamp := now.Unix()
	signature, err := signWebhookEvent(event, secret, timestamp)
	if err != nil {
		t.Fatal(err)
	}
	guard := &memoryWebhookReplayGuard{}
	tampered := map[string]any{"event_id": event["event_id"], "event_type": event["event_type"], "extra": "changed"}
	if err := VerifyWebhookDelivery(context.Background(), tampered, secret, strconv.FormatInt(timestamp, 10), signature,
		"22222222-2222-4222-8222-222222222222", "ingestion.created", now, guard); !errors.Is(err, ErrWebhookSignature) {
		t.Fatalf("tampered body should be rejected, got %v", err)
	}
	if err := VerifyWebhookDelivery(context.Background(), event, secret, strconv.FormatInt(timestamp, 10), signature,
		"33333333-3333-4333-8333-333333333333", "ingestion.created", now, guard); !errors.Is(err, ErrWebhookSignature) {
		t.Fatalf("mismatched event ID header should be rejected, got %v", err)
	}
	if err := VerifyWebhookDelivery(context.Background(), event, secret, strconv.FormatInt(timestamp, 10), signature,
		"22222222-2222-4222-8222-222222222222", "ingestion.failed", now, guard); !errors.Is(err, ErrWebhookSignature) {
		t.Fatalf("mismatched event type header should be rejected, got %v", err)
	}
}

func TestWebhookEventTypeAllowlistIsStrictAndDeterministic(t *testing.T) {
	values, err := normalizeWebhookEventTypes([]string{"ingestion.created", "asset.erasure_requested"})
	if err != nil {
		t.Fatal(err)
	}
	if values[0] != "asset.erasure_requested" || values[1] != "ingestion.created" {
		t.Fatalf("event types are not sorted: %#v", values)
	}
	for _, invalid := range [][]string{{"unknown.event"}, {"ingestion.created", "ingestion.created"}, make([]string, 11)} {
		if _, err := normalizeWebhookEventTypes(invalid); err == nil {
			t.Fatalf("invalid event types were accepted: %#v", invalid)
		}
	}
}

func TestWebhookDestinationBlocksPrivateAndSpecialUseAddresses(t *testing.T) {
	for _, address := range []string{
		"127.0.0.1", "10.0.0.1", "169.254.169.254", "100.64.0.1",
		"192.0.2.1", "198.18.0.1", "203.0.113.1", "240.0.0.1",
		"::1", "fc00::1", "fe80::1", "2001:db8::1", "2002::1", "3fff::1",
	} {
		if isPublicWebhookIP(address) {
			t.Errorf("non-public address was accepted: %s", address)
		}
	}
	for _, address := range []string{"8.8.8.8", "2606:4700:4700::1111"} {
		if !isPublicWebhookIP(address) {
			t.Errorf("public address was rejected: %s", address)
		}
	}
}

func TestValidateWebhookDestinationRejectsUnsafeURLsAndDNSAnswers(t *testing.T) {
	ctx := context.Background()
	publicResolver := staticWebhookResolver{addresses: []net.IPAddr{{IP: net.ParseIP("8.8.8.8")}}}
	if _, _, err := validateWebhookDestination(ctx, "https://hooks.example.com/events", publicResolver); err != nil {
		t.Fatalf("public HTTPS endpoint should pass: %v", err)
	}
	for _, destination := range []string{
		"http://hooks.example.com/events",
		"https://hooks.example.com:8443/events",
		"https://user:pass@hooks.example.com/events",
		"https://hooks.example.com/events#fragment",
		"https://localhost/events",
		"https://metadata.google.internal/events",
	} {
		if _, _, err := validateWebhookDestination(ctx, destination, publicResolver); err == nil {
			t.Errorf("unsafe endpoint was accepted: %s", destination)
		}
	}
	mixedResolver := staticWebhookResolver{addresses: []net.IPAddr{{IP: net.ParseIP("8.8.8.8")}, {IP: net.ParseIP("127.0.0.1")}}}
	if _, _, err := validateWebhookDestination(ctx, "https://hooks.example.com/events", mixedResolver); err == nil {
		t.Fatal("mixed public/private DNS answer was accepted")
	}
	if _, _, err := validateWebhookDestination(ctx, "https://hooks.example.com/events", staticWebhookResolver{}); err == nil {
		t.Fatal("empty DNS answer was accepted")
	}
	ipv6, addresses, err := validateWebhookDestination(ctx, "https://[2606:4700:4700::1111]/events", nil)
	if err != nil {
		t.Fatalf("public IPv6 literal should pass: %v", err)
	}
	if ipv6.String() != "https://[2606:4700:4700::1111]/events" || len(addresses) != 1 {
		t.Fatalf("IPv6 destination was not normalized safely: %s %#v", ipv6, addresses)
	}
}

func TestWebhookHTTPClientDoesNotFollowRedirects(t *testing.T) {
	client := newWebhookHTTPClient(&http.Transport{}, time.Second)
	err := client.CheckRedirect(&http.Request{}, []*http.Request{{}})
	if !errors.Is(err, http.ErrUseLastResponse) {
		t.Fatalf("redirect policy returned %v", err)
	}
}

func TestPinnedWebhookSenderRejectsPrivateResolutionBeforeDial(t *testing.T) {
	sender := PinnedWebhookSender{Resolver: staticWebhookResolver{addresses: []net.IPAddr{{IP: net.ParseIP("169.254.169.254")}}}}
	_, err := sender.Send(context.Background(), "https://hooks.example.com/events", "key", strings.Repeat("s", 32),
		map[string]any{"event_id": "11111111-1111-4111-8111-111111111111", "event_type": "webhook.test"})
	if err == nil {
		t.Fatal("sender attempted a non-public destination")
	}
}

func TestWebhookPrefixParsingUsesNetip(t *testing.T) {
	if !netip.MustParsePrefix("192.0.2.0/24").Contains(netip.MustParseAddr("192.0.2.1")) {
		t.Fatal("unexpected netip prefix behavior")
	}
}
