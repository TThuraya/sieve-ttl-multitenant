#!/bin/bash
# One-time setup:
#   1. clones the SIEVE authors' code (NSDI24-SIEVE) at the exact commit we used,
#   2. applies our patch (our algorithms + 6 libCacheSim bug fixes + the benchmark driver),
#   3. builds libCacheSim with TTL support -> NSDI24-SIEVE/libCacheSim/_build/bin/{bench,cachesim}
#      (and the default build without TTL support -> _build_plain/bin/cachesim, for validation),
#   4. builds our standalone tools -> bin/,
#   5. creates a Python virtual environment (.venv) for the analysis and plotting scripts.
# Safe to re-run: every step is skipped if it is already done.
set -euo pipefail
cd "$(dirname "$0")"

UPSTREAM=https://github.com/cacheMon/NSDI24-SIEVE.git
COMMIT=0861f82
LCS=NSDI24-SIEVE/libCacheSim
JOBS=${JOBS:-4}

need() { command -v "$1" >/dev/null 2>&1 || { echo "missing: $1 ($2)"; MISSING=1; }; }
MISSING=0
need git "install git"
need cmake "macOS: brew install cmake | Ubuntu: sudo apt install cmake"
need pkg-config "macOS: brew install pkg-config | Ubuntu: sudo apt install pkg-config"
need make "macOS: xcode-select --install | Ubuntu: sudo apt install build-essential"
need python3 "install Python 3.9 or newer"
need zstd "macOS: brew install zstd | Ubuntu: sudo apt install zstd (needed to download traces)"
need curl "install curl"
if [ "$MISSING" = 1 ]; then
  echo
  echo "Install the missing tools, plus libCacheSim's libraries:"
  echo "  macOS:  brew install cmake pkg-config argp-standalone glib zstd"
  echo "  Ubuntu: sudo apt install build-essential cmake pkg-config libglib2.0-dev libzstd-dev zstd curl git python3-venv"
  exit 1
fi

echo "== 1/5 authors' code (NSDI24-SIEVE @ $COMMIT)"
if [ ! -d NSDI24-SIEVE/.git ]; then
  git clone --quiet "$UPSTREAM" NSDI24-SIEVE
fi
git -C NSDI24-SIEVE checkout --quiet "$COMMIT"

echo "== 2/5 our patch"
PATCH="$PWD/libcachesim/sieve_extensions.patch"
if git -C NSDI24-SIEVE apply --reverse --check "$PATCH" 2>/dev/null; then
  echo "already applied"
else
  git -C NSDI24-SIEVE apply "$PATCH"
  echo "applied"
fi

echo "== 3/5 libCacheSim (TTL build)"
mkdir -p "$LCS/_build"
( cd "$LCS/_build" && cmake -DCMAKE_BUILD_TYPE=Release -DSUPPORT_TTL=ON .. > cmake.log 2>&1 \
  || { echo "cmake failed, see $LCS/_build/cmake.log"; exit 1; } )
( cd "$LCS/_build" && make -j"$JOBS" bench cachesim > make.log 2>&1 \
  || { tail -30 make.log; echo "build failed, see $LCS/_build/make.log"; exit 1; } )
ls -1 "$LCS/_build/bin/bench" "$LCS/_build/bin/cachesim"
# the authors' default build (no TTL support), used by validation/validate.sh
mkdir -p "$LCS/_build_plain"
( cd "$LCS/_build_plain" && cmake -DCMAKE_BUILD_TYPE=Release .. > cmake.log 2>&1 && make -j"$JOBS" cachesim > make.log 2>&1 \
  || { echo "plain build failed, see $LCS/_build_plain/"; exit 1; } )
ls -1 "$LCS/_build_plain/bin/cachesim"

echo "== 4/5 our tools"
make -s all
ls bin

echo "== 5/5 Python environment"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt
echo
echo "Setup complete. Next: bash scripts/quickstart.sh  (a minute or two, ~100 MB download)"
