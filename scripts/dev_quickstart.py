"""Start the local VoxPipe stack and ingest a generated audio fixture."""
from __future__ import annotations
import argparse
import json
import hashlib
import os
import secrets
import socket
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
SAMPLE_PATH = ROOT / ".voxpipe" / "sample-speech.wav"

def ensure_environment_file(path: Path = ENV_PATH) -> dict[str, str]:
    if path.exists():
        values = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key] = value
        required = {"POSTGRES_PASSWORD", "APP_DB_PASSWORD", "TENANT_ID", "VOXPIPE_API_TOKEN", "API_TOKEN_HASHES"}
        if not required.issubset(values):
            raise RuntimeError(".env exists but is not a complete VoxPipe quickstart environment; refusing to overwrite it")
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise RuntimeError(".env permissions are too broad; run chmod 600 .env")
        if any(scope not in values.get("API_TOKEN_HASHES", "") for scope in ("transcript:result:read", "transcript:extract", "structured:read", "evidence:excerpt:read")):
            # Upgrade an older quickstart token without disturbing the existing
            # local database, tenant, or persisted demo data.
            token = secrets.token_urlsafe(32)
            values["VOXPIPE_API_TOKEN"] = token
            digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
            values["API_TOKEN_HASHES"] = (
                f"{digest}:{values['TENANT_ID']}:"
                "ingestion:read,ingestion:write,transcript:read,transcript:result:read,transcript:extract,structured:read,evidence:excerpt:read"
            )
            path.write_text(
                "\n".join(f"{key}={value}" for key, value in values.items()) + "\n",
                encoding="utf-8",
            )
        return values
    token = secrets.token_urlsafe(32)
    tenant_id = str(uuid.uuid4())
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    values = {
        "POSTGRES_PASSWORD": secrets.token_urlsafe(32),
        "APP_DB_PASSWORD": secrets.token_urlsafe(32),
        "TENANT_ID": tenant_id,
        "VOXPIPE_API_TOKEN": token,
        "API_TOKEN_HASHES": f"{digest}:{tenant_id}:ingestion:read,ingestion:write,transcript:read,transcript:result:read,transcript:extract,structured:read,evidence:excerpt:read",
    }
    content = "\n".join(f"{key}={value}" for key, value in values.items()) + "\n"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(content)
    return values

