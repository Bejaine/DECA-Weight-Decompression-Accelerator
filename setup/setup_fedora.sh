#!/usr/bin/env bash
# Fedora 44 (KDE or any spin).
#
# bsc is not in the Fedora repos and upstream ships no Fedora binary, so:
#
#   ./setup/setup_fedora.sh            (default, recommended)
#       Creates an Ubuntu 24.04 distrobox named "deca" and runs the Ubuntu
#       setup inside it. Your home directory is shared, so you edit in
#       Kate/VS Code on Fedora as usual and run `make` inside the box.
#       Both teammates then have the SAME bsc and the SAME Yosys version,
#       which matters: LUT counts differ between Yosys releases.
#
#   ./setup/setup_fedora.sh native
#       Builds bsc from source with Fedora's GHC (about 30-60 min) and uses
#       Fedora's Yosys. Use only if you cannot use containers.
set -euo pipefail
MODE=${1:-distrobox}
ROOT=$(cd "$(dirname "$0")/.." && pwd)

if [ "$MODE" = distrobox ]; then
  sudo dnf install -y distrobox podman
  distrobox list | grep -qw deca || distrobox create --yes --name deca --image ubuntu:24.04
  distrobox enter deca -- bash -lc "cd '$ROOT' && NO_TORCH='${NO_TORCH:-}' ./setup/setup_ubuntu.sh"
  echo; echo "Done. Every work session:"
  echo "  distrobox enter deca"
  echo "  cd $ROOT && source .venv/bin/activate && make test"
  exit 0
fi

# ---------------- native build ----------------
BSC_VER=${BSC_VER:-2026.01}
PREFIX=${PREFIX:-$HOME/.local/opt/bsc-$BSC_VER}
sudo dnf install -y gcc gcc-c++ make git autoconf gperf flex bison pkgconf-pkg-config \
     ghc ghc-regex-compat-devel ghc-syb-devel ghc-old-time-devel ghc-split-devel \
     tcl-devel gmp-devel zlib-devel iverilog yosys python3 python3-pip
sudo dnf install -y nextpnr || echo "nextpnr not installed: skip Fmax, report logic depth"

if ! [ -x "$PREFIX/bin/bsc" ]; then
  SRC=$(mktemp -d)
  git clone --recursive --depth 1 --branch "$BSC_VER" https://github.com/B-Lang-org/bsc "$SRC/bsc"
  make -C "$SRC/bsc" -j"$(nproc)" GHCJOBS=4 install-src PREFIX="$PREFIX"
fi
LINE="export PATH=\"$PREFIX/bin:\$PATH\""
grep -qxF "$LINE" ~/.bashrc || echo "$LINE" >> ~/.bashrc
export PATH="$PREFIX/bin:$PATH"

python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/pip" install -q --upgrade pip
"$ROOT/.venv/bin/pip" install -q numpy matplotlib pytest
if [ -z "${NO_TORCH:-}" ]; then
  "$ROOT/.venv/bin/pip" install -q torch --index-url https://download.pytorch.org/whl/cpu
  "$ROOT/.venv/bin/pip" install -q transformers
fi
bsc -v 2>&1 | head -1; yosys -V
echo "Open a new shell, then: source .venv/bin/activate && make test && make sim W=8 L=8"
