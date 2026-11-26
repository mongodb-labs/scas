#!/bin/bash

set -e  # Exit immediately if a command exits with a non-zero status

cd "$(dirname "$0")/.."
source scripts/container.sh

build_dev_image
container run --rm -v "$(pwd)/lsproxy":/usr/src/app lsproxy-dev cargo fmt
