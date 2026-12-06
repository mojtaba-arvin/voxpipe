package httpapi

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"errors"
	"fmt"
	"io"
	"strings"
	"testing"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/service/s3"
	"github.com/aws/aws-sdk-go-v2/service/s3/types"
	"github.com/aws/smithy-go"
)

type fakeS3StagingObject struct {
	body       []byte
	checksum   string
	metadata   map[string]string
	encryption types.ServerSideEncryption
	kmsKeyID   string
}

type fakeS3StagingClient struct {
	objects                  map[string]fakeS3StagingObject
	omitChecksum             bool
	versionListingSupported  bool
	versionListingError      error
	versionListingErrorAfter int
	versionListingCalls      int
	versionPages             []*s3.ListObjectVersionsOutput
	versions                 []types.ObjectVersion
	deleteMarkers            []types.DeleteMarkerEntry
	deleteObjectsError       bool
	deleteObjectsCalls       int
	deletedBatchSizes        []int
	deleteObjectCalls        int
}

func newFakeS3StagingClient() *fakeS3StagingClient {
	return &fakeS3StagingClient{objects: make(map[string]fakeS3StagingObject)}
}

func (f *fakeS3StagingClient) PutObject(_ context.Context, input *s3.PutObjectInput, _ ...func(*s3.Options)) (*s3.PutObjectOutput, error) {
	key := aws.ToString(input.Key)
	if _, exists := f.objects[key]; exists && aws.ToString(input.IfNoneMatch) == "*" {
		return nil, &smithy.GenericAPIError{Code: "PreconditionFailed", Message: "conditional write failed", Fault: smithy.FaultClient}
	}
	body, err := io.ReadAll(input.Body)
	if err != nil {
		return nil, err
	}
	if int64(len(body)) != aws.ToInt64(input.ContentLength) {
		return nil, fmt.Errorf("content length mismatch")
	}
	checksum := base64.StdEncoding.EncodeToString(sha256Bytes(body))
	if checksum != aws.ToString(input.ChecksumSHA256) {
		return nil, fmt.Errorf("provider checksum mismatch")
	}
	f.objects[key] = fakeS3StagingObject{
		body:       body,
		checksum:   checksum,
		metadata:   input.Metadata,
		encryption: input.ServerSideEncryption,
		kmsKeyID:   aws.ToString(input.SSEKMSKeyId),
	}
	return &s3.PutObjectOutput{}, nil
}

func (f *fakeS3StagingClient) HeadObject(_ context.Context, input *s3.HeadObjectInput, _ ...func(*s3.Options)) (*s3.HeadObjectOutput, error) {
	object, ok := f.objects[aws.ToString(input.Key)]
	if !ok {
		return nil, &smithy.GenericAPIError{Code: "NoSuchKey", Message: "not found", Fault: smithy.FaultClient}
	}
	output := &s3.HeadObjectOutput{
		ContentLength:        aws.Int64(int64(len(object.body))),
		Metadata:             object.metadata,
		ServerSideEncryption: object.encryption,
	}
	if object.kmsKeyID != "" {
		output.SSEKMSKeyId = aws.String(object.kmsKeyID)
	}
	if !f.omitChecksum {
		output.ChecksumSHA256 = aws.String(object.checksum)
	}
	return output, nil
}

func (f *fakeS3StagingClient) GetObject(_ context.Context, input *s3.GetObjectInput, _ ...func(*s3.Options)) (*s3.GetObjectOutput, error) {
	object, ok := f.objects[aws.ToString(input.Key)]
	if !ok {
		return nil, &smithy.GenericAPIError{Code: "NoSuchKey", Message: "not found", Fault: smithy.FaultClient}
	}
	output := &s3.GetObjectOutput{
		Body:                 io.NopCloser(bytes.NewReader(object.body)),
		ServerSideEncryption: object.encryption,
	}
	if object.kmsKeyID != "" {
		output.SSEKMSKeyId = aws.String(object.kmsKeyID)
	}
	return output, nil
}

