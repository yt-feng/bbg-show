#!/usr/bin/env bash
# For the Ubuntu runner. Limit downloads without interrupting dpkg mid-install.
set -euo pipefail

fetch_packages() {
  local limit="$1" attempt status
  shift
  for attempt in 1 2 3; do
    if sudo timeout --kill-after=10s "$limit" apt-get -o Acquire::Retries=1 "$@"; then
      return 0
    else
      status=$?
    fi
    printf 'Package fetch attempt %d/3 failed (exit %d).\n' "$attempt" "$status" >&2
    if (( attempt == 3 )); then return "$status"; fi
    sleep "$((attempt * 5))"
  done
}

packages=(ffmpeg fonts-noto-cjk fonts-wqy-zenhei fonts-wqy-microhei)
fetch_packages 60s update -qq
fetch_packages 120s install -y --download-only "${packages[@]}"
sudo apt-get install -y --no-download "${packages[@]}"
