package httpapi

import (
	"context"
	"errors"
	"io"
	"net"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	awsconfig "github.com/aws/aws-sdk-go-v2/config"
	"github.com/aws/aws-sdk-go-v2/credentials"
	"github.com/aws/aws-sdk-go-v2/service/s3"
)

type s3AudioClient interface {
	HeadObject(context.Context, *s3.HeadObjectInput, ...func(*s3.Options)) (*s3.HeadObjectOutput, error)
	GetObject(context.Context, *s3.GetObjectInput, ...func(*s3.Options)) (*s3.GetObjectOutput, error)
}

type S3AudioReader struct {
	client      s3AudioClient
	bucket      string
	readTimeout time.Duration
}

func NewS3AudioReader(client s3AudioClient, bucket string, readTimeout time.Duration) (*S3AudioReader, error) {
	if client == nil || strings.TrimSpace(bucket) == "" || readTimeout <= 0 {
		return nil, ErrAudioObjectUnavailable
	}
	return &S3AudioReader{client: client, bucket: strings.TrimSpace(bucket), readTimeout: readTimeout}, nil
}

func NewS3AudioReaderFromEnv(ctx context.Context) (*S3AudioReader, error) {
	bucket := strings.TrimSpace(os.Getenv("VOXPIPE_S3_BUCKET"))
	region := strings.TrimSpace(os.Getenv("VOXPIPE_S3_REGION"))
	if bucket == "" || region == "" {
		return nil, errors.New("S3 audio reader requires VOXPIPE_S3_BUCKET and VOXPIPE_S3_REGION")
	}
	endpoint := strings.TrimSpace(os.Getenv("VOXPIPE_S3_ENDPOINT_URL"))
	if endpoint != "" {
		if err := validateS3Endpoint(endpoint); err != nil {
			return nil, err
		}
	}
	connectTimeout, err := envDurationSeconds("VOXPIPE_S3_CONNECT_TIMEOUT_SECONDS", 5, 30)
	if err != nil {
		return nil, err
	}
	readTimeout, err := envDurationSeconds("VOXPIPE_S3_READ_TIMEOUT_SECONDS", 60, 300)
	if err != nil {
		return nil, err
	}
	maxAttempts, err := envInt("VOXPIPE_S3_MAX_ATTEMPTS", 3)
	if err != nil || maxAttempts < 1 || maxAttempts > 10 {
		return nil, errors.New("VOXPIPE_S3_MAX_ATTEMPTS must be between 1 and 10")
	}
	accessKey := strings.TrimSpace(os.Getenv("VOXPIPE_S3_AUDIO_READ_ACCESS_KEY_ID"))
	secretKey := strings.TrimSpace(os.Getenv("VOXPIPE_S3_AUDIO_READ_SECRET_ACCESS_KEY"))
	if (accessKey == "") != (secretKey == "") {
		return nil, errors.New("S3 audio-read access key and secret must be configured together")
	}
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.DialContext = (&net.Dialer{Timeout: connectTimeout, KeepAlive: 30 * time.Second}).DialContext
	transport.TLSHandshakeTimeout = connectTimeout
	transport.ResponseHeaderTimeout = readTimeout
	httpClient := &http.Client{
		Transport: transport,
		Timeout:   connectTimeout + readTimeout,
		CheckRedirect: func(*http.Request, []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}
	cfg, err := awsconfig.LoadDefaultConfig(ctx,
		awsconfig.WithRegion(region),
		awsconfig.WithHTTPClient(httpClient),
		awsconfig.WithRetryMaxAttempts(maxAttempts),
	)
	if err != nil {
		return nil, err
	}
	if accessKey != "" {
		cfg.Credentials = credentials.NewStaticCredentialsProvider(accessKey, secretKey, "")
	}
	if _, err := cfg.Credentials.Retrieve(ctx); err != nil {
		return nil, errors.New("S3 audio-read credentials are unavailable")
	}
	pathStyle := strings.EqualFold(strings.TrimSpace(os.Getenv("VOXPIPE_S3_ADDRESSING_STYLE")), "path")
	client := s3.NewFromConfig(cfg, func(options *s3.Options) {
		options.UsePathStyle = pathStyle
		if endpoint != "" {
			options.BaseEndpoint = aws.String(endpoint)
		}
	})
	return NewS3AudioReader(client, bucket, readTimeout)
}

func (r *S3AudioReader) Backend() string { return "s3_compatible" }

func (r *S3AudioReader) Head(ctx context.Context, objectKey string) (int64, error) {
	if r == nil || !validDurableAudioObjectKey(objectKey) {
		return 0, ErrAudioObjectKeyInvalid
	}
	requestCtx, cancel := context.WithTimeout(ctx, r.readTimeout)
	defer cancel()
	result, err := r.client.HeadObject(requestCtx, &s3.HeadObjectInput{
		Bucket: aws.String(r.bucket),
		Key:    aws.String(objectKey),
	})
	if err != nil || result.ContentLength == nil || *result.ContentLength < 0 {
		return 0, ErrAudioObjectUnavailable
	}
	return *result.ContentLength, nil
}

func (r *S3AudioReader) Open(ctx context.Context, objectKey string) (io.ReadCloser, error) {
	if r == nil || !validDurableAudioObjectKey(objectKey) {
		return nil, ErrAudioObjectKeyInvalid
	}
	requestCtx, cancel := context.WithTimeout(ctx, r.readTimeout)
	result, err := r.client.GetObject(requestCtx, &s3.GetObjectInput{
		Bucket: aws.String(r.bucket),
		Key:    aws.String(objectKey),
	})
	if err != nil || result.Body == nil {
		cancel()
		return nil, ErrAudioObjectUnavailable
	}
	return &cancelReadCloser{ReadCloser: result.Body, cancel: cancel}, nil
}

type cancelReadCloser struct {
	io.ReadCloser
	cancel context.CancelFunc
}

func (r *cancelReadCloser) Close() error {
	err := r.ReadCloser.Close()
	r.cancel()
	return err
}

var _ AudioObjectReader = (*S3AudioReader)(nil)
