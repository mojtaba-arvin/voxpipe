package httpapi

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"os"
	"testing"

	"github.com/aws/aws-sdk-go-v2/aws"
	awsconfig "github.com/aws/aws-sdk-go-v2/config"
	"github.com/aws/aws-sdk-go-v2/credentials"
	"github.com/aws/aws-sdk-go-v2/service/s3"
	"github.com/aws/aws-sdk-go-v2/service/s3/types"
)

func TestS3StagerSiloIntegration(t *testing.T) {
	if os.Getenv("VOXPIPE_S3_ENDPOINT_URL") == "" {
		t.Skip("S3 integration endpoint is not configured")
	}
	ctx := context.Background()
	region := os.Getenv("VOXPIPE_S3_REGION")
	bucket := os.Getenv("VOXPIPE_S3_BUCKET")
	if region == "" || bucket == "" {
		t.Fatal("S3 integration bucket and region must be configured")
	}
	configuration, err := awsconfig.LoadDefaultConfig(
		ctx,
		awsconfig.WithRegion(region),
		awsconfig.WithCredentialsProvider(credentials.NewStaticCredentialsProvider(
			os.Getenv("VOXPIPE_S3_ACCESS_KEY_ID"),
			os.Getenv("VOXPIPE_S3_SECRET_ACCESS_KEY"),
			"",
		)),
	)
	if err != nil {
		t.Fatalf("load integration AWS config: %v", err)
	}
	addressingStyle := os.Getenv("VOXPIPE_S3_ADDRESSING_STYLE")
	client := s3.NewFromConfig(configuration, func(options *s3.Options) {
		options.BaseEndpoint = aws.String(os.Getenv("VOXPIPE_S3_ENDPOINT_URL"))
		options.UsePathStyle = addressingStyle != "virtual"
	})
	if _, err := client.CreateBucket(ctx, &s3.CreateBucketInput{Bucket: aws.String(bucket)}); err != nil {
		t.Fatalf("create S3 integration bucket: %v", err)
	}
	stager, err := NewS3StagerFromEnv(ctx, 512*1024*1024)
	if err != nil {
		t.Fatalf("configure S3 stager: %v", err)
	}
	tenantID := "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10"
	sessionID := "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21"
	body := []byte("cross-language staging integration fixture")
	sum := sha256.Sum256(body)
	digest := hex.EncodeToString(sum[:])

	size, reference, err := stager.Write(ctx, tenantID, sessionID, bytes.NewReader(body), int64(len(body)), 512*1024*1024, digest)
	if err != nil {
		t.Fatalf("write S3 staging object: %v", err)
	}
	if size != int64(len(body)) || reference != "staging/v1/"+tenantID+"/"+sessionID+"/source" {
		t.Fatalf("unexpected staged object reference/size: %s %d", reference, size)
	}
	if verifiedSize, verifiedDigest, err := stager.Verify(ctx, tenantID, sessionID); err != nil || verifiedSize != size || verifiedDigest != digest {
		t.Fatalf("verify S3 staging object: size=%d digest=%s err=%v", verifiedSize, verifiedDigest, err)
	}
	if _, _, err := stager.Write(ctx, tenantID, sessionID, bytes.NewReader(body), int64(len(body)), 512*1024*1024, digest); err != nil {
		t.Fatalf("identical S3 staging retry should be idempotent: %v", err)
	}
	different := []byte("different source bytes")
	differentSum := sha256.Sum256(different)
	if _, _, err := stager.Write(ctx, tenantID, sessionID, bytes.NewReader(different), int64(len(different)), 512*1024*1024, hex.EncodeToString(differentSum[:])); err != ErrUploadConflict {
		t.Fatalf("expected conflicting immutable write, got %v", err)
	}
}


