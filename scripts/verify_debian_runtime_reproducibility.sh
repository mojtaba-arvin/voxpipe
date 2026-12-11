#!/usr/bin/env bash
set -euo pipefail

output_dir="eval/artifacts/ci/debian-runtime-packages"
tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
mkdir -p "$output_dir"

verify_image() {
  local dockerfile="$1"
  local image_name="$2"
  local inventory_name="$3"
  shift 3

  local arch
  for arch in amd64 arm64; do
    local platform="linux/$arch"
    local first_image="${image_name}:${arch}-repro-a"
    local second_image="${image_name}:${arch}-repro-b"
    local first_inventory="$tmp_dir/${inventory_name}.${arch}.a.txt"
    local second_inventory="$tmp_dir/${inventory_name}.${arch}.b.txt"

    docker buildx build --platform "$platform" --no-cache --load "$@" -f "$dockerfile" -t "$first_image" .
    docker run --rm --platform "$platform" --entrypoint /bin/sh "$first_image" -ec "dpkg-query -W -f='\${binary:Package}=\${Version}\n' | LC_ALL=C sort" > "$first_inventory"

    docker buildx build --platform "$platform" --no-cache --load "$@" -f "$dockerfile" -t "$second_image" .
    docker run --rm --platform "$platform" --entrypoint /bin/sh "$second_image" -ec "dpkg-query -W -f='\${binary:Package}=\${Version}\n' | LC_ALL=C sort" > "$second_inventory"

    if ! cmp -s "$first_inventory" "$second_inventory"; then
      diff -u "$first_inventory" "$second_inventory" || true
      echo "Package inventory changed between clean $platform builds of $dockerfile" >&2
      return 1
    fi
    cp "$first_inventory" "$output_dir/${inventory_name}.${platform//\//-}.txt"
    docker image rm "$first_image" "$second_image" >/dev/null
  done
}

verify_image Dockerfile.api voxpipe-api debian-api
verify_image Dockerfile.worker voxpipe-worker debian-worker --build-arg VOXPIPE_INSTALL_S3=1

printf 'API/worker Debian main snapshot: 20261203T000000Z\n' > "$output_dir/snapshot.txt"
printf 'API/worker Debian security snapshot: 20261209T000000Z\n' >> "$output_dir/snapshot.txt"
printf 'Both clean linux/amd64 and linux/arm64 builds produced identical dpkg package inventories.\n'
