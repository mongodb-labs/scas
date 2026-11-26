#!/bin/bash

set -e  # Exit immediately if a command exits with a non-zero status

cd "$(dirname "$0")/.."
source scripts/container.sh

# Build the application using the build Dockerfile
build_dev_image

if ! container run --rm -v "$(pwd)/lsproxy":/usr/src/app -v "$(pwd)":/mnt/lsproxy_root lsproxy-dev cargo test --target-dir /tmp/target "$@"; then
    echo "Tests failed. Exiting."
    exit 1
fi
