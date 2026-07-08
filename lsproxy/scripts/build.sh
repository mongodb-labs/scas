#!/bin/bash

set -e  # Exit immediately if a command exits with a non-zero status

cd "$(dirname "$0")/.."

container_launcher=docker
container_build_args=()
if command -v podman >&/dev/null; then
	container_launcher=podman
	container_build_args=(--build-arg TARGETARCH="$(podman info --format '{{.Host.Arch}}')")
fi

# Build the application using the build Dockerfile
"$container_launcher" build "${container_build_args[@]}" -t lsproxy-dev lsproxy

# Run the builder container to create the binary
if ! "$container_launcher" run --rm -v "$(pwd)/lsproxy":/usr/src/app lsproxy-dev; then
    echo "Build failed. Exiting."
    exit 1
fi
