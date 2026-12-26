package httpapi

import (
	"bytes"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"crypto/tls"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"time"
)

const webhookReplayWindow = 5 * time.Minute
const webhookRotationOverlap = 5 * time.Minute

type WebhookSecretVault struct {
	aead cipher.AEAD
}

func NewWebhookSecretVault(key []byte) (*WebhookSecretVault, error) {
	if len(key) != 32 {
		return nil, fmt.Errorf("webhook encryption key must be exactly 32 bytes")
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	aead, err := cipher.NewGCM(block)
	if err != nil {
		return nil, err
	}
	return &WebhookSecretVault{aead: aead}, nil
}

func NewWebhookSecretVaultFromBase64(value string) (*WebhookSecretVault, error) {
	key, err := base64.StdEncoding.DecodeString(strings.TrimSpace(value))
	if err != nil {
		return nil, fmt.Errorf("webhook encryption key must be base64 encoded")
	}
	return NewWebhookSecretVault(key)
}

func (v *WebhookSecretVault) Encrypt(secret string) (ciphertext, nonce []byte, err error) {
	if v == nil || v.aead == nil {
		return nil, nil, fmt.Errorf("webhook secret vault is not configured")
	}
	nonce = make([]byte, v.aead.NonceSize())
	if _, err := rand.Read(nonce); err != nil {
		return nil, nil, err
	}
	ciphertext = v.aead.Seal(nil, nonce, []byte(secret), []byte("voxpipe-webhook-secret-v1"))
	return ciphertext, nonce, nil
}

func (v *WebhookSecretVault) Decrypt(ciphertext, nonce []byte) (string, error) {
	if v == nil || v.aead == nil {
		return "", fmt.Errorf("webhook secret vault is not configured")
	}
	if len(nonce) != v.aead.NonceSize() {
		return "", fmt.Errorf("webhook secret nonce is invalid")
	}
	plain, err := v.aead.Open(nil, nonce, ciphertext, []byte("voxpipe-webhook-secret-v1"))
	if err != nil {
		return "", fmt.Errorf("webhook secret cannot be decrypted")
	}
	return string(plain), nil
}

func newWebhookSecret() (string, error) {
	value := make([]byte, 32)
	if _, err := rand.Read(value); err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(value), nil
}

func canonicalWebhookBytes(event map[string]any) ([]byte, error) {
	var buffer bytes.Buffer
	encoder := json.NewEncoder(&buffer)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(event); err != nil {
		return nil, fmt.Errorf("event must contain finite JSON values")
	}
	return bytes.TrimSuffix(buffer.Bytes(), []byte("\n")), nil
}

func signWebhookEvent(event map[string]any, secret string, timestamp int64) (string, error) {
	if len(secret) < 32 {
		return "", fmt.Errorf("webhook secret is invalid")
	}
	if timestamp < 0 {
		return "", fmt.Errorf("webhook timestamp is invalid")
	}
	body, err := canonicalWebhookBytes(event)
	if err != nil {
		return "", err
	}
	message := append([]byte(fmt.Sprintf("%d.", timestamp)), body...)
	mac := hmac.New(sha256.New, []byte(secret))
	if _, err := mac.Write(message); err != nil {
		return "", err
	}
	return "v1=" + fmt.Sprintf("%x", mac.Sum(nil)), nil
}

type WebhookIPResolver interface {
	LookupIPAddr(context.Context, string) ([]net.IPAddr, error)
}

type systemWebhookResolver struct{}

func (systemWebhookResolver) LookupIPAddr(ctx context.Context, host string) ([]net.IPAddr, error) {
	return net.DefaultResolver.LookupIPAddr(ctx, host)
}

var webhookNonPublicPrefixes = []netip.Prefix{
	netip.MustParsePrefix("0.0.0.0/8"),
	netip.MustParsePrefix("100.64.0.0/10"),
	netip.MustParsePrefix("192.0.0.0/24"),
	netip.MustParsePrefix("192.0.2.0/24"),
	netip.MustParsePrefix("192.31.196.0/24"),
	netip.MustParsePrefix("192.52.193.0/24"),
	netip.MustParsePrefix("192.88.99.0/24"),
	netip.MustParsePrefix("192.175.48.0/24"),
	netip.MustParsePrefix("198.18.0.0/15"),
	netip.MustParsePrefix("198.51.100.0/24"),
	netip.MustParsePrefix("203.0.113.0/24"),
	netip.MustParsePrefix("240.0.0.0/4"),
	netip.MustParsePrefix("64:ff9b::/96"),
	netip.MustParsePrefix("64:ff9b:1::/48"),
	netip.MustParsePrefix("100::/64"),
	netip.MustParsePrefix("2001::/23"),
	netip.MustParsePrefix("2001:db8::/32"),
	netip.MustParsePrefix("2001:20::/28"),
	netip.MustParsePrefix("2002::/16"),
	netip.MustParsePrefix("3fff::/20"),
}

func isPublicWebhookIP(raw string) bool {
	parsed, err := netip.ParseAddr(strings.Split(raw, "%")[0])
	if err != nil {
		return false
	}
	parsed = parsed.Unmap()
	if !parsed.IsGlobalUnicast() || parsed.IsPrivate() || parsed.IsLoopback() ||
		parsed.IsLinkLocalUnicast() || parsed.IsLinkLocalMulticast() ||
		parsed.IsMulticast() || parsed.IsUnspecified() {
		return false
	}
	for _, prefix := range webhookNonPublicPrefixes {
		if prefix.Contains(parsed) {
			return false
		}
	}
	return true
}

var webhookEventTypes = []string{
	"asset.erasure_requested",
	"asset.erasure_completed",
	"asset.retention_deleted",
	"conversation.timeline.read",
	"conversation.timing_annotations.read",
	"evidence.excerpt.prepared",
	"evidence.excerpt.streamed",
	"evidence.resolve",
	"ingestion.cancelled",
	"ingestion.created",
	"ingestion.queued",
	"ingestion.state_transition",
	"speech.assessment.read",
	"structured_extraction.read",
	"structured_extraction.request",
	"transcript.result.read",
}

func allowedWebhookEventTypes() []string {
	return append([]string(nil), webhookEventTypes...)
}

func normalizeWebhookEventTypes(values []string) ([]string, error) {
	if len(values) < 1 || len(values) > 10 {
		return nil, fmt.Errorf("between 1 and 10 event types are required")
	}
	allowed := make(map[string]struct{}, len(webhookEventTypes))
	for _, value := range webhookEventTypes { allowed[value] = struct{}{} }
	seen := make(map[string]struct{}, len(values))
	result := make([]string, 0, len(values))
	for _, value := range values {
		if value == "" || strings.TrimSpace(value) != value {
			return nil, fmt.Errorf("event type is invalid")
		}
		if _, ok := allowed[value]; !ok {
			return nil, fmt.Errorf("event type is not supported")
		}
		if _, duplicate := seen[value]; duplicate {
			return nil, fmt.Errorf("event types must be unique")
		}
		seen[value] = struct{}{}
		result = append(result, value)
	}
	sort.Strings(result)
	return result, nil
}

var (
	ErrWebhookTimestamp = errors.New("webhook timestamp is outside the replay window")
	ErrWebhookSignature = errors.New("webhook signature is invalid")
	ErrWebhookReplay = errors.New("webhook event was already processed")
)

type WebhookReplayGuard interface {
	Claim(context.Context, string, time.Time) (bool, error)
}

// VerifyWebhookDelivery validates the timestamped HMAC and atomically claims the
// event ID. Consumers should back WebhookReplayGuard with a durable TTL store.
func VerifyWebhookDelivery(ctx context.Context, event map[string]any, secret, timestampHeader, signatureHeader, eventIDHeader, eventTypeHeader string, now time.Time, replayGuard WebhookReplayGuard, deliveryHeaders ...string) error {
	if replayGuard == nil {
		return fmt.Errorf("a replay guard is required")
	}
	timestamp, err := strconv.ParseInt(strings.TrimSpace(timestampHeader), 10, 64)
	if err != nil || timestamp < 0 {
		return ErrWebhookTimestamp
	}
	sentAt := time.Unix(timestamp, 0)
	if sentAt.Before(now.Add(-webhookReplayWindow)) || sentAt.After(now.Add(webhookReplayWindow)) {
		return ErrWebhookTimestamp
	}
	eventID, ok := event["event_id"].(string)
	if !ok || !isUUID(eventID) || eventIDHeader != eventID {
		return ErrWebhookSignature
	}
	eventType, ok := event["event_type"].(string)
	if !ok || eventType == "" || eventTypeHeader != eventType {
		return ErrWebhookSignature
	}
	replayKey := eventID
	eventDeliveryID, _ := event["delivery_id"].(string)
	schemaVersion, _ := event["schema_version"].(string)
	if (eventDeliveryID != "" && schemaVersion != "1.1.0") || (schemaVersion == "1.1.0" && eventDeliveryID == "") {
		return ErrWebhookSignature
	}
	providedDeliveryID := ""
	if len(deliveryHeaders) > 0 {
		providedDeliveryID = strings.TrimSpace(deliveryHeaders[0])
	}
	providedIdempotencyKey := ""
	if len(deliveryHeaders) > 1 {
		providedIdempotencyKey = strings.TrimSpace(deliveryHeaders[1])
	}
	if eventDeliveryID != "" || providedDeliveryID != "" || providedIdempotencyKey != "" {
		if !isUUID(eventDeliveryID) || providedDeliveryID != eventDeliveryID || providedIdempotencyKey != eventDeliveryID {
			return ErrWebhookSignature
		}
		replayKey = eventID + ":" + eventDeliveryID
	}
	expected, err := signWebhookEvent(event, secret, timestamp)
	if err != nil {
		return ErrWebhookSignature
	}
	provided := strings.TrimSpace(signatureHeader)
	if !strings.HasPrefix(provided, "v1=") {
		return ErrWebhookSignature
	}
	providedBytes, err := hex.DecodeString(strings.TrimPrefix(provided, "v1="))
	if err != nil {
		return ErrWebhookSignature
	}
	expectedBytes, err := hex.DecodeString(strings.TrimPrefix(expected, "v1="))
	if err != nil || len(providedBytes) != len(expectedBytes) || subtle.ConstantTimeCompare(providedBytes, expectedBytes) != 1 {
		return ErrWebhookSignature
	}
	claimed, err := replayGuard.Claim(ctx, replayKey, now.Add(webhookReplayWindow))
	if err != nil {
		return err
	}
	if !claimed {
		return ErrWebhookReplay
	}
	return nil
}

func validateWebhookDestination(ctx context.Context, destination string, resolver WebhookIPResolver) (*url.URL, []string, error) {
	if len(destination) == 0 || len(destination) > 2048 {
		return nil, nil, fmt.Errorf("destination URL is empty or too long")
	}
	parsed, err := url.Parse(destination)
	if err != nil || parsed.Scheme != "https" || parsed.Hostname() == "" ||
		parsed.User != nil || parsed.Fragment != "" || parsed.Opaque != "" ||
		(parsed.Port() != "" && parsed.Port() != "443") {
		return nil, nil, fmt.Errorf("destination must be HTTPS on port 443 without userinfo or fragment")
	}
	host := strings.TrimSuffix(strings.ToLower(parsed.Hostname()), ".")
	for _, r := range host {
		if r > 127 {
			return nil, nil, fmt.Errorf("internationalized destination hostnames are not supported")
		}
	}
	if host == "" || host == "localhost" || host == "metadata.google.internal" ||
		strings.HasSuffix(host, ".localhost") || strings.HasSuffix(host, ".local") ||
		strings.HasSuffix(host, ".internal") || strings.HasSuffix(host, ".test") ||
		strings.HasSuffix(host, ".invalid") || strings.HasSuffix(host, ".example") {
		return nil, nil, fmt.Errorf("destination hostname is not publicly routable")
	}

	addresses := make([]string, 0, 4)
	if literal, parseErr := netip.ParseAddr(host); parseErr == nil {
		addresses = append(addresses, literal.Unmap().String())
	} else {
		if resolver == nil { resolver = systemWebhookResolver{} }
		lookupCtx, cancel := context.WithTimeout(ctx, 3*time.Second)
		defer cancel()
		records, lookupErr := resolver.LookupIPAddr(lookupCtx, host)
		if lookupErr != nil || len(records) == 0 {
			return nil, nil, fmt.Errorf("destination hostname could not be resolved")
		}
		for _, record := range records {
			addresses = append(addresses, record.IP.String())
		}
	}
	unique := make(map[string]struct{}, len(addresses))
	result := make([]string, 0, len(addresses))
	for _, address := range addresses {
		if !isPublicWebhookIP(address) {
			return nil, nil, fmt.Errorf("destination resolves to a non-public address")
		}
		parsedAddress, _ := netip.ParseAddr(address)
		value := parsedAddress.Unmap().String()
		if _, exists := unique[value]; !exists {
			unique[value] = struct{}{}
			result = append(result, value)
		}
	}
	if len(result) == 0 {
		return nil, nil, fmt.Errorf("destination has no public address")
	}
	sort.Strings(result)
	port := parsed.Port()
	if strings.Contains(host, ":") { parsed.Host = "[" + host + "]" } else { parsed.Host = host }
	if port != "" {
		parsed.Host = net.JoinHostPort(host, "443")
	}
	return parsed, result, nil
}

type WebhookSender interface {
	Send(context.Context, string, string, string, map[string]any) (int, error)
}

type WebhookSendError struct {
	Code       string
	StatusCode int
	Retryable  bool
	RetryAfter time.Duration
}

func (e *WebhookSendError) Error() string {
	if e == nil || e.Code == "" {
		return "WEBHOOK_DELIVERY_FAILED"
	}
	return e.Code
}

func parseWebhookRetryAfter(value string, now time.Time) time.Duration {
	value = strings.TrimSpace(value)
	if value == "" {
		return 0
	}
	if seconds, err := strconv.Atoi(value); err == nil {
		if seconds <= 0 {
			return 0
		}
		delay := time.Duration(seconds) * time.Second
		if delay > maxWebhookDeliveryBackoff {
			return maxWebhookDeliveryBackoff
		}
		return delay
	}
	if parsed, err := http.ParseTime(value); err == nil {
		delay := parsed.Sub(now)
		if delay < 0 {
			return 0
		}
		if delay > maxWebhookDeliveryBackoff {
			return maxWebhookDeliveryBackoff
		}
		return delay
	}
	return 0
}

type PinnedWebhookSender struct {
	Resolver WebhookIPResolver
	Timeout  time.Duration
	Now      func() time.Time
}

func newWebhookHTTPClient(transport *http.Transport, timeout time.Duration) *http.Client {
	if timeout <= 0 || timeout > 30*time.Second {
		timeout = 10 * time.Second
	}
	return &http.Client{
		Transport: transport,
		Timeout: timeout,
		CheckRedirect: func(_ *http.Request, _ []*http.Request) error { return http.ErrUseLastResponse },
	}
}

func (s PinnedWebhookSender) Send(ctx context.Context, destination, keyID, secret string, event map[string]any) (int, error) {
	parsed, addresses, err := validateWebhookDestination(ctx, destination, s.Resolver)
	if err != nil {
		return 0, &WebhookSendError{Code: "WEBHOOK_DESTINATION_REJECTED"}
	}
	body, err := canonicalWebhookBytes(event)
	if err != nil {
		return 0, &WebhookSendError{Code: "WEBHOOK_EVENT_INVALID"}
	}
	now := time.Now
	if s.Now != nil {
		now = s.Now
	}
	timestamp := now().UTC().Unix()
	signature, err := signWebhookEvent(event, secret, timestamp)
	if err != nil {
		return 0, &WebhookSendError{Code: "WEBHOOK_SIGNATURE_FAILED"}
	}

	dialer := &net.Dialer{Timeout: 3 * time.Second, KeepAlive: 15 * time.Second}
	transport := &http.Transport{
		Proxy: nil,
		ForceAttemptHTTP2: true,
		DisableKeepAlives: true,
		TLSClientConfig: &tls.Config{MinVersion: tls.VersionTLS12, ServerName: parsed.Hostname()},
		DialContext: func(dialCtx context.Context, network, address string) (net.Conn, error) {
			host, port, splitErr := net.SplitHostPort(address)
			if splitErr != nil || !strings.EqualFold(host, parsed.Hostname()) || port != "443" {
				return nil, fmt.Errorf("webhook transport refused an unvalidated destination")
			}
			var lastErr error
			for _, ip := range addresses {
				connection, dialErr := dialer.DialContext(dialCtx, network, net.JoinHostPort(ip, "443"))
				if dialErr == nil {
					return connection, nil
				}
				lastErr = dialErr
			}
			if lastErr == nil {
				lastErr = errors.New("no validated destination address")
			}
			return nil, lastErr
		},
	}
	defer transport.CloseIdleConnections()
	client := newWebhookHTTPClient(transport, s.Timeout)
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, parsed.String(), bytes.NewReader(body))
	if err != nil {
		return 0, &WebhookSendError{Code: "WEBHOOK_REQUEST_INVALID"}
	}
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("User-Agent", "VoxPipe-Webhooks/1.0")
	request.Header.Set("X-VoxPipe-Timestamp", fmt.Sprintf("%d", timestamp))
	request.Header.Set("X-VoxPipe-Signature", signature)
	request.Header.Set("X-VoxPipe-Key-Id", keyID)
	if eventID, ok := event["event_id"].(string); ok && isUUID(eventID) {
		request.Header.Set("X-VoxPipe-Event-Id", eventID)
	}
	if eventType, ok := event["event_type"].(string); ok && eventType != "" {
		request.Header.Set("X-VoxPipe-Event-Type", eventType)
	}
	if deliveryID, ok := event["delivery_id"].(string); ok {
		if !isUUID(deliveryID) {
			return 0, &WebhookSendError{Code: "WEBHOOK_EVENT_INVALID"}
		}
		request.Header.Set("X-VoxPipe-Delivery-Id", deliveryID)
		request.Header.Set("Idempotency-Key", deliveryID)
	}
	response, err := client.Do(request)
	if err != nil {
		if ctx.Err() != nil {
			return 0, ctx.Err()
		}
		return 0, &WebhookSendError{Code: "WEBHOOK_NETWORK_ERROR", Retryable: true}
	}
	defer response.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(response.Body, 4096))
	if response.StatusCode >= 300 && response.StatusCode < 400 {
		return response.StatusCode, &WebhookSendError{Code: "WEBHOOK_REDIRECT_BLOCKED", StatusCode: response.StatusCode}
	}
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		retryable := response.StatusCode == http.StatusRequestTimeout ||
			response.StatusCode == http.StatusTooEarly ||
			response.StatusCode == http.StatusTooManyRequests ||
			response.StatusCode >= 500
		return response.StatusCode, &WebhookSendError{
			Code: "WEBHOOK_REMOTE_REJECTED", StatusCode: response.StatusCode,
			Retryable: retryable, RetryAfter: parseWebhookRetryAfter(response.Header.Get("Retry-After"), now()),
		}
	}
	return response.StatusCode, nil
}