func (f *fakeS3StagingClient) DeleteObject(_ context.Context, input *s3.DeleteObjectInput, _ ...func(*s3.Options)) (*s3.DeleteObjectOutput, error) {
	f.deleteObjectCalls++
	delete(f.objects, aws.ToString(input.Key))
	return &s3.DeleteObjectOutput{}, nil
}

func (f *fakeS3StagingClient) ListObjectVersions(
	_ context.Context,
	input *s3.ListObjectVersionsInput,
	_ ...func(*s3.Options),
) (*s3.ListObjectVersionsOutput, error) {
	f.versionListingCalls++
	if f.versionListingError != nil &&
		(f.versionListingErrorAfter == 0 || f.versionListingCalls > f.versionListingErrorAfter) {
		return nil, f.versionListingError
	}
	if !f.versionListingSupported {
		return nil, &smithy.GenericAPIError{Code: "NotImplemented", Message: "unsupported", Fault: smithy.FaultClient}
	}
	if len(f.versionPages) > 0 {
		page := f.versionPages[0]
		f.versionPages = f.versionPages[1:]
		return page, nil
	}
	prefix := aws.ToString(input.Prefix)
	output := &s3.ListObjectVersionsOutput{IsTruncated: aws.Bool(false)}
	for _, version := range f.versions {
		if version.Key != nil && strings.HasPrefix(aws.ToString(version.Key), prefix) {
			output.Versions = append(output.Versions, version)
		}
	}
	for _, marker := range f.deleteMarkers {
		if marker.Key != nil && strings.HasPrefix(aws.ToString(marker.Key), prefix) {
			output.DeleteMarkers = append(output.DeleteMarkers, marker)
		}
	}
	return output, nil
}

func (f *fakeS3StagingClient) DeleteObjects(
	_ context.Context,
	input *s3.DeleteObjectsInput,
	_ ...func(*s3.Options),
) (*s3.DeleteObjectsOutput, error) {
	f.deleteObjectsCalls++
	if f.deleteObjectsError {
		return &s3.DeleteObjectsOutput{Errors: []types.Error{{}}}, nil
	}
	for _, object := range input.Delete.Objects {
		key := aws.ToString(object.Key)
		versionID := aws.ToString(object.VersionId)
		versions := f.versions[:0]
		for _, current := range f.versions {
			if aws.ToString(current.Key) != key || aws.ToString(current.VersionId) != versionID {
				versions = append(versions, current)
			}
		}
		f.versions = versions
		markers := f.deleteMarkers[:0]
		for _, current := range f.deleteMarkers {
			if aws.ToString(current.Key) != key || aws.ToString(current.VersionId) != versionID {
				markers = append(markers, current)
			}
		}
		f.deleteMarkers = markers
		hasRemaining := false
		for _, current := range f.versions {
			if aws.ToString(current.Key) == key {
				hasRemaining = true
				break
			}
		}
		if !hasRemaining {
			for _, current := range f.deleteMarkers {
				if aws.ToString(current.Key) == key {
					hasRemaining = true
					break
				}
			}
		}
		if !hasRemaining {
			delete(f.objects, key)
		}
	}
	f.deletedBatchSizes = append(f.deletedBatchSizes, len(input.Delete.Objects))
	return &s3.DeleteObjectsOutput{}, nil
}

func sha256Bytes(value []byte) []byte {
	digest := sha256.Sum256(value)
	return digest[:]
}

