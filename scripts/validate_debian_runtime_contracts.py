#!/usr/bin/env python3
"""Fast, network-free checks for Debian runtime image security and pinning contracts."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILES = (ROOT / "Dockerfile.api", ROOT / "Dockerfile.worker")
SNAPSHOT_PATTERN = re.compile(
    r"URIs: https://snapshot[.]debian[.]org/archive/debian(?:-security)?/([0-9]{8}T[0-9]{6}Z)/"
)
VERSION_FLOORS = {
    "Dockerfile.api": (
        "2.36-9+deb12u15",
        "1:2.38.1-5+deb12u4",
    ),
    "Dockerfile.worker": (
        "2.36-9+deb12u15",
        "1:2.38.1-5+deb12u4",
        "1.14.10-1~deb12u2",
        "4.5.0-6+deb12u5",
    ),
}


def main() -> int:
    snapshots: dict[str, set[str]] = {}
    for path in DOCKERFILES:
        content = path.read_text(encoding="utf-8")
        name = path.name
        from_lines = re.findall(r"^FROM[ ]+.+$", content, re.MULTILINE)
        assert from_lines and all("@sha256:" in line for line in from_lines), (
            f"{name}: every base image must be digest-pinned"
        )
        assert "apt-get update -o APT::Update::Error-Mode=any" in content, (
            f"{name}: apt metadata refresh must fail on repository errors"
        )
        assert "apt-get upgrade -y --no-install-recommends" in content, (
            f"{name}: runtime security upgrades are missing"
        )
        found = set(SNAPSHOT_PATTERN.findall(content))
        assert len(found) == 2, f"{name}: expected pinned Debian main and security snapshots, found {sorted(found)}"
        snapshots[name] = found
        for floor in VERSION_FLOORS[name]:
            assert floor in content, f"{name}: required Debian security floor {floor!r} is missing"

    assert snapshots["Dockerfile.api"] == snapshots["Dockerfile.worker"], (
        "API and worker images must use the same immutable Debian snapshot timestamps"
    )
    print("Debian runtime contract validation passed.")
    for name in sorted(snapshots):
        print(f"{name}: snapshots={','.join(sorted(snapshots[name]))}; base images digest-pinned; security floors present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
