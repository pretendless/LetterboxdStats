#!/usr/bin/env bash
# ffmpeg for the chart animations. The runner images ubuntu-24.04 and ubuntu-26.04 come without it.
# Does nothing where it is there already, or outside GitHub Actions.
set -euo pipefail
if [ "${GITHUB_ACTIONS:-}" = true ]; then
  node scripts/letterboxd_app_progress.mjs ffmpeg 0 1 || true
fi
if command -v ffmpeg >/dev/null || [ "${GITHUB_ACTIONS:-}" != true ]; then
  exit 0
fi
sudo apt-get -qq update
sudo DEBIAN_FRONTEND=noninteractive apt-get -qq install --no-install-recommends ffmpeg >/dev/null