func TestS3StagerVersionedRemovePurgesExactKeyVersionsAndDeleteMarkers(t *testing.T) {
	client := newFakeS3StagingClient()
	client.versionListingSupported = true
	key := "staging/v1/7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10/e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21/source"
	childKey := key + "/child"
	client.objects[key] = fakeS3StagingObject{body: []byte("current")}
	client.objects[childKey] = fakeS3StagingObject{body: []byte("child")}
	client.versions = []types.ObjectVersion{
		{Key: aws.String(key), VersionId: aws.String("v1")},
		{Key: aws.String(key), VersionId: aws.String("v2")},
		{Key: aws.String(childKey), VersionId: aws.String("child-v1")},
	}
	client.deleteMarkers = []types.DeleteMarkerEntry{{Key: aws.String(key), VersionId: aws.String("marker-v1")}}
	stager := newFaultlessStagerForTest(t, client)
	if err := stager.Remove(context.Background(), "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10", "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21"); err != nil {
		t.Fatalf("versioned staging removal failed: %v", err)
	}
	if len(client.versions) != 1 || aws.ToString(client.versions[0].Key) != childKey {
		t.Fatalf("hard deletion must preserve only the prefix-neighbor version: %#v", client.versions)
	}
	if len(client.deleteMarkers) != 0 {
		t.Fatalf("exact-key delete markers remain: %#v", client.deleteMarkers)
	}
	if _, exists := client.objects[key]; exists {
		t.Fatal("exact-key object remains after hard deletion")
	}
	if _, exists := client.objects[childKey]; !exists {
		t.Fatal("prefix-neighbor object was deleted")
	}
	if client.deleteObjectCalls != 0 {
		t.Fatal("versioned hard deletion must not fall back to DeleteObject")
	}
}

func TestS3StagerVersionedRemoveFailsClosedOnListingPermissionFailure(t *testing.T) {
	client := newFakeS3StagingClient()
	client.versionListingSupported = true
	client.versionListingError = &smithy.GenericAPIError{Code: "AccessDenied", Message: "private provider detail", Fault: smithy.FaultClient}
	key := "staging/v1/7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10/e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21/source"
	client.objects[key] = fakeS3StagingObject{body: []byte("must remain")}
	client.versions = []types.ObjectVersion{{Key: aws.String(key), VersionId: aws.String("v1")}}
	stager := newFaultlessStagerForTest(t, client)
	err := stager.Remove(context.Background(), "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10", "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21")
	if err == nil {
		t.Fatal("version-list permission failure must fail closed")
	}
	if client.deleteObjectsCalls != 0 || client.deleteObjectCalls != 0 || len(client.versions) != 1 {
		t.Fatal("permission failure must preserve versions and must not trigger deletion")
	}
	if strings.Contains(err.Error(), "private provider detail") {
		t.Fatalf("provider error details leaked: %v", err)
	}
}

func TestS3StagerVersionedRemoveFailsClosedAfterPaginationStarts(t *testing.T) {
	client := newFakeS3StagingClient()
	client.versionListingSupported = true
	client.versionListingError = &smithy.GenericAPIError{Code: "NotImplemented", Message: "unsupported", Fault: smithy.FaultClient}
	client.versionListingErrorAfter = 1
	key := "staging/v1/7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10/e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21/source"
	client.versionPages = []*s3.ListObjectVersionsOutput{{
		Versions: []types.ObjectVersion{{Key: aws.String(key), VersionId: aws.String("v1")}},
		IsTruncated: aws.Bool(true), NextKeyMarker: aws.String(key), NextVersionIdMarker: aws.String("v1"),
	}}
	client.versions = []types.ObjectVersion{{Key: aws.String(key), VersionId: aws.String("v1")}}
	stager := newFaultlessStagerForTest(t, client)
	if err := stager.Remove(context.Background(), "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10", "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21"); err == nil {
		t.Fatal("mid-pagination capability loss must fail closed")
	}
	if client.deleteObjectsCalls != 0 || client.deleteObjectCalls != 0 {
		t.Fatal("mid-pagination failure must not delete or downgrade to DeleteObject")
	}
}

