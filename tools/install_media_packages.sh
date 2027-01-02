#!/usr/bin/env bash
# For the Ubuntu runner. Limit downloads without interrupting dpkg mid-install.
set -euo pipefail

fetch_packages() {
  local limit="$1" last_limit="$2" attempt status
  shift 2
  for attempt in 1 2 3; do
    # A slow transfer can still be healthy. Allow a longer final attempt
    # while limiting idle time on each connection.
    if (( attempt == 3 )); then limit="$last_limit"; fi
    if sudo timeout --kill-after=10s "$limit" apt-get -o Acquire::Retries=1 \
        -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30 "$@"; then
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
fetch_packages 60s 3m update -qq
fetch_packages 120s 45m install -y --download-only "${packages[@]}"
sudo apt-get install -y --no-download "${packages[@]}"
