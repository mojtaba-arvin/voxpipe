#!/usr/bin/env python3
"""Fast, network-free checks for Debian runtime image security and pinning contracts."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILES = tuple(
    ROOT / name
    for name in (
        "Dockerfile.api",
        "Dockerfile.worker",
        "Dockerfile.webhook-worker",
        "Dockerfile.workflow-worker",
        "Dockerfile.postgres",
    )
)
SNAPSHOT_PATTERN = re.compile(
    r"https://snapshot[.]debian[.]org/archive/debian(?:-security)?/([0-9]{8}T[0-9]{6}Z)"
)
VERSION_FLOORS = {
    "Dockerfile.api": (
        "2.36-9+deb12u15",
        "1:2.38.1-5+deb12u4",
        "1:4.13.1+dfsg1-0+deb12u1",
        "2.5.0-1+deb12u6",
    ),
    "Dockerfile.worker": (
        "2.36-9+deb12u15",
        "1:2.38.1-5+deb12u4",
        "1.14.10-1~deb12u2",
        "4.5.0-6+deb12u5",
        "1:4.13.1+dfsg1-0+deb12u1",
        "2.5.0-1+deb12u6",
    ),
    "Dockerfile.webhook-worker": (
        "2.36-9+deb12u15",
        "1:2.38.1-5+deb12u4",
        "1:4.13.1+dfsg1-0+deb12u1",
        "2.5.0-1+deb12u6",
    ),
    "Dockerfile.workflow-worker": (
        "2.36-9+deb12u15",
        "1:2.38.1-5+deb12u4",
        "1:4.13.1+dfsg1-0+deb12u1",
        "2.5.0-1+deb12u6",
    ),
    "Dockerfile.postgres": (
        "2.41-12+deb13u6",
        "1:4.17.5-0+deb13u1",
    ),
}


def main() -> int:
    snapshots: dict[str, set[str]] = {}
    for path in DOCKERFILES:
        content = path.read_text(encoding="utf-8")
        name = path.name
        from_lines = re.findall(r"^FROM(?:[ ]+--platform=\S+)?[ ]+.+$", content, re.MULTILINE)
        assert from_lines and all(
            "@sha256:" in line or re.fullmatch(r"FROM\s+scratch(?:\s+AS\s+\S+)?", line, re.IGNORECASE)
            for line in from_lines
        ), (
            f"{name}: every external base image must be digest-pinned; scratch is intrinsically immutable"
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

        if name in {"Dockerfile.api", "Dockerfile.worker", "Dockerfile.webhook-worker", "Dockerfile.workflow-worker"}:
            assert "dpkg-query -W -f='${Version}' libexpat1" in content, (
                f"{name}: libexpat package version must be checked at image build time"
            )
            assert "2.5.0-1+deb12u6" in content, (
                f"{name}: libexpat security floor is missing"
            )

    bookworm_images = (
        "Dockerfile.api",
        "Dockerfile.worker",
        "Dockerfile.webhook-worker",
        "Dockerfile.workflow-worker",
    )
    assert all(snapshots[name] == snapshots[bookworm_images[0]] for name in bookworm_images), (
        "all Bookworm runtime images must use the same immutable snapshot timestamps"
    )
    assert all("20261220T000000Z" in snapshots[name] for name in bookworm_images), (
        "all Bookworm runtime images must include the libexpat security fix in their security snapshot"
    )
    assert "20261217T000000Z" in snapshots["Dockerfile.postgres"], (
        "PostgreSQL image must use a Trixie security snapshot containing DSA-6714-1"
    )
    print("Debian runtime contract validation passed.")
    for name in sorted(snapshots):
        print(f"{name}: snapshots={','.join(sorted(snapshots[name]))}; base images digest-pinned; security floors present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