func TestS3StagerVersionedRemovePaginatesAndBatchesAtOneThousand(t *testing.T) {
	client := newFakeS3StagingClient()
	client.versionListingSupported = true
	key := "staging/v1/7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10/e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21/source"
	firstPage := make([]types.ObjectVersion, 1000)
	for index := range firstPage {
		version := types.ObjectVersion{Key: aws.String(key), VersionId: aws.String(fmt.Sprintf("v%d", index))}
		firstPage[index] = version
		client.versions = append(client.versions, version)
	}
	last := types.ObjectVersion{Key: aws.String(key), VersionId: aws.String("v1000")}
	client.versions = append(client.versions, last)
	client.versionPages = []*s3.ListObjectVersionsOutput{
		{Versions: firstPage, IsTruncated: aws.Bool(true), NextKeyMarker: aws.String(key), NextVersionIdMarker: aws.String("v999")},
		{Versions: []types.ObjectVersion{last}, IsTruncated: aws.Bool(false)},
	}
	stager := newFaultlessStagerForTest(t, client)
	if err := stager.Remove(context.Background(), "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10", "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21"); err != nil {
		t.Fatalf("paginated versioned removal failed: %v", err)
	}
	if len(client.deletedBatchSizes) != 2 || client.deletedBatchSizes[0] != 1000 || client.deletedBatchSizes[1] != 1 {
		t.Fatalf("expected delete batches [1000, 1], got %#v", client.deletedBatchSizes)
	}
	if len(client.versions) != 0 {
		t.Fatalf("versions remain after paginated deletion: %d", len(client.versions))
	}
}

func TestS3StagerVersionedRemoveFailsClosedOnPartialBatchFailure(t *testing.T) {
	client := newFakeS3StagingClient()
	client.versionListingSupported = true
	client.deleteObjectsError = true
	key := "staging/v1/7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10/e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21/source"
	client.versions = []types.ObjectVersion{{Key: aws.String(key), VersionId: aws.String("v1")}}
	stager := newFaultlessStagerForTest(t, client)
	if err := stager.Remove(context.Background(), "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10", "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21"); err == nil {
		t.Fatal("partial DeleteObjects failure must fail closed")
	}
	if len(client.versions) != 1 || client.deleteObjectCalls != 0 {
		t.Fatal("partial batch failure must preserve versions and must not fall back to DeleteObject")
	}
}

func TestS3StagerVersionedRemoveRejectsIncompletePagination(t *testing.T) {
	client := newFakeS3StagingClient()
	client.versionListingSupported = true
	key := "staging/v1/7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10/e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21/source"
	client.versionPages = []*s3.ListObjectVersionsOutput{{
		Versions: []types.ObjectVersion{{Key: aws.String(key), VersionId: aws.String("v1")}},
		IsTruncated: aws.Bool(true),
		NextKeyMarker: aws.String(key),
	}}
	client.versions = []types.ObjectVersion{{Key: aws.String(key), VersionId: aws.String("v1")}}
	stager := newFaultlessStagerForTest(t, client)
	if err := stager.Remove(context.Background(), "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10", "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21"); err == nil {
		t.Fatal("incomplete pagination markers must fail closed")
	}
	if client.deleteObjectsCalls != 0 || client.deleteObjectCalls != 0 {
		t.Fatal("malformed pagination must not trigger deletion")
	}
}

func newFaultlessStagerForTest(t *testing.T, client S3StagingClient) *S3Stager {
	t.Helper()
	stager, err := NewS3Stager(client, "staging/v1", 1024, "AES256", "")
	if err != nil {
		t.Fatal(err)
	}
	return stager
}

