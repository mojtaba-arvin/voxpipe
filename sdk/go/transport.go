// Package voxpipe provides shared transport and error semantics for the generated clients.
package voxpipe

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"
)

// TokenSource supplies a bearer token for the current request. Implementations
// should obtain credentials from the caller's identity provider or secure store.
type TokenSource interface {
	Token(context.Context) (string, error)
}

// TokenSourceFunc adapts a function to TokenSource.
type TokenSourceFunc func(context.Context) (string, error)

func (f TokenSourceFunc) Token(ctx context.Context) (string, error) { return f(ctx) }

// RetryPolicy bounds retries and request duration. MaxAttempts includes the
// initial attempt; Timeout bounds the full request, including retries.
type RetryPolicy struct {
	MaxAttempts int
	BaseDelay   time.Duration
	MaxDelay    time.Duration
	Timeout     time.Duration
}

// DefaultRetryPolicy is deliberately small and bounded.
func DefaultRetryPolicy() RetryPolicy {
	return RetryPolicy{MaxAttempts: 3, BaseDelay: 100 * time.Millisecond, MaxDelay: 2 * time.Second, Timeout: 30 * time.Second}
}

// Transport injects bearer authentication and retries only operations that are
// safe by HTTP semantics or carry a stable Idempotency-Key.
type Transport struct {
	Base   http.RoundTripper
	Tokens TokenSource
	Retry  RetryPolicy
	Sleep  func(context.Context, time.Duration) error
}

func (t *Transport) RoundTrip(req *http.Request) (*http.Response, error) {
	if t.Tokens == nil {
		return nil, errors.New("voxpipe: token source is required")
	}
	base := t.Base
	if base == nil {
		base = http.DefaultTransport
	}
	policy := t.Retry
	if policy.MaxAttempts < 1 {
		policy.MaxAttempts = DefaultRetryPolicy().MaxAttempts
	}
	if policy.MaxAttempts > 5 {
		policy.MaxAttempts = 5
	}
	if policy.BaseDelay <= 0 {
		policy.BaseDelay = DefaultRetryPolicy().BaseDelay
	}
	if policy.MaxDelay <= 0 {
		policy.MaxDelay = DefaultRetryPolicy().MaxDelay
	}
	sleep := t.Sleep
	if sleep == nil {
		sleep = sleepContext
	}

	replayable := req.Body == nil || req.GetBody != nil
	retryableMethod := isRetrySafe(req.Method) || (req.Method == http.MethodPost && strings.TrimSpace(req.Header.Get("Idempotency-Key")) != "")
	attempts := 1
	if replayable && retryableMethod {
		attempts = policy.MaxAttempts
	}

	for attempt := 1; attempt <= attempts; attempt++ {
		current := req.Clone(req.Context())
		if attempt > 1 && req.Body != nil {
			body, err := req.GetBody()
			if err != nil {
				return nil, fmt.Errorf("voxpipe: recreate request body: %w", err)
			}
			current.Body = body
		}
		token, err := t.Tokens.Token(current.Context())
		if err != nil {
			return nil, fmt.Errorf("voxpipe: obtain bearer token: %w", err)
		}
		if strings.TrimSpace(token) == "" {
			return nil, errors.New("voxpipe: token source returned an empty token")
		}
		current.Header = req.Header.Clone()
		current.Header.Set("Authorization", "Bearer "+token)

		response, roundTripErr := base.RoundTrip(current)
		if roundTripErr != nil {
			if current.Context().Err() != nil {
				return nil, current.Context().Err()
			}
			if attempt == attempts {
				return nil, roundTripErr
			}
			if err := sleep(current.Context(), retryDelay(policy, attempt, "")); err != nil {
				return nil, err
			}
			continue
		}
		if !isRetryStatus(response.StatusCode) || attempt == attempts {
			return response, nil
		}
		delay := retryDelay(policy, attempt, response.Header.Get("Retry-After"))
		_ = response.Body.Close()
		if err := sleep(current.Context(), delay); err != nil {
			return nil, err
		}
	}
	return nil, errors.New("voxpipe: retry loop exhausted")
}

func isRetrySafe(method string) bool {
	switch method {
	case http.MethodGet, http.MethodHead, http.MethodOptions, http.MethodPut, http.MethodDelete:
		return true
	default:
		return false
	}
}

func isRetryStatus(status int) bool {
	switch status {
	case http.StatusRequestTimeout, 425, http.StatusTooManyRequests, http.StatusInternalServerError,
		http.StatusBadGateway, http.StatusServiceUnavailable, http.StatusGatewayTimeout:
		return true
	default:
		return false
	}
}

