package httpapi

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
)

var (
	ErrAudioProcessing             = errors.New("audio excerpt processing failed")
	ErrAudioExcerptOutputTooLarge  = errors.New("audio excerpt output exceeds configured limit")
	ErrAudioExcerptFormatUnsupported = errors.New("audio excerpt format is unsupported")
)

type AudioExcerptProcessor interface {
	Extract(context.Context, string, string, int64, int64, int, string, string, int64) (int64, error)
}

type FFmpegExcerptProcessor struct {
	binary   string
	tempRoot string
}

func NewFFmpegExcerptProcessor(binary, tempRoot string) (*FFmpegExcerptProcessor, error) {
	binary = strings.TrimSpace(binary)
	if binary == "" {
		binary = "ffmpeg"
	}
	resolved, err := exec.LookPath(binary)
	if err != nil {
		return nil, ErrAudioProcessing
	}
	tempRoot = strings.TrimSpace(tempRoot)
	if tempRoot == "" {
		return nil, ErrAudioProcessing
	}
	if err := os.MkdirAll(tempRoot, 0700); err != nil {
		return nil, err
	}
	absolute, err := filepath.Abs(tempRoot)
	if err != nil {
		return nil, err
	}
	if err := os.Chmod(absolute, 0700); err != nil {
		return nil, err
	}
	info, err := os.Lstat(absolute)
	if err != nil || !info.IsDir() || info.Mode()&os.ModeSymlink != 0 {
		return nil, ErrAudioProcessing
	}
	return &FFmpegExcerptProcessor{binary: resolved, tempRoot: absolute}, nil
}

func (p *FFmpegExcerptProcessor) Extract(ctx context.Context, inputPath, outputPath string, startMS, endMS int64, audioTrackIndex int, containerFormat, outputFormat string, maxOutputBytes int64) (int64, error) {
	if p == nil || startMS < 0 || endMS <= startMS || audioTrackIndex < 0 || audioTrackIndex > 31 || maxOutputBytes < 1 {
		return 0, ErrAudioProcessing
	}
	if !p.withinTempRoot(inputPath) || !p.withinTempRoot(outputPath) {
		return 0, ErrAudioProcessing
	}
	demuxer, ok := ffmpegDemuxer(containerFormat)
	if !ok {
		return 0, ErrAudioExcerptFormatUnsupported
	}
	start := strconv.FormatFloat(float64(startMS)/1000, 'f', 3, 64)
	duration := strconv.FormatFloat(float64(endMS-startMS)/1000, 'f', 3, 64)
	// audio_track_index is ffprobe's absolute stream index, not an audio-stream ordinal.
	args := []string{
		"-nostdin", "-hide_banner", "-loglevel", "error",
		"-protocol_whitelist", "file",
		"-ss", start, "-f", demuxer, "-i", inputPath,
		"-t", duration, "-map", fmt.Sprintf("0:%d", audioTrackIndex),
		"-vn", "-sn", "-dn", "-ac", "1", "-ar", "16000",
		"-threads", "1", "-map_metadata", "-1", "-map_chapters", "-1",
		"-fs", strconv.FormatInt(maxOutputBytes+1, 10),
	}
	switch outputFormat {
	case "wav":
		args = append(args, "-c:a", "pcm_s16le", "-f", "wav")
	case "mp3":
		args = append(args, "-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3")
	default:
		return 0, ErrAudioExcerptFormatUnsupported
	}
	args = append(args, "-y", outputPath)
	command := exec.CommandContext(ctx, p.binary, args...)
	command.Dir = p.tempRoot
	// Do not pass database, object-store, or API credentials into the media parser.
	command.Env = []string{"PATH=/usr/bin:/bin", "HOME=" + p.tempRoot, "TMPDIR=" + p.tempRoot}
	command.Stdout = io.Discard
	command.Stderr = io.Discard
	if err := command.Run(); err != nil {
		return 0, ErrAudioProcessing
	}
	info, err := os.Lstat(outputPath)
	if err != nil || !info.Mode().IsRegular() || info.Mode()&os.ModeSymlink != 0 || info.Size() < 1 {
		return 0, ErrAudioProcessing
	}
	if info.Size() > maxOutputBytes {
		return 0, ErrAudioExcerptOutputTooLarge
	}
	return info.Size(), nil
}

func (p *FFmpegExcerptProcessor) withinTempRoot(path string) bool {
	absolute, err := filepath.Abs(path)
	if err != nil {
		return false
	}
	relative, err := filepath.Rel(p.tempRoot, absolute)
	return err == nil && relative != "." && relative != ".." && !strings.HasPrefix(relative, ".."+string(os.PathSeparator))
}

func ffmpegDemuxer(containerFormat string) (string, bool) {
	switch strings.ToLower(strings.TrimSpace(containerFormat)) {
	case "wav":
		return "wav", true
	case "mp3":
		return "mp3", true
	case "ogg":
		return "ogg", true
	case "flac":
		return "flac", true
	case "webm":
		return "webm", true
	case "aac":
		return "aac", true
	case "amr":
		return "amr", true
	case "m4a", "mp4", "mov", "mov,mp4,m4a,3gp,3g2,mj2":
		return "mov", true
	default:
		return "", false
	}
}
