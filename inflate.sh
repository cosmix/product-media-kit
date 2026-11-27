#!/usr/bin/env bash
# Restore dependencies after extracting a shared project.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
if [ "${1:-}" = --help ] || [ "${1:-}" = -h ]; then
  echo 'Usage: ./inflate.sh [--no-system] [--no-samples] [--check]'
  echo 'Restores system packages, Python environments, browser and model, and the music sample'
  echo 'libraries when project.json music is score (--no-samples skips them).'
  exit 0
fi
SYSTEM=1
SAMPLES=1
OPTIONS=()
for arg in "$@"; do
  case "$arg" in
    --no-system) SYSTEM=0 ;;
    --check) SYSTEM=0; OPTIONS+=("$arg") ;;
    --no-samples) SAMPLES=0 ;;
    *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done
# setup.sh downloads the sample libraries only with --samples, and only for a sample score
if [ "$SAMPLES" = 1 ]; then OPTIONS+=(--samples); fi
if [ "$SYSTEM" = 1 ]; then "$ROOT/system-deps.sh"; fi
exec "$ROOT/setup.sh" ${OPTIONS[@]+"${OPTIONS[@]}"}
