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
case "${1:-}" in
  all|contracts|platform|application|tools|events|failures|storage|identity|traffic|cache|lifecycle)
    suite=$1
    ;;
  *)
    echo "Usage: bash tests/integration/run.sh {all|contracts|platform|application|tools|events|failures|storage|identity|traffic|cache|lifecycle} | clean RUN_NAME" >&2
    exit 2
    ;;
esac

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
# The inner Docker daemon owns all test containers. No host Docker socket,
# AWS configuration or kubeconfig is mounted into the test environment.
docker run --name "$run_id" "${runtime_args[@]}" \
  --label eksplane.integration=true \
  --env "LAB_UID=$(id -u)" --env "LAB_GID=$(id -g)" \
  --mount "type=bind,source=$repo,target=/source,readonly" \
  --mount "type=bind,source=$results,target=/results" \
  --tmpfs /run --tmpfs /tmp:exec \
  eksplane-integration:local "$suite"
