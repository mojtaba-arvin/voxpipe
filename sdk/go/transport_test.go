package voxpipe

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"os"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestTransportInjectsBearerAndRetriesIdempotentPost(t *testing.T) {
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if got := r.Header.Get("Authorization"); got != "Bearer test-token" { t.Errorf("authorization = %q", got) }
		if got := r.Header.Get("Idempotency-Key"); got != "stable-key" { t.Errorf("idempotency key = %q", got) }
		body, _ := io.ReadAll(r.Body)
		if string(body) != "payload" { t.Errorf("body = %q", body) }
		if calls.Add(1) == 1 { w.Header().Set("Retry-After", "0"); w.WriteHeader(http.StatusServiceUnavailable); return }
		w.WriteHeader(http.StatusCreated)
	}))
	defer server.Close()
	client := NewHTTPClient(TokenSourceFunc(func(context.Context) (string, error) { return "test-token", nil }), RetryPolicy{MaxAttempts: 2, BaseDelay: time.Millisecond, MaxDelay: time.Millisecond})
	req, err := http.NewRequest(http.MethodPost, server.URL, strings.NewReader("payload"))
	if err != nil { t.Fatal(err) }
	req.Header.Set("Idempotency-Key", "stable-key")
	resp, err := client.Do(req)
	if err != nil { t.Fatal(err) }
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusCreated || calls.Load() != 2 { t.Fatalf("status=%d calls=%d", resp.StatusCode, calls.Load()) }
}

func TestTransportDoesNotRetryNonIdempotentPost(t *testing.T) {
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { calls.Add(1); w.WriteHeader(http.StatusServiceUnavailable) }))
	defer server.Close()
	client := NewHTTPClient(TokenSourceFunc(func(context.Context) (string, error) { return "token", nil }), RetryPolicy{MaxAttempts: 4, BaseDelay: time.Millisecond, MaxDelay: time.Millisecond})
	req, _ := http.NewRequest(http.MethodPost, server.URL, strings.NewReader("payload"))
	resp, err := client.Do(req)
	if err != nil { t.Fatal(err) }
	_ = resp.Body.Close()
	if calls.Load() != 1 { t.Fatalf("non-idempotent POST retried %d times", calls.Load()) }
}

func TestAPIErrorFromResponsePreservesBody(t *testing.T) {
	payload, err := os.ReadFile("../../sdk/conformance/fixtures/error-forbidden.json")
	if err != nil { t.Fatal(err) }
	resp := &http.Response{StatusCode: http.StatusForbidden, Header: http.Header{"Retry-After": []string{"3"}}, Body: io.NopCloser(bytes.NewReader(payload))}
	got, err := APIErrorFromResponse(resp)
	if err != nil { t.Fatal(err) }
	if got.Code != "FORBIDDEN" || got.Message != "The authenticated principal lacks the required capability." || got.RetryAfter != 3*time.Second { t.Fatalf("unexpected API error: %#v", got) }
	var decoded map[string]any
	if err := json.NewDecoder(resp.Body).Decode(&decoded); err != nil { t.Fatalf("response body was not restored: %v", err) }
}

func TestWalkCursorPagesAndRejectsRepeatedCursor(t *testing.T) {
	var seen []int
	err := WalkCursorPages(context.Background(), 3, func(_ context.Context, cursor string) (CursorPage[int], error) {
		if cursor == "" { return CursorPage[int]{Items: []int{1}, NextCursor: "next", HasMore: true}, nil }
		return CursorPage[int]{Items: []int{2}}, nil
	}, func(v int) error { seen = append(seen, v); return nil })
	if err != nil { t.Fatal(err) }
	if len(seen) != 2 || seen[0] != 1 || seen[1] != 2 { t.Fatalf("items = %v", seen) }

	err = WalkCursorPages(context.Background(), 3, func(_ context.Context, _ string) (CursorPage[int], error) {
		return CursorPage[int]{NextCursor: "same", HasMore: true}, nil
	}, func(int) error { return nil })
	if err == nil || !strings.Contains(err.Error(), "repeated") { t.Fatalf("expected repeated cursor error, got %v", err) }
}

func TestWalkCursorPagesRequiresBoundedBudget(t *testing.T) {
	err := WalkCursorPages(context.Background(), 0, func(context.Context, string) (CursorPage[int], error) { return CursorPage[int]{}, nil }, func(int) error { return nil })
	if err == nil { t.Fatal("expected invalid page budget error") }
}

func TestAPIErrorRetryAfterIsCapped(t *testing.T) {
	payload := `{"code":"TEMPORARY_UNAVAILABLE","message":"retry later"}`
	resp := &http.Response{
		StatusCode: http.StatusServiceUnavailable,
		Header: http.Header{"Retry-After": []string{"999"}},
		Body: io.NopCloser(strings.NewReader(payload)),
	}
	got, err := APIErrorFromResponse(resp)
	if err != nil {
		t.Fatal(err)
	}
	if got.RetryAfter != maxAPIErrorRetryAfter {
		t.Fatalf("Retry-After = %s, want cap %s", got.RetryAfter, maxAPIErrorRetryAfter)
	}
}
