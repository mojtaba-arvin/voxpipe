package httpapi

import (
	"context"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/service/s3"
)

type fakeS3AudioClient struct {
	body      []byte
	headCalls int
	getCalls  int
}

func (f *fakeS3AudioClient) HeadObject(_ context.Context, _ *s3.HeadObjectInput, _ ...func(*s3.Options)) (*s3.HeadObjectOutput, error) {
	f.headCalls++
	return &s3.HeadObjectOutput{ContentLength: aws.Int64(int64(len(f.body)))}, nil
}

func (f *fakeS3AudioClient) GetObject(_ context.Context, _ *s3.GetObjectInput, _ ...func(*s3.Options)) (*s3.GetObjectOutput, error) {
	f.getCalls++
	return &s3.GetObjectOutput{Body: io.NopCloser(strings.NewReader(string(f.body)))}, nil
}

func TestValidDurableAudioObjectKeyIsStrictlyTenantAssetScoped(t *testing.T) {
	tenantID := "11111111-1111-4111-8111-111111111111"
	assetID := "22222222-2222-4222-8222-222222222222"
	valid := "tenant/" + tenantID + "/assets/" + assetID + "/source"
	if !validDurableAudioObjectKey(valid) {
		t.Fatal("canonical durable tenant/asset key was rejected")
	}
	for _, invalid := range []string{
		"/" + valid,
		"tenant/../assets/" + assetID + "/source",
		"tenant/" + tenantID + "/assets/" + assetID + "/../source",
		"tenant/" + tenantID + "/assets/" + assetID + "/source/child",
		"staging/v1/" + tenantID + "/" + assetID + "/source",
		"tenant\\" + tenantID + "/assets/" + assetID + "/source",
	} {
		if validDurableAudioObjectKey(invalid) {
			t.Fatalf("unsafe object key accepted: %q", invalid)
		}
	}
}

func TestLocalAudioReaderStreamsOnlyRegularNonSymlinkObjects(t *testing.T) {
	root := t.TempDir()
	tenantID := "11111111-1111-4111-8111-111111111111"
	assetID := "22222222-2222-4222-8222-222222222222"
	key := "tenant/" + tenantID + "/assets/" + assetID + "/source"
	path := filepath.Join(root, filepath.FromSlash(key))
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	payload := []byte("immutable audio fixture")
	if err := os.WriteFile(path, payload, 0600); err != nil {
		t.Fatal(err)
	}
	reader, err := NewLocalAudioReader(root)
	if err != nil {
		t.Fatalf("create local audio reader: %v", err)
	}
	if reader.Backend() != "local" {
		t.Fatalf("backend = %q", reader.Backend())
	}
	size, err := reader.Head(context.Background(), key)
	if err != nil || size != int64(len(payload)) {
		t.Fatalf("head size=%d err=%v", size, err)
	}
	body, err := reader.Open(context.Background(), key)
	if err != nil {
		t.Fatal(err)
	}
	read, err := io.ReadAll(body)
	_ = body.Close()
	if err != nil || string(read) != string(payload) {
		t.Fatalf("read object=%q err=%v", read, err)
	}
	if _, err := reader.Head(context.Background(), "../escape"); err == nil {
		t.Fatal("path traversal key was accepted")
	}

	outside := t.TempDir()
	if err := os.WriteFile(filepath.Join(outside, "source"), payload, 0600); err != nil {
		t.Fatal(err)
	}
	linkRoot := t.TempDir()
	linkPath := filepath.Join(linkRoot, "tenant", tenantID, "assets", assetID)
	if err := os.MkdirAll(filepath.Dir(linkPath), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, linkPath); err != nil {
		t.Fatal(err)
	}
	linkReader, err := NewLocalAudioReader(linkRoot)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := linkReader.Head(context.Background(), key); err == nil {
		t.Fatal("symlinked asset directory was accepted")
	}
}

func TestS3AudioReaderUsesOnlyTenantDurableKeys(t *testing.T) {
	client := &fakeS3AudioClient{body: []byte("s3 audio bytes")}
	reader, err := NewS3AudioReader(client, "voxpipe-test", time.Second)
	if err != nil {
		t.Fatal(err)
	}
	key := "tenant/11111111-1111-4111-8111-111111111111/assets/22222222-2222-4222-8222-222222222222/source"
	size, err := reader.Head(context.Background(), key)
	if err != nil || size != int64(len(client.body)) {
		t.Fatalf("S3 HEAD size=%d err=%v", size, err)
	}
	body, err := reader.Open(context.Background(), key)
	if err != nil {
		t.Fatal(err)
	}
	data, err := io.ReadAll(body)
	_ = body.Close()
	if err != nil || string(data) != string(client.body) {
		t.Fatalf("S3 GET body=%q err=%v", data, err)
	}
	if client.headCalls != 1 || client.getCalls != 1 || reader.Backend() != "s3_compatible" {
		t.Fatalf("unexpected S3 reader calls/backend: head=%d get=%d backend=%s", client.headCalls, client.getCalls, reader.Backend())
	}
	if _, err := reader.Head(context.Background(), "https://example.invalid/audio.wav"); err == nil {
		t.Fatal("caller-supplied URL was accepted as an object key")
	}
	if client.headCalls != 1 {
		t.Fatal("invalid object key reached S3 client")
	}
}
