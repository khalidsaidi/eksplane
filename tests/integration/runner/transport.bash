# Local transports only: the platform's buildspec commands remain unchanged.
export DOCKER_HOST=tcp://eksplane-builder:2375
aws() {
  if [[ "$1 $2" == "eks update-kubeconfig" ]]; then
    export KUBECONFIG="$CODEBUILD_SRC_DIR/.eksplane-kubeconfig"
    test -s "$KUBECONFIG" || return 1
    # The local agent starts its build before the lab can attach the container
    # to Kind's network. Wait for Docker DNS before starting Helm.
    local attempt
    for attempt in {1..30}; do
      getent hosts eksplane-lab-control-plane >/dev/null && return 0
      sleep 1
    done
    echo "The build container cannot resolve the Kind control plane." >&2
    return 1
  else
    command aws "$@"
  fi
}
docker() {
  local logical=000000000000.dkr.ecr.us-west-2.amazonaws.com
  local endpoint=${EKSPLANE_TEST_REGISTRY_ENDPOINT:-registry:5000}
  local operation=$1 arg
  local args=()
  if [[ "$operation" == push ]]; then
    command docker tag "$2" "${2/$logical/$endpoint}" || return
  fi
  for arg in "$@"; do
    if [[ "$operation" == login || "$operation" == push ]]; then
      arg="${arg/$logical/$endpoint}"
    fi
    args+=("$arg")
  done
  if [[ "$operation" == build ]]; then args=(build --no-cache "${args[@]:1}"); fi
  command docker "${args[@]}"
}
