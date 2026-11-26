#!/bin/bash

set -e  # Exit immediately if a command exits with a non-zero status

cd "$(dirname "$0")/.."
source scripts/container.sh

# Build the application using the build Dockerfile
build_dev_image

# Run the builder container to create the binary
if ! container run --rm -v "$(pwd)/lsproxy":/usr/src/app lsproxy-dev; then
    echo "Build failed. Exiting."
    exit 1
fi