def create_sample_audio(path: Path = SAMPLE_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size >= 4096:
        with path.open("rb") as existing:
            header = existing.read(12)
            if header[:4] == b"RIFF" and header[8:12] == b"WAVE":
                return path
        path.unlink()
    image_name = "voxpipe-workflow-worker:quickstart-fixture"
    command = (
        "espeak-ng -w /tmp/voxpipe-source.wav "
        "'VoxPipe local speech workflow verification. This audio is processed by the local Faster Whisper model.' "
        "&& ffmpeg -hide_banner -loglevel error -y -i /tmp/voxpipe-source.wav "
        "-ar 16000 -ac 1 -c:a pcm_s16le /tmp/voxpipe-sample.wav"
    )
    container_id = ""
    try:
        subprocess.run(
            ["docker", "build", "--file", "Dockerfile.workflow-worker", "--tag", image_name, "."],
            cwd=ROOT,
            check=True,
        )
        created = subprocess.run(
            ["docker", "create", "--entrypoint", "sh", image_name, "-c", command],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        container_id = created.stdout.strip()
        if not container_id:
            raise RuntimeError("Docker did not return the speech fixture container ID")
        subprocess.run(["docker", "start", container_id], cwd=ROOT, check=True, capture_output=True, text=True)
        completed = subprocess.run(
            ["docker", "wait", container_id],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        if completed.stdout.strip() != "0":
            raise RuntimeError("local speech fixture container exited unsuccessfully")
        subprocess.run(
            ["docker", "cp", f"{container_id}:/tmp/voxpipe-sample.wav", str(path.resolve())],
            cwd=ROOT,
            check=True,
        )
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or "").strip()[-1000:]
        raise RuntimeError(f"local speech fixture generation failed: {detail or error.returncode}") from None
    finally:
        if container_id:
            subprocess.run(
                ["docker", "rm", "-f", container_id],
                cwd=ROOT,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    with path.open("rb") as generated:
        header = generated.read(12)
    if not path.is_file() or path.stat().st_size < 4096 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
        raise RuntimeError("local speech fixture generation did not produce a valid WAV file")
    return path

def wait_for_api(timeout_seconds: float = 180.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", 8080), timeout=1):
                return
        except OSError:
            time.sleep(1)
    raise TimeoutError("VoxPipe API did not accept local connections within the startup timeout")

def wait_for_workflow_worker(timeout_seconds: float = 180.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        result = subprocess.run(
            ["docker", "compose", "-f", "compose.yaml", "--profile", "speech", "ps", "--status", "running", "--services"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        if "workflow-worker" in result.stdout.splitlines():
            return
        time.sleep(1)
    raise TimeoutError("VoxPipe workflow worker did not become ready after local model provisioning")

def compose(*arguments: str) -> None:
    subprocess.run(["docker", "compose", "-f", "compose.yaml", *arguments], cwd=ROOT, check=True)

def run_up() -> int:
    values = ensure_environment_file()
    try:
        compose("--profile", "speech", "up", "--build", "--detach")
    except subprocess.CalledProcessError:
        subprocess.run(
            [
                "docker", "compose", "-f", "compose.yaml", "--profile", "speech",
                "logs", "--no-color", "bootstrap", "workflow-model-volume-init", "workflow-model-init",
            ],
            cwd=ROOT,
            check=False,
        )
        raise
    wait_for_api()
    wait_for_workflow_worker()
    sample = create_sample_audio()
    environment = os.environ.copy()
    environment.update({
        "VOXPIPE_API_URL": "http://127.0.0.1:8080",
        "VOXPIPE_API_TOKEN": values["VOXPIPE_API_TOKEN"],
        "PYTHONPATH": str(ROOT / "src"),
    })
    ingestion = subprocess.run([
        sys.executable, "scripts/voxpipe_cli.py", "ingest", str(sample),
        "--wait", "--poll-interval", "1", "--wait-timeout", "180", "--upload-timeout", "60",
    ], cwd=ROOT, env=environment, check=False, capture_output=True, text=True)
    if ingestion.returncode != 0:
        raise RuntimeError((ingestion.stderr or "local ingestion failed")[-2000:])
    print(ingestion.stdout, end="")
    try:
        session_id = json.loads(ingestion.stdout)["session_id"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise RuntimeError("quickstart ingestion did not return a valid session ID") from None
    transcript = subprocess.run([
        sys.executable, "scripts/voxpipe_cli.py", "result", session_id,
        "--wait", "--poll-interval", "1", "--wait-timeout", "1800",
    ], cwd=ROOT, env=environment, check=False, capture_output=True, text=True)
    if transcript.returncode != 0:
        raise RuntimeError((transcript.stderr or "local speech transcription failed")[-2000:])
    print("\nCompleted local speech-to-text result:")
    print(transcript.stdout, end="")
    print("\nVoxPipe is running at http://127.0.0.1:8080")
    print("The transcript above was produced by the pinned local Faster-Whisper model; no hosted STT provider was used.")
    print("Search transcript text with: PYTHONPATH=src python scripts/voxpipe_cli.py search 'your query'")
    print("Run python scripts/dev_quickstart.py down to stop containers while preserving local data.")
    return 0

def main() -> int:
    parser = argparse.ArgumentParser(description="Run the local VoxPipe API, ingestion worker, workflow worker and PostgreSQL quickstart.")
    parser.add_argument("command", choices=("up", "down"))
    args = parser.parse_args()
    if args.command == "down":
        if not ENV_PATH.exists():
            print("No .env found; the quickstart stack has not been initialized.")
            return 0
        compose("down")
        print("Containers stopped. PostgreSQL and object volumes were preserved.")
        return 0
    try:
        return run_up()
    except subprocess.CalledProcessError as error:
        return error.returncode or 1

if __name__ == "__main__":
    raise SystemExit(main())
