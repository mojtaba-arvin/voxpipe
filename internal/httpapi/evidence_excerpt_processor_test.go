package httpapi

import (
	"context"
	"encoding/binary"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func writeExcerptTestWAV(t *testing.T, path string) {
	t.Helper()
	const sampleRate = 16000
	const sampleCount = sampleRate
	dataSize := sampleCount * 2
	file, err := os.Create(path)
	if err != nil { t.Fatal(err) }
	defer file.Close()
	if _, err := file.Write([]byte("RIFF")); err != nil { t.Fatal(err) }
	if err := binary.Write(file, binary.LittleEndian, uint32(36+dataSize)); err != nil { t.Fatal(err) }
	if _, err := file.Write([]byte("WAVEfmt ")); err != nil { t.Fatal(err) }
	if err := binary.Write(file, binary.LittleEndian, uint32(16)); err != nil { t.Fatal(err) }
	if err := binary.Write(file, binary.LittleEndian, uint16(1)); err != nil { t.Fatal(err) }
	if err := binary.Write(file, binary.LittleEndian, uint16(1)); err != nil { t.Fatal(err) }
	if err := binary.Write(file, binary.LittleEndian, uint32(sampleRate)); err != nil { t.Fatal(err) }
	if err := binary.Write(file, binary.LittleEndian, uint32(sampleRate*2)); err != nil { t.Fatal(err) }
	if err := binary.Write(file, binary.LittleEndian, uint16(2)); err != nil { t.Fatal(err) }
	if err := binary.Write(file, binary.LittleEndian, uint16(16)); err != nil { t.Fatal(err) }
	if _, err := file.Write([]byte("data")); err != nil { t.Fatal(err) }
	if err := binary.Write(file, binary.LittleEndian, uint32(dataSize)); err != nil { t.Fatal(err) }
	if _, err := file.Write(make([]byte, dataSize)); err != nil { t.Fatal(err) }
}

func TestFFmpegExcerptProcessorProducesBoundedWAV(t *testing.T) {
	binaryPath, err := exec.LookPath("ffmpeg")
	if err != nil { t.Skip("ffmpeg is not installed in this test environment") }
	root := t.TempDir()
	processor, err := NewFFmpegExcerptProcessor(binaryPath, root)
	if err != nil { t.Fatal(err) }
	inputPath := filepath.Join(root, "source.wav")
	outputPath := filepath.Join(root, "excerpt.wav")
	writeExcerptTestWAV(t, inputPath)
	size, err := processor.Extract(context.Background(), inputPath, outputPath, 100, 600, 0, "wav", "wav", 1<<20)
	if err != nil { t.Fatalf("extract bounded WAV: %v", err) }
	if size < 44 || size > 1<<20 { t.Fatalf("unexpected excerpt size: %d", size) }
	header, err := os.ReadFile(outputPath)
	if err != nil { t.Fatal(err) }
	if string(header[:4]) != "RIFF" || string(header[8:12]) != "WAVE" {
		t.Fatal("FFmpeg output is not a WAV file")
	}
}

func TestFFmpegExcerptProcessorMapsAbsoluteAudioStreamIndex(t *testing.T) {
	root := t.TempDir()
	script := filepath.Join(root, "fake-ffmpeg")
	scriptBody := "#!/bin/sh\nset -eu\nprintf '%s\\n' \"$@\" > \"$PWD/args.txt\"\nfor arg do output=\"$arg\"; done\nprintf x > \"$output\"\n"
	if err := os.WriteFile(script, []byte(scriptBody), 0700); err != nil { t.Fatal(err) }
	processor, err := NewFFmpegExcerptProcessor(script, root)
	if err != nil { t.Fatal(err) }
	inputPath := filepath.Join(root, "source.mp4")
	outputPath := filepath.Join(root, "excerpt.wav")
	if err := os.WriteFile(inputPath, []byte("fixture"), 0600); err != nil { t.Fatal(err) }
	if _, err := processor.Extract(context.Background(), inputPath, outputPath, 0, 100, 1, "mp4", "wav", 1024); err != nil {
		t.Fatalf("extract with absolute audio stream index: %v", err)
	}
	captured, err := os.ReadFile(filepath.Join(root, "args.txt"))
	if err != nil { t.Fatal(err) }
	args := strings.Split(strings.TrimSpace(string(captured)), "\n")
	for i := 0; i+1 < len(args); i++ {
		if args[i] == "-map" {
			if args[i+1] != "0:1" {
				t.Fatalf("FFmpeg map selector = %q, want absolute stream selector 0:1", args[i+1])
			}
			return
		}
	}
	t.Fatalf("FFmpeg arguments omitted -map selector: %q", captured)
}

func TestFFmpegExcerptProcessorRejectsUnsafePathsAndFormats(t *testing.T) {
	root := t.TempDir()
	processor, err := NewFFmpegExcerptProcessor("ffmpeg", root)
	if err != nil {
		if _, lookupErr := exec.LookPath("ffmpeg"); lookupErr != nil { t.Skip("ffmpeg is not installed in this test environment") }
		t.Fatal(err)
	}
	if _, err := processor.Extract(context.Background(), filepath.Join(os.TempDir(), "outside.wav"), filepath.Join(root, "out.wav"), 0, 100, 0, "wav", "wav", 1024); err == nil {
		t.Fatal("processor accepted an input path outside its private temp root")
	}
	if _, err := processor.Extract(context.Background(), filepath.Join(root, "in.wav"), filepath.Join(root, "out.wav"), 0, 100, 0, "m3u8", "wav", 1024); err != ErrAudioExcerptFormatUnsupported {
		t.Fatalf("unsupported container error = %v", err)
	}
}