func retryDelay(policy RetryPolicy, attempt int, retryAfter string) time.Duration {
	if seconds, err := strconv.ParseInt(strings.TrimSpace(retryAfter), 10, 64); err == nil && seconds >= 0 {
		if seconds > int64(policy.MaxDelay/time.Second) {
			return policy.MaxDelay
		}
		return time.Duration(seconds) * time.Second
	}
	if at, err := http.ParseTime(retryAfter); err == nil {
		d := time.Until(at)
		if d < 0 {
			return 0
		}
		if d > policy.MaxDelay {
			return policy.MaxDelay
		}
		return d
	}
	d := policy.BaseDelay
	for i := 1; i < attempt && d < policy.MaxDelay; i++ {
		if d > policy.MaxDelay/2 {
			return policy.MaxDelay
		}
		d *= 2
	}
	if d > policy.MaxDelay {
		return policy.MaxDelay
	}
	return d
}

func sleepContext(ctx context.Context, delay time.Duration) error {
	if delay <= 0 {
		return ctx.Err()
	}
	timer := time.NewTimer(delay)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-timer.C:
		return nil
	}
}

// NewHTTPClient builds an HTTP client suitable for the generated OpenAPI clients.
func NewHTTPClient(tokens TokenSource, policy RetryPolicy) *http.Client {
	if policy.Timeout <= 0 {
		policy.Timeout = DefaultRetryPolicy().Timeout
	}
	return &http.Client{Transport: &Transport{Tokens: tokens, Retry: policy}, Timeout: policy.Timeout}
}

// APIError is the stable, payload-minimized representation of a VoxPipe API error.
type APIError struct {
	StatusCode int
	Code       string
	Message    string
	RequestID  string
	RetryAfter time.Duration
}

func (e *APIError) Error() string {
	if e == nil {
		return ""
	}
	return fmt.Sprintf("voxpipe API error (%d, %s): %s", e.StatusCode, e.Code, e.Message)
}

type errorEnvelope struct {
	Error struct {
		Code      string `json:"code"`
		Message   string `json:"message"`
		RequestID string `json:"request_id"`
	} `json:"error"`
}

// APIErrorFromResponse parses the documented error envelope and restores the
// response body so generated response decoders can still inspect it.
func APIErrorFromResponse(response *http.Response) (*APIError, error) {
	if response == nil {
		return nil, errors.New("voxpipe: nil response")
	}
	if response.StatusCode < 400 {
		return nil, errors.New("voxpipe: response is not an API error")
	}
	if response.Body == nil {
		return nil, errors.New("voxpipe: error response has no body")
	}
	body, err := io.ReadAll(io.LimitReader(response.Body, (1<<20)+1))
	if err != nil {
		return nil, fmt.Errorf("voxpipe: read error response: %w", err)
	}
	_ = response.Body.Close()
	response.Body = io.NopCloser(bytes.NewReader(body))
	if len(body) > 1<<20 {
		return nil, errors.New("voxpipe: error response exceeds 1 MiB")
	}
	var envelope errorEnvelope
	if err := json.Unmarshal(body, &envelope); err != nil {
		return nil, fmt.Errorf("voxpipe: decode API error envelope: %w", err)
	}
	if envelope.Error.Code == "" || envelope.Error.Message == "" {
		return nil, errors.New("voxpipe: API error envelope is missing code or message")
	}
	return &APIError{
		StatusCode: response.StatusCode,
		Code: envelope.Error.Code,
		Message: envelope.Error.Message,
		RequestID: envelope.Error.RequestID,
		RetryAfter: parseAPIErrorRetryAfter(response.Header.Get("Retry-After")),
	}, nil
}

const maxAPIErrorRetryAfter = 30 * time.Second

func parseAPIErrorRetryAfter(value string) time.Duration {
	value = strings.TrimSpace(value)
	if value == "" {
		return 0
	}
	if seconds, err := strconv.ParseInt(value, 10, 64); err == nil && seconds >= 0 {
		if seconds > int64(maxAPIErrorRetryAfter/time.Second) {
			return maxAPIErrorRetryAfter
		}
		return time.Duration(seconds) * time.Second
	}
	if at, err := http.ParseTime(value); err == nil {
		delay := time.Until(at)
		if delay <= 0 {
			return 0
		}
		if delay > maxAPIErrorRetryAfter {
			return maxAPIErrorRetryAfter
		}
		return delay
	}
	return 0
}
