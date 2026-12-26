package httpapi

import (
	"bytes"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"sort"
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
	if err != nil { return nil, err }
	aead, err := cipher.NewGCM(block)
	if err != nil { return nil, err }
	return &WebhookSecretVault{aead: aead}, nil
}

func NewWebhookSecretVaultFromBase64(value string) (*WebhookSecretVault, error) {
	key, err := base64.StdEncoding.DecodeString(strings.TrimSpace(value))
	if err != nil { return nil, fmt.Errorf("webhook encryption key must be base64 encoded") }
	return NewWebhookSecretVault(key)
}

func (v *WebhookSecretVault) Encrypt(secret string) (ciphertext, nonce []byte, err error) {
	if v == nil || v.aead == nil { return nil, nil, fmt.Errorf("webhook secret vault is not configured") }
	nonce = make([]byte, v.aead.NonceSize())
	if _, err := rand.Read(nonce); err != nil { return nil, nil, err }
	ciphertext = v.aead.Seal(nil, nonce, []byte(secret), []byte("voxpipe-webhook-secret-v1"))
	return ciphertext, nonce, nil
}

func (v *WebhookSecretVault) Decrypt(ciphertext, nonce []byte) (string, error) {
	if v == nil || v.aead == nil { return "", fmt.Errorf("webhook secret vault is not configured") }
	if len(nonce) != v.aead.NonceSize() { return "", fmt.Errorf("webhook secret nonce is invalid") }
	plain, err := v.aead.Open(nil, nonce, ciphertext, []byte("voxpipe-webhook-secret-v1"))
	if err != nil { return "", fmt.Errorf("webhook secret cannot be decrypted") }
	return string(plain), nil
}

func newWebhookSecret() (string, error) {
	value := make([]byte, 32)
	if _, err := rand.Read(value); err != nil { return "", err }
	return base64.RawURLEncoding.EncodeToString(value), nil
}

func canonicalWebhookBytes(event map[string]any) ([]byte, error) {
	var buffer bytes.Buffer
	encoder := json.NewEncoder(&buffer)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(event); err != nil { return nil, fmt.Errorf("event must contain finite JSON values") }
	return bytes.TrimSuffix(buffer.Bytes(), []byte("\n")), nil
}

func signWebhookEvent(event map[string]any, secret string, timestamp int64) (string, error) {
	if len(secret) < 32 { return "", fmt.Errorf("webhook secret is invalid") }
	if timestamp < 0 { return "", fmt.Errorf("webhook timestamp is invalid") }
	body, err := canonicalWebhookBytes(event)
	if err != nil { return "", err }
	message := append([]byte(fmt.Sprintf("%d.", timestamp)), body...)
	mac := hmac.New(sha256.New, []byte(secret))
	if _, err := mac.Write(message); err != nil { return "", err }
	return "v1=" + fmt.Sprintf("%x", mac.Sum(nil)), nil
}

type WebhookIPResolver interface {
	LookupIPAddr(context.Context, string) ([]net.IPAddr, error)
}

type systemWebhookResolver struct{}

func (systemWebhookResolver) LookupIPAddr(ctx context.Context, host string) ([]net.IPAddr, error) {
	return net.DefaultResolver.LookupIPAddr(ctx, host)
}

func isPublicWebhookIP(raw string) bool {
	parsed, err := netip.ParseAddr(strings.Split(raw, "%")[0])
	if err != nil { return false }
	parsed = parsed.Unmap()
	return parsed.IsGlobalUnicast() && !parsed.IsPrivate() && !parsed.IsLoopback() &&
		!parsed.IsLinkLocalUnicast() && !parsed.IsLinkLocalMulticast() &&
		!parsed.IsMulticast() && !parsed.IsUnspecified()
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
		if r > 127 { return nil, nil, fmt.Errorf("internationalized destination hostnames are not supported") }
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
	if len(result) == 0 { return nil, nil, fmt.Errorf("destination has no public address") }
	sort.Strings(result)
	parsed.Host = host
	if parsed.Port() != "" { parsed.Host = net.JoinHostPort(host, "443") }
	return parsed, result, nil
}

type WebhookSender interface {
	Send(context.Context, string, string, string, map[string]any) (int, error)
}

type PinnedWebhookSender struct {
	Resolver WebhookIPResolver
	Timeout  time.Duration
}

func (s PinnedWebhookSender) Send(ctx context.Context, destination, keyID, secret string, event map[string]any) (int, error) {
	parsed, addresses, err := validateWebhookDestination(ctx, destination, s.Resolver)
	if err != nil { return 0, err }
	body, err := canonicalWebhookBytes(event)
	if err != nil { return 0, err }
	timestamp := time.Now().UTC().Unix()
	signature, err := signWebhookEvent(event, secret, timestamp)
	if err != nil { return 0, err }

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
				if dialErr == nil { return connection, nil }
				lastErr = dialErr
			}
			if lastErr == nil { lastErr = errors.New("no validated destination address") }
			return nil, lastErr
		},
	}
	defer transport.CloseIdleConnections()
	timeout := s.Timeout
	if timeout <= 0 || timeout > 30*time.Second { timeout = 10 * time.Second }
	client := &http.Client{
		Transport: transport,
		Timeout: timeout,
		CheckRedirect: func(_ *http.Request, _ []*http.Request) error { return http.ErrUseLastResponse },
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, destination, bytes.NewReader(body))
	if err != nil { return 0, fmt.Errorf("webhook request could not be created") }
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("User-Agent", "VoxPipe-Webhooks/1.0")
	request.Header.Set("X-VoxPipe-Timestamp", fmt.Sprintf("%d", timestamp))
	request.Header.Set("X-VoxPipe-Signature", signature)
	request.Header.Set("X-VoxPipe-Key-Id", keyID)
	if eventID, ok := event["event_id"].(string); ok { request.Header.Set("X-VoxPipe-Event-Id", eventID) }
	if eventType, ok := event["event_type"].(string); ok { request.Header.Set("X-VoxPipe-Event-Type", eventType) }
	response, err := client.Do(request)
	if err != nil { return 0, fmt.Errorf("webhook destination could not be reached securely") }
	defer response.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(response.Body, 4096))
	if response.StatusCode >= 300 && response.StatusCode < 400 {
		return response.StatusCode, fmt.Errorf("webhook redirects are not permitted")
	}
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return response.StatusCode, fmt.Errorf("webhook endpoint returned a non-success status")
	}
	return response.StatusCode, nil
}
