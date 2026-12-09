#!/usr/bin/env bash
# Prepares a GitHub Codespace for `bash tests/integration/run.sh`. Runs on every start
# (.devcontainer/devcontainer.json). A Codespace differs from an ordinary Linux host in
# three ways that stop the run, each handled here:
#
#   1. Its kernel has no NFS client or netfilter extras loaded, and the Codespace's own
#      package list offers modules for a different build of the same kernel version.
#   2. Docker stores data on a 32 GB disk; the run needs about 60 GB. A larger disk is
#      mounted at /tmp.
#   3. That disk gives new folders no "enter" permission for other users, which stops
#      non-root containers from reading their own files.
set -euo pipefail
[[ "${CODESPACES:-}" == true ]] || { echo 'This script is for GitHub Codespaces only.' >&2; exit 0; }

ready=/tmp/eksplane-codespace-ready
rm -f "$ready"
export DEBIAN_FRONTEND=noninteractive
if ! command -v modprobe >/dev/null || ! command -v setfacl >/dev/null; then
  # The image lists a third-party package source whose signing key has expired; that must not stop this.
  sudo apt-get update -qq || true
  sudo apt-get install -y -qq kmod acl
fi

modules=(nfs nfsv4 ipt_REJECT ip6t_REJECT nf_reject_ipv4 nf_reject_ipv6 xt_statistic xt_recent loop)
if ! sudo modprobe -a "${modules[@]}" 2>/dev/null || ! grep -qw nfs4 /proc/filesystems; then
  kernel=$(uname -r)                                    # 6.8.0-1070-azure
  build=$(sed -E 's/.* #([0-9]+(~[0-9.]+)?)-Ubuntu.*/\1/' /proc/version)   # 78~22.04.1
  flavour=${kernel##*-}; abi=${kernel%-*}                # azure, 6.8.0-1070
  version="$abi.$build"
  # A "~22.04" build is a backport; its packages live under the versioned source name.
  source="linux-$flavour"; [[ "$build" == *~* ]] && source="linux-$flavour-$(cut -d. -f1,2 <<<"$abi")"
  work=$(mktemp -d)
  for package in linux-modules linux-modules-extra; do
    file="${package}-${kernel}_${version}_amd64.deb"
    curl -fsSL --retry 3 --retry-all-errors -o "$work/$file" "http://archive.ubuntu.com/ubuntu/pool/main/l/$source/$file" ||
      curl -fsSL --retry 3 --retry-all-errors -o "$work/$file" "http://security.ubuntu.com/ubuntu/pool/main/l/$source/$file" ||
      { echo "Could not download $file for the running kernel." >&2; exit 1; }
    # Unpack beside, never onto /: the package's top-level folders would replace the system's own.
    dpkg-deb -x "$work/$file" "$work/unpacked"
  done
  found=$(find "$work/unpacked" -type d -path "*/lib/modules/$kernel" | head -1)
  [[ -n "$found" ]] || { echo "The packages hold no modules for $kernel." >&2; exit 1; }
  sudo mkdir -p /lib/modules
  sudo rm -rf "/lib/modules/$kernel"
  sudo cp -a "$found" "/lib/modules/$kernel"
  sudo depmod -a "$kernel"
  sudo modprobe -a "${modules[@]}"
  rm -rf "$work"
fi
grep -qw nfs4 /proc/filesystems || { echo 'The NFS client could not be loaded into this kernel.' >&2; exit 1; }

sudo sysctl -q -w fs.inotify.max_user_instances=8192 fs.inotify.max_user_watches=1048576 net.ipv4.ip_forward=1

store=/tmp/eksplane-docker
if [[ "$(docker info --format '{{.DockerRootDir}}' 2>/dev/null)" != "$store/docker" ]] &&
   [[ $(df --output=avail -BG /tmp | tail -1 | tr -dc 0-9) -ge 60 ]]; then
  dockerd_args=$(tr '\0' ' ' < "/proc/$(pgrep -xo dockerd)/cmdline" | sed -E 's/^[^ ]+ //; s/--data-root[= ][^ ]+//')
  sudo pkill -x dockerd || true; sleep 2; sudo pkill -x containerd || true; sleep 3
  sudo mkdir -p "$store" && sudo setfacl -b -k "$store" && sudo chmod 755 "$store" && sudo mkdir -p "$store/containerd" "$store/docker"
  sudo sed -i "s|^root = .*|root = '$store/containerd'|" /etc/containerd/config.toml
  (sudo nohup /usr/bin/containerd --config /etc/containerd/config.toml >/tmp/containerd.log 2>&1 &)
  sleep 4
  # shellcheck disable=SC2086
  (sudo nohup dockerd $dockerd_args --data-root "$store/docker" >/tmp/dockerd.log 2>&1 &)
  for _ in $(seq 1 30); do docker info >/dev/null 2>&1 && break; sleep 2; done
fi
docker run --rm --user 65532:65532 busybox:1.38.0 true || { echo 'Non-root containers cannot run on the Docker disk.' >&2; exit 1; }

touch "$ready"
cat <<'READY'

This Codespace is ready.
  Practice environment (platform + sample shop, stays up):  bash tests/integration/run.sh practice
  Every check, start to finish (about 70 minutes):          bash tests/integration/run.sh all
READY
