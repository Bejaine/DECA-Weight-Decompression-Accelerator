#!/usr/bin/env bash
# Ubuntu 22.04 / 24.04 / 26.04 (also runs inside the Fedora distrobox).
# Installs: bsc (official prebuilt tarball), Yosys, nextpnr (if packaged),
# Icarus Verilog, and a Python venv with numpy/matplotlib/pytest/torch.
#   ./setup/setup_ubuntu.sh            # everything
#   NO_TORCH=1 ./setup/setup_ubuntu.sh # skip torch/transformers (RTL person)
set -euo pipefail
BSC_VER=${BSC_VER:-2026.01}
PREFIX=${PREFIX:-$HOME/.local/opt}
. /etc/os-release
case "$VERSION_ID" in 22.04|24.04|26.04) REL=$VERSION_ID ;; *) REL=24.04; echo "untested Ubuntu $VERSION_ID, trying the 24.04 build" ;; esac

sudo apt-get update
sudo apt-get install -y build-essential git curl make python3 python3-venv python3-pip \
     yosys iverilog tcl libgmp10 zlib1g
sudo apt-get install -y nextpnr-ecp5 || echo "nextpnr-ecp5 not packaged here: skip Fmax, report logic depth"

TAR=bsc-$BSC_VER-ubuntu-$REL
if ! [ -x "$PREFIX/$TAR/bin/bsc" ]; then
  mkdir -p "$PREFIX" && cd "$PREFIX"
  curl -fL -O "https://github.com/B-Lang-org/bsc/releases/download/$BSC_VER/$TAR.tar.gz"
  tar xzf "$TAR.tar.gz" && rm "$TAR.tar.gz"
  cd - >/dev/null
fi
LINE="export PATH=\"$PREFIX/$TAR/bin:\$PATH\""
grep -qxF "$LINE" ~/.bashrc || echo "$LINE" >> ~/.bashrc
export PATH="$PREFIX/$TAR/bin:$PATH"

ROOT=$(cd "$(dirname "$0")/.." && pwd)
python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/pip" install -q --upgrade pip
"$ROOT/.venv/bin/pip" install -q numpy matplotlib pytest
if [ -z "${NO_TORCH:-}" ]; then
  "$ROOT/.venv/bin/pip" install -q torch --index-url https://download.pytorch.org/whl/cpu
  "$ROOT/.venv/bin/pip" install -q transformers
fi

echo; echo "== versions (paste these into the report's methodology section) =="
bsc -v 2>&1 | head -1; yosys -V; iverilog -V | head -1
echo; echo "Open a new shell (or: source ~/.bashrc), then:"
echo "  source .venv/bin/activate && make test && make sim W=8 L=8 && make smoke BACKEND=both"