func TestS3StagerWriteVerifyAndRemove(t *testing.T) {
	client := newFakeS3StagingClient()
	stager, err := NewS3Stager(client, "voxpipe-test", 1024, "AES256", "")
	if err != nil {
		t.Fatal(err)
	}
	tenantID, sessionID := "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10", "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21"
	body := []byte("shared staging fixture")
	digest := fmt.Sprintf("%x", sha256Bytes(body))
	size, reference, err := stager.Write(context.Background(), tenantID, sessionID, bytes.NewReader(body), int64(len(body)), 1024, digest)
	if err != nil {
		t.Fatal(err)
	}
	if reference != "staging/v1/"+tenantID+"/"+sessionID+"/source" {
		t.Fatalf("unexpected reference: %s", reference)
	}
	if size != int64(len(body)) {
		t.Fatalf("unexpected size: %d", size)
	}
	verifiedSize, verifiedDigest, err := stager.Verify(context.Background(), tenantID, sessionID)
	if err != nil {
		t.Fatal(err)
	}
	if verifiedSize != size || verifiedDigest != digest {
		t.Fatalf("unexpected verification result: %d %s", verifiedSize, verifiedDigest)
	}
	if err := stager.Remove(context.Background(), tenantID, sessionID); err != nil {
		t.Fatal(err)
	}
	if _, _, err := stager.Verify(context.Background(), tenantID, sessionID); !errors.Is(err, ErrStagingNotFound) {
		t.Fatalf("expected ErrStagingNotFound, got %v", err)
	}
}

type accessDeniedForMissingHeadClient struct {
	*fakeS3StagingClient
}

func (f accessDeniedForMissingHeadClient) HeadObject(
	ctx context.Context,
	input *s3.HeadObjectInput,
	options ...func(*s3.Options),
) (*s3.HeadObjectOutput, error) {
	if _, ok := f.objects[aws.ToString(input.Key)]; !ok {
		return nil, &smithy.GenericAPIError{Code: "AccessDenied", Message: "missing objects are not listable", Fault: smithy.FaultClient}
	}
	return f.fakeS3StagingClient.HeadObject(ctx, input, options...)
}

func TestS3StagerReadinessDoesNotRequireBucketListPermission(t *testing.T) {
	client := accessDeniedForMissingHeadClient{fakeS3StagingClient: newFakeS3StagingClient()}
	stager, err := NewS3Stager(client, "voxpipe-test", 1024, "AES256", "")
	if err != nil {
		t.Fatal(err)
	}
	if err := stager.Ready(context.Background()); err != nil {
		t.Fatalf("readiness probe should recover a missing object without ListBucket: %v", err)
	}
	if len(client.objects) != 1 {
		t.Fatalf("expected one reserved readiness object, got %d", len(client.objects))
	}
}

func TestS3StagerReadinessProbeIsStableAndIdempotent(t *testing.T) {
	client := newFakeS3StagingClient()
	stager, err := NewS3Stager(client, "voxpipe-test", 1024, "AES256", "")
	if err != nil {
		t.Fatal(err)
	}
	if err := stager.Ready(context.Background()); err != nil {
		t.Fatalf("first readiness probe should create its reserved object: %v", err)
	}
	const tenantID = "00000000-0000-4000-8000-000000000000"
	const sessionID = "00000000-0000-4000-8000-000000000001"
	reference, err := stager.Reference(tenantID, sessionID)
	if err != nil {
		t.Fatal(err)
	}
	object, ok := client.objects[reference]
	if !ok || string(object.body) != "voxpipe-s3-readiness-v1" {
		t.Fatalf("readiness probe object missing or incorrect: %#v", object)
	}
	if err := stager.Ready(context.Background()); err != nil {
		t.Fatalf("repeated readiness probe should verify the existing object: %v", err)
	}
	if len(client.objects) != 1 {
		t.Fatalf("readiness probe should remain a single stable object, got %d", len(client.objects))
	}
}

func TestS3StagerConditionalWriteIsIdempotentAndConflictsOnDifferentBytes(t *testing.T) {
	client := newFakeS3StagingClient()
	stager, err := NewS3Stager(client, "voxpipe-test", 1024, "AES256", "")
	if err != nil {
		t.Fatal(err)
	}
	tenantID, sessionID := "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10", "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21"
	first := []byte("same source")
	firstDigest := fmt.Sprintf("%x", sha256Bytes(first))
	if _, _, err := stager.Write(context.Background(), tenantID, sessionID, bytes.NewReader(first), int64(len(first)), 1024, firstDigest); err != nil {
		t.Fatal(err)
	}
	if _, _, err := stager.Write(context.Background(), tenantID, sessionID, bytes.NewReader(first), int64(len(first)), 1024, firstDigest); err != nil {
		t.Fatalf("identical retry should be idempotent: %v", err)
	}
	second := []byte("different source")
	secondDigest := fmt.Sprintf("%x", sha256Bytes(second))
	if _, _, err := stager.Write(context.Background(), tenantID, sessionID, bytes.NewReader(second), int64(len(second)), 1024, secondDigest); !errors.Is(err, ErrUploadConflict) {
		t.Fatalf("expected ErrUploadConflict, got %v", err)
	}
}

