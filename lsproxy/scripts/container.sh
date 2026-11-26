# Sourced by scripts/*.sh
# Prefers podman (rootless) over docker when available.

container_launcher=docker
container_build_args=()
if command -v podman >&/dev/null; then
	container_launcher=podman
	container_build_args=(--build-arg TARGETARCH="$(podman info --format '{{.Host.Arch}}')")
fi

# Run the detected container launcher with the given args.
container() {
	"$container_launcher" "$@"
}

# Build the lsproxy-dev image.
build_dev_image() {
	container build "${container_build_args[@]}" -t lsproxy-dev lsproxy
}
