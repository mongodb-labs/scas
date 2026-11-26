#!/bin/bash
# Fully regenerate lsproxy/Cargo.lock using the lsproxy-dev container's Rust toolchain,
# so resolution honours rust-version/resolver regardless of the local toolchain.
# Extra args are passed to `cargo update`.
# Requires an existing lsproxy-dev image (the image build needs a valid Cargo.lock,
# so it can't run before the lock is regenerated).

set -e

cd "$(dirname "$0")/.."
source scripts/container.sh

rm -f lsproxy/Cargo.lock
container run --rm -v "$(pwd)/lsproxy":/usr/src/app lsproxy-dev cargo update "$@"
build_dev_image