func TestS3StagerStreamsChecksumWhenHeadOmitsProviderChecksum(t *testing.T) {
	client := newFakeS3StagingClient()
	client.omitChecksum = true
	stager, err := NewS3Stager(client, "voxpipe-test", 1024, "AES256", "")
	if err != nil {
		t.Fatal(err)
	}
	tenantID, sessionID := "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10", "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21"
	body := []byte("provider checksum fallback")
	digest := fmt.Sprintf("%x", sha256Bytes(body))
	if _, _, err := stager.Write(context.Background(), tenantID, sessionID, bytes.NewReader(body), int64(len(body)), 1024, digest); err != nil {
		t.Fatal(err)
	}
}

func TestS3StagerRequiresExplicitEncryptionAndKMSKey(t *testing.T) {
	client := newFakeS3StagingClient()
	if _, err := NewS3Stager(client, "voxpipe-test", 1024, "", ""); err == nil {
		t.Fatal("expected encryption configuration to be required")
	}
	if _, err := NewS3Stager(client, "voxpipe-test", 1024, "aws:kms", ""); err == nil {
		t.Fatal("expected KMS key identifier to be required")
	}
	if _, err := NewS3Stager(client, "voxpipe-test", 1024, "AES256", "key-id"); err == nil {
		t.Fatal("expected KMS key identifier to be rejected for AES256")
	}
}

func TestS3StagerRejectsNonUUIDReferences(t *testing.T) {
	stager, err := NewS3Stager(newFakeS3StagingClient(), "voxpipe-test", 1024, "AES256", "")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := stager.Reference("../tenant", "session"); err == nil {
		t.Fatal("expected invalid tenant/session identifiers to be rejected")
	}
}

func TestNewS3StagerFromEnvRejectsHalfStagingCredentialPair(t *testing.T) {
	t.Setenv("VOXPIPE_S3_BUCKET", "voxpipe-test")
	t.Setenv("VOXPIPE_S3_REGION", "us-east-1")
	t.Setenv("VOXPIPE_S3_SERVER_SIDE_ENCRYPTION", "AES256")
	t.Setenv("VOXPIPE_S3_ENDPOINT_URL", "http://127.0.0.1:9000")
	t.Setenv("VOXPIPE_S3_ACCESS_KEY_ID", "worker-access")
	t.Setenv("VOXPIPE_S3_SECRET_ACCESS_KEY", "worker-secret")
	t.Setenv("VOXPIPE_S3_STAGING_ACCESS_KEY_ID", "api-staging-access")
	t.Setenv("VOXPIPE_S3_STAGING_SECRET_ACCESS_KEY", "")

	if _, err := NewS3StagerFromEnv(context.Background(), 1024); err == nil {
		t.Fatal("expected a half-configured API staging credential pair to fail closed")
	}
}

func TestNewS3StagerFromEnvRejectsRemoteHTTP(t *testing.T) {
	t.Setenv("VOXPIPE_S3_BUCKET", "voxpipe-test")
	t.Setenv("VOXPIPE_S3_REGION", "us-east-1")
	t.Setenv("VOXPIPE_S3_SERVER_SIDE_ENCRYPTION", "AES256")
	t.Setenv("VOXPIPE_S3_ENDPOINT_URL", "http://objects.example.com")
	if _, err := NewS3StagerFromEnv(context.Background(), 1024); err == nil {
		t.Fatal("expected non-loopback HTTP endpoint to be rejected")
	}
}
