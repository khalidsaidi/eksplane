#!/usr/bin/env bash
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
if [[ "${1:-}" == clean ]]; then
  run_id=${2:-}
  [[ "$run_id" =~ ^eksplane-test-[0-9]{14}-[0-9]+$ ]] || { echo 'Pass the run name printed by the test runner.' >&2; exit 2; }
  if docker container inspect "$run_id" >/dev/null 2>&1; then
    [[ $(docker inspect --format '{{index .Config.Labels "eksplane.integration"}}' "$run_id") == true ]] || exit 1
    docker rm -f "$run_id"
  fi
  if docker volume inspect "$run_id-docker" >/dev/null 2>&1; then
    [[ $(docker volume inspect --format '{{index .Labels "eksplane.integration"}}' "$run_id-docker") == true ]] || exit 1
    docker volume rm "$run_id-docker"
  fi
  exit 0
fi
running() {
  local name=${1:-}
  [[ -n "$name" ]] || name=$(docker ps --filter label=eksplane.integration=true --filter label=eksplane.practice=true --format '{{.Names}}' | head -1)
  [[ "$name" =~ ^eksplane-test-[0-9]{14}-[0-9]+$ ]] && docker container inspect "$name" >/dev/null 2>&1 ||
    { echo 'No practice environment is running. Start one: bash tests/integration/run.sh practice' >&2; exit 1; }
  printf '%s' "$name"
}
if [[ "${1:-}" == shell ]]; then
  # shell [RUN_NAME] [-- COMMAND ...]: a shell, or one command, inside the practice environment.
  shift; name=''; [[ "${1:-}" != -- && -n "${1:-}" ]] && { name=$1; shift; }
  name=$(running "$name")
  if [[ "${1:-}" == -- ]]; then
    shift
    exec docker exec -i "$name" bash -c 'source /run/eksplane/env.sh && "$@"' practice "$@"
  fi
  exec docker exec -it "$name" bash --rcfile /run/eksplane/env.sh
fi
if [[ "${1:-}" == stop ]]; then
  name=$(running "${2:-}")
  docker exec "$name" touch /run/eksplane/stop
  docker wait "$name" >/dev/null
  echo "Stopped. Remove it with: bash tests/integration/run.sh clean $name"
  exit 0
fi
case "${1:-}" in
  all|contracts|platform|application|tools|events|failures|storage|identity|traffic|cache|lifecycle|onboarding|upgrade|practice)
    suite=$1
    ;;
  *)
    echo "Usage: bash tests/integration/run.sh {all|contracts|platform|application|tools|events|failures|storage|identity|traffic|cache|lifecycle|onboarding|upgrade}" >&2
    echo "       bash tests/integration/run.sh practice [APPLICATION_FOLDER ...] | shell [RUN_NAME] [-- COMMAND ...] | stop [RUN_NAME] | clean RUN_NAME" >&2
    exit 2
    ;;
esac

if [[ "${CODESPACES:-}" == true && "$suite" != contracts && ! -e /tmp/eksplane-codespace-ready ]]; then
  if pgrep -f tests/integration/codespace.sh >/dev/null; then
    echo 'This Codespace is still preparing itself (about two minutes after it starts). Waiting for it...' >&2
    while pgrep -f tests/integration/codespace.sh >/dev/null; do sleep 5; done
  fi
  [[ -e /tmp/eksplane-codespace-ready ]] || { echo 'This Codespace is not prepared. Run: bash tests/integration/codespace.sh' >&2; exit 1; }
fi
command -v docker >/dev/null || { echo 'Install Docker Engine before running the integration lab.' >&2; exit 1; }
if [[ "$suite" != contracts ]]; then
for setting in max_user_instances max_user_watches; do
  minimum=8192
  [[ "$setting" == max_user_watches ]] && minimum=1048576
  if [[ -r "/proc/sys/fs/inotify/$setting" && $(cat "/proc/sys/fs/inotify/$setting") -lt "$minimum" ]]; then
    echo "The local Kubernetes/logging suite needs a higher inotify limit: sudo sysctl -w fs.inotify.$setting=$minimum" >&2
    exit 1
  fi
done
if [[ -r /proc/filesystems ]] && ! grep -qw nfs4 /proc/filesystems; then
  echo 'The native shared-storage tests need the Docker host NFSv4 client: sudo modprobe nfs nfsv4' >&2
  exit 1
