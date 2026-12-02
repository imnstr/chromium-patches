#!/usr/bin/env bash
# build.sh — vanilla Chromium fetch + apply patch set + build.
#
# Target: linux x64 (works for mac/win with minor edits).
# Requires: 100 GB free disk, 32 GB RAM comfortable, 12-core+ CPU for ≤4 h cold
# build. Incremental rebuilds after patch edits take 15-30 min.
#
# Usage:
#   ./build.sh                       # full pipeline: fetch + patch + build
#   ./build.sh --no-fetch            # assume src/ already checked out
#   ./build.sh --milestone 158       # pin a specific stable milestone tag
#   ./build.sh --rebuild             # only rebuild, skip patch re-apply
#
# Env overrides:
#   CHROMIUM_WORKDIR   where depot_tools + src live (default: ~/chromium-build)
#   PATCHES_DIR        this patch set's root (default: next to build.sh/..)
#   MILESTONE          Chromium stable milestone (default: latest stable at run)
#   BUILD_JOBS         ninja parallelism (default: auto)

set -euo pipefail

WORKDIR="${CHROMIUM_WORKDIR:-$HOME/chromium-build}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PATCHES_DIR="${PATCHES_DIR:-$ROOT/patches}"
STUBS_DIR="${STUBS_DIR:-$ROOT/source-stubs}"
MILESTONE="${MILESTONE:-}"
BUILD_JOBS="${BUILD_JOBS:-$(nproc 2>/dev/null || echo 8)}"

DO_FETCH=1
REBUILD_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-fetch)    DO_FETCH=0;             shift ;;
    --milestone)   MILESTONE="$2";         shift 2 ;;
    --rebuild)     REBUILD_ONLY=1;         shift ;;
    -h|--help)
      sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
done

mkdir -p "$WORKDIR"
cd "$WORKDIR"

# Step 1 — depot_tools
if [[ ! -d depot_tools ]]; then
  echo "[build] cloning depot_tools"
  git clone https://chromium.googlesource.com/chromium/tools/depot_tools.git
fi
export PATH="$WORKDIR/depot_tools:$PATH"

# Step 2 — fetch Chromium source
if [[ $DO_FETCH -eq 1 && $REBUILD_ONLY -eq 0 ]]; then
  if [[ ! -d src ]]; then
    echo "[build] fetch chromium (this takes ~1 h on cold cache)"
    fetch --nohooks --no-history chromium
    cd src
    ./build/install-build-deps.sh --no-prompt
    cd ..
  fi
  cd src
  if [[ -n "$MILESTONE" ]]; then
    echo "[build] checkout stable milestone $MILESTONE"
    git fetch --depth 1 origin "refs/tags/$MILESTONE:refs/tags/$MILESTONE" || true
    git checkout "tags/$MILESTONE" || git checkout "$MILESTONE"
  fi
  gclient sync -D --force --nohooks
  gclient runhooks
  cd ..
fi

cd "$WORKDIR/src"

# Step 3 — copy source stubs into their canonical locations
if [[ $REBUILD_ONLY -eq 0 ]]; then
  echo "[build] copy source-stubs into media/capture/video/"
  cp -v "$STUBS_DIR/mpx_reader.cc"             media/capture/video/mpx_reader.cc
  cp -v "$STUBS_DIR/mpx_reader.h"              media/capture/video/mpx_reader.h
  cp -v "$STUBS_DIR/c920_capability_baseline.h" media/capture/video/c920_capability_baseline.h
fi

# Step 4 — apply patches
if [[ $REBUILD_ONLY -eq 0 ]]; then
  echo "[build] apply patches from $PATCHES_DIR"
  # Reset any prior patch state so re-runs are reproducible.
  git -C . stash push --include-untracked -m "pre-liveness-patches" >/dev/null 2>&1 || true
  for p in "$PATCHES_DIR"/0001-*.patch \
           "$PATCHES_DIR"/0002-*.patch \
           "$PATCHES_DIR"/0003-*.patch \
           "$PATCHES_DIR"/0004-*.patch \
           "$PATCHES_DIR"/0005-*.patch; do
    [[ -f "$p" ]] || { echo "[build] missing patch: $p" >&2; exit 2; }
    echo "[build] applying $(basename "$p")"
    # --recount: ignore line-count numbers in @@ hunks, re-derive from context.
    # --3way:    fall back to 3-way merge when context drifts.
    # --ignore-whitespace: tolerate stray whitespace in hunks.
    if ! git apply --recount --3way --ignore-whitespace "$p"; then
      echo "[build] patch failed: $p" >&2
      echo "[build] read $(basename "$p" .patch).NOTES.md for anchor hints" >&2
      exit 2
    fi
  done
fi

# Step 5 — gn gen
echo "[build] gn gen out/Release"
mkdir -p out/Release
cat > out/Release/args.gn <<'GN'
is_debug = false
is_official_build = false
symbol_level = 0
enable_nacl = false
blink_symbol_level = 0
dcheck_always_on = false
treat_warnings_as_errors = false
use_remoteexec = false
GN
gn gen out/Release

# Step 6 — build
echo "[build] autoninja chrome (-j$BUILD_JOBS)"
autoninja -C out/Release -j"$BUILD_JOBS" chrome

# Step 7 — package output
BIN="$WORKDIR/src/out/Release/chrome"
PKG="$ROOT/dist/chrome-liveness-$(date +%Y%m%d-%H%M%S).tar.gz"
mkdir -p "$(dirname "$PKG")"
echo "[build] packaging $PKG"
tar -C "$WORKDIR/src/out" --exclude='*.o' --exclude='*.a' --exclude='*.ninja*' \
    --exclude='obj' --exclude='gen' \
    -czf "$PKG" Release

echo
echo "[build] done. binary: $BIN"
echo "[build] tarball:      $PKG"
echo
echo "Run patched Chromium:"
echo "  export CHROME_FAKE_VIDEO_SRC=/abs/clip.mpx"
echo "  export CHROME_FAKE_AUDIO_SRC=/abs/room.wav"
echo "  $BIN --user-data-dir=/tmp/liveness-profile-1 https://www.ozforensics.com/trynow"
