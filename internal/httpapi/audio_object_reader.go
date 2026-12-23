package httpapi

import (
	"context"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
)

var (
	ErrAudioObjectUnavailable = errors.New("audio object unavailable")
	ErrAudioObjectKeyInvalid  = errors.New("audio object key invalid")
)

type AudioObjectReader interface {
	Backend() string
	Head(context.Context, string) (int64, error)
	Open(context.Context, string) (io.ReadCloser, error)
}

type LocalAudioReader struct {
	root string
}

func NewLocalAudioReader(root string) (*LocalAudioReader, error) {
	root = strings.TrimSpace(root)
	if root == "" {
		return nil, ErrAudioObjectUnavailable
	}
	absolute, err := filepath.Abs(root)
	if err != nil {
		return nil, err
	}
	resolved, err := filepath.EvalSymlinks(absolute)
	if err != nil {
		return nil, err
	}
	if resolved != absolute {
		return nil, ErrAudioObjectKeyInvalid
	}
	info, err := os.Lstat(absolute)
	if err != nil {
		return nil, err
	}
	if !info.IsDir() || info.Mode()&os.ModeSymlink != 0 {
		return nil, ErrAudioObjectKeyInvalid
	}
	return &LocalAudioReader{root: absolute}, nil
}

func (r *LocalAudioReader) Backend() string { return "local" }

func validDurableAudioObjectKey(key string) bool {
	if len(key) == 0 || len(key) > 512 || strings.ContainsAny(key, "\\\x00") || strings.HasPrefix(key, "/") {
		return false
	}
	parts := strings.Split(key, "/")
	return len(parts) == 5 && parts[0] == "tenant" && isUUID(parts[1]) &&
		parts[2] == "assets" && isUUID(parts[3]) && parts[4] == "source"
}

func (r *LocalAudioReader) pathFor(key string) (string, error) {
	if r == nil || !validDurableAudioObjectKey(key) {
		return "", ErrAudioObjectKeyInvalid
	}
	clean := filepath.Clean(filepath.FromSlash(key))
	if clean == "." || filepath.IsAbs(clean) {
		return "", ErrAudioObjectKeyInvalid
	}
	path := filepath.Join(r.root, clean)
	relative, err := filepath.Rel(r.root, path)
	if err != nil || relative == ".." || strings.HasPrefix(relative, ".."+string(os.PathSeparator)) {
		return "", ErrAudioObjectKeyInvalid
	}
	current := r.root
	parts := strings.Split(clean, string(os.PathSeparator))
	for index, part := range parts {
		current = filepath.Join(current, part)
		info, err := os.Lstat(current)
		if err != nil {
			return "", err
		}
		if info.Mode()&os.ModeSymlink != 0 {
			return "", ErrAudioObjectKeyInvalid
		}
		if index < len(parts)-1 && !info.IsDir() {
			return "", ErrAudioObjectKeyInvalid
		}
	}
	return path, nil
}

func (r *LocalAudioReader) Head(ctx context.Context, key string) (int64, error) {
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	path, err := r.pathFor(key)
	if err != nil {
		return 0, ErrAudioObjectUnavailable
	}
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() || info.Mode()&os.ModeSymlink != 0 || info.Size() < 0 {
		return 0, ErrAudioObjectUnavailable
	}
	return info.Size(), nil
}

func (r *LocalAudioReader) Open(ctx context.Context, key string) (io.ReadCloser, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	path, err := r.pathFor(key)
	if err != nil {
		return nil, ErrAudioObjectUnavailable
	}
	before, err := os.Lstat(path)
	if err != nil || !before.Mode().IsRegular() || before.Mode()&os.ModeSymlink != 0 {
		return nil, ErrAudioObjectUnavailable
	}
	file, err := os.Open(path)
	if err != nil {
		return nil, ErrAudioObjectUnavailable
	}
	after, err := file.Stat()
	if err != nil || !after.Mode().IsRegular() || !os.SameFile(before, after) {
		_ = file.Close()
		return nil, ErrAudioObjectUnavailable
	}
	if err := ctx.Err(); err != nil {
		_ = file.Close()
		return nil, err
	}
	return file, nil
}

var _ AudioObjectReader = (*LocalAudioReader)(nil)