fi
fi
if [[ -r /proc/sys/net/ipv4/ip_forward && $(cat /proc/sys/net/ipv4/ip_forward) != 1 ]]; then
  echo 'Docker bridge networking needs IPv4 forwarding on its Linux host.' >&2
  echo 'On a local Linux Docker host: sudo sysctl -w net.ipv4.ip_forward=1' >&2
  exit 1
fi
[[ $(docker info --format '{{.OSType}}/{{.Architecture}}') =~ ^linux/(x86_64|amd64)$ ]] || {
  echo 'The integration lab requires a Linux x86-64 Docker engine.' >&2
  exit 1
}
run_id="eksplane-test-$(date -u +%Y%m%d%H%M%S)-${RANDOM}"
results="$repo/.eksplane/lab/$run_id"
mkdir -p "$results"
chmod 700 "$results"
printf '%s\n' "$run_id" > "$results/container-name"
trap 'printf "\nResults: %s\nCleanup: bash tests/integration/run.sh clean %s\n" "$results" "$run_id"' EXIT
docker build -t eksplane-integration:local "$repo/tests/integration"
if [[ "$suite" != contracts ]] && ! docker run --rm --privileged --network none --label eksplane.integration=true \
  --entrypoint sh eksplane-integration:local -c \
  'iptables -A OUTPUT -d 127.0.0.2 -p tcp --dport 9 -m statistic --mode random --probability 0.5 -j REJECT && iptables -D OUTPUT -d 127.0.0.2 -p tcp --dport 9 -m statistic --mode random --probability 0.5 -j REJECT'; then
  echo 'The Docker host is missing netfilter support required by Kubernetes Services.' >&2
  echo 'On Linux/WSL: sudo modprobe -a ipt_REJECT ip6t_REJECT nf_reject_ipv4 nf_reject_ipv6 xt_statistic xt_recent' >&2
  exit 1
fi
runtime_args=()
if [[ "$suite" != contracts ]]; then
  docker volume create --label eksplane.integration=true "$run_id-docker" >/dev/null
  runtime_args=(--privileged --cgroupns=private --mount "type=volume,source=$run_id-docker,target=/var/lib/docker")
fi
if [[ "$suite" == practice ]]; then
  # The shops and one visitor port, on this machine only.
  dev_port=${EKSPLANE_PRACTICE_DEV_PORT:-18080}; staging_port=${EKSPLANE_PRACTICE_STAGING_PORT:-18081}; visitor_port=${EKSPLANE_PRACTICE_VISITOR_PORT:-18090}
  for port in "$dev_port" "$staging_port" "$visitor_port"; do
    if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
      echo "Port $port is already in use on this machine. Choose others with EKSPLANE_PRACTICE_DEV_PORT, EKSPLANE_PRACTICE_STAGING_PORT and EKSPLANE_PRACTICE_VISITOR_PORT." >&2
      exit 1
    fi
  done
  runtime_args+=(--label eksplane.practice=true -p "127.0.0.1:$dev_port:28080" -p "127.0.0.1:$staging_port:28081" -p "127.0.0.1:$visitor_port:28090")
  # Applications of your own to build and release: each folder is mounted read-only at /apps/NAME.
  for folder in "${@:2}"; do
    folder=$(cd -- "$folder" && pwd)
    [[ -d "$folder/.git" ]] || { echo "$folder is not a Git repository." >&2; exit 2; }
    runtime_args+=(--mount "type=bind,source=$folder,target=/apps/$(basename "$folder"),readonly")
  done
  echo "When it is ready: dev shop http://localhost:$dev_port  staging shop http://localhost:$staging_port  your application http://localhost:$visitor_port"
fi
# The inner Docker daemon owns all test containers. No host Docker socket,
# AWS configuration or kubeconfig is mounted into the test environment.
docker run --name "$run_id" "${runtime_args[@]}" \
  --label eksplane.integration=true \
  --env "LAB_UID=$(id -u)" --env "LAB_GID=$(id -g)" \
  --env EKSPLANE_UPGRADE_FROM \
  --mount "type=bind,source=$repo,target=/source,readonly" \
  --mount "type=bind,source=$results,target=/results" \
  --tmpfs /run --tmpfs /tmp:exec \
  eksplane-integration:local "$suite"