func TestS3StagerSiloVersionedDeleteWithStagingIdentity(t *testing.T) {
	endpoint := os.Getenv("VOXPIPE_S3_ENDPOINT_URL")
	rootAccessKey := os.Getenv("SILO_ROOT_ACCESS_KEY_ID")
	rootSecretKey := os.Getenv("SILO_ROOT_SECRET_ACCESS_KEY")
	if endpoint == "" || rootAccessKey == "" || rootSecretKey == "" {
		t.Skip("Silo root credentials and S3 endpoint are not configured")
	}
	ctx := context.Background()
	region := os.Getenv("VOXPIPE_S3_REGION")
	bucket := os.Getenv("VOXPIPE_S3_BUCKET")
	if region == "" || bucket == "" {
		t.Fatal("S3 integration bucket and region must be configured")
	}
	rootConfig, err := awsconfig.LoadDefaultConfig(
		ctx,
		awsconfig.WithRegion(region),
		awsconfig.WithCredentialsProvider(credentials.NewStaticCredentialsProvider(rootAccessKey, rootSecretKey, "")),
	)
	if err != nil {
		t.Fatalf("load Silo root AWS config: %v", err)
	}
	addressingStyle := os.Getenv("VOXPIPE_S3_ADDRESSING_STYLE")
	rootClient := s3.NewFromConfig(rootConfig, func(options *s3.Options) {
		options.BaseEndpoint = aws.String(endpoint)
		options.UsePathStyle = addressingStyle != "virtual"
	})
	versioning, err := rootClient.GetBucketVersioning(ctx, &s3.GetBucketVersioningInput{Bucket: aws.String(bucket)})
	if err != nil {
		t.Fatalf("read active bucket versioning: %v", err)
	}
	if versioning.Status != types.BucketVersioningStatusEnabled {
		t.Fatal("active Silo bucket must be versioned for the API hard-delete test")
	}
	stager, err := NewS3StagerFromEnv(ctx, 512*1024*1024)
	if err != nil {
		t.Fatalf("configure API staging identity: %v", err)
	}
	apiClient, ok := stager.client.(*s3.Client)
	if !ok {
		t.Fatal("API staging identity did not produce the expected S3 client")
	}
	tenantID := "7f9b7b3c-5b5a-4b90-a1b0-9b4a7d8e2f10"
	sessionID := "e41a2e87-b4e2-4b1c-8e3a-8c2e2b8c3e21"
	key, err := stager.Reference(tenantID, sessionID)
	if err != nil {
		t.Fatal(err)
	}
	childKey := key + "/child"
	tenantProbeKey := "tenant/_system/api-denied/" + sessionID
	cleanup := func(target string) error {
		response, listErr := rootClient.ListObjectVersions(ctx, &s3.ListObjectVersionsInput{
			Bucket: aws.String(bucket), Prefix: aws.String(target), MaxKeys: aws.Int32(1000),
		})
		if listErr != nil {
			return listErr
		}
		objects := make([]types.ObjectIdentifier, 0)
		for _, version := range response.Versions {
			if aws.ToString(version.Key) == target {
				objects = append(objects, types.ObjectIdentifier{Key: aws.String(target), VersionId: version.VersionId})
			}
		}
		for _, marker := range response.DeleteMarkers {
			if aws.ToString(marker.Key) == target {
				objects = append(objects, types.ObjectIdentifier{Key: aws.String(target), VersionId: marker.VersionId})
			}
		}
		if len(objects) == 0 {
			return nil
		}
		_, deleteErr := rootClient.DeleteObjects(ctx, &s3.DeleteObjectsInput{
			Bucket: aws.String(bucket), Delete: &types.Delete{Objects: objects, Quiet: aws.Bool(true)},
		})
		return deleteErr
	}
	t.Cleanup(func() {
		if cleanupErr := cleanup(key); cleanupErr != nil {
			t.Errorf("clean API staging integration versions: %v", cleanupErr)
		}
		if cleanupErr := cleanup(childKey); cleanupErr != nil {
			t.Errorf("clean API staging integration child versions: %v", cleanupErr)
		}
		if cleanupErr := cleanup(tenantProbeKey); cleanupErr != nil {
			t.Errorf("clean API denied-prefix integration versions: %v", cleanupErr)
		}
	})
	for _, body := range [][]byte{[]byte("api-staging-version-one"), []byte("api-staging-version-two")} {
		_, err := rootClient.PutObject(ctx, &s3.PutObjectInput{
			Bucket: aws.String(bucket), Key: aws.String(key), Body: bytes.NewReader(body),
			ServerSideEncryption: types.ServerSideEncryptionAes256,
		})
		if err != nil {
			t.Fatalf("seed API staging version: %v", err)
		}
	}
	if _, err := rootClient.DeleteObject(ctx, &s3.DeleteObjectInput{Bucket: aws.String(bucket), Key: aws.String(key)}); err != nil {
		t.Fatalf("seed API staging delete marker: %v", err)
	}
	if _, err := rootClient.PutObject(ctx, &s3.PutObjectInput{
		Bucket: aws.String(bucket), Key: aws.String(childKey), Body: bytes.NewReader([]byte("prefix-neighbor")),
		ServerSideEncryption: types.ServerSideEncryptionAes256,
	}); err != nil {
		t.Fatalf("seed API staging prefix-neighbor: %v", err)
	}
	tenantVersion, err := rootClient.PutObject(ctx, &s3.PutObjectInput{
		Bucket: aws.String(bucket), Key: aws.String(tenantProbeKey), Body: bytes.NewReader([]byte("tenant-prefix-denied")),
		ServerSideEncryption: types.ServerSideEncryptionAes256,
	})
	if err != nil {
		t.Fatalf("seed API denied-prefix probe: %v", err)
	}
	if tenantVersion.VersionId == nil || aws.ToString(tenantVersion.VersionId) == "" {
		t.Fatal("Silo did not return a version identifier for the tenant-prefix probe")
	}
	if _, err := apiClient.ListObjectVersions(ctx, &s3.ListObjectVersionsInput{
		Bucket: aws.String(bucket), Prefix: aws.String("tenant/"),
	}); err == nil {
		t.Fatal("API staging identity must not list tenant object versions")
	}
	deleteAttempt, deleteErr := apiClient.DeleteObjects(ctx, &s3.DeleteObjectsInput{
		Bucket: aws.String(bucket),
		Delete: &types.Delete{Objects: []types.ObjectIdentifier{{Key: aws.String(tenantProbeKey), VersionId: tenantVersion.VersionId}}},
	})
	if deleteErr == nil && (deleteAttempt == nil || len(deleteAttempt.Errors) == 0) {
		t.Fatal("API staging identity must not delete tenant object versions")
	}
	if err := stager.Remove(ctx, tenantID, sessionID); err != nil {
		t.Fatalf("API staging identity could not hard-delete versions: %v", err)
	}
	response, err := rootClient.ListObjectVersions(ctx, &s3.ListObjectVersionsInput{
		Bucket: aws.String(bucket), Prefix: aws.String(key), MaxKeys: aws.Int32(1000),
	})
	if err != nil {
		t.Fatalf("verify API staging hard deletion: %v", err)
	}
	childRemains := false
	for _, version := range response.Versions {
		switch aws.ToString(version.Key) {
		case key:
			t.Fatal("API staging hard deletion left an exact-key object version")
		case childKey:
			childRemains = true
		}
	}
	for _, marker := range response.DeleteMarkers {
		if aws.ToString(marker.Key) == key {
			t.Fatal("API staging hard deletion left an exact-key delete marker")
		}
	}
	if !childRemains {
		t.Fatal("API staging hard deletion removed or failed to preserve the prefix-neighbor object")
	}
}
