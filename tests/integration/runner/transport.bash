# Local transports only: the platform's buildspec commands remain unchanged.
export DOCKER_HOST=tcp://eksplane-builder:2375
aws() {
  if [[ "$1 $2" == "eks update-kubeconfig" ]]; then
    export KUBECONFIG="$CODEBUILD_SRC_DIR/.eksplane-kubeconfig"
    test -s "$KUBECONFIG"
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
