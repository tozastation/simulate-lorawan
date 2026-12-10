#!/usr/bin/env bash
set -euo pipefail

# macOS (Apple Silicon / Intel) native setup script for ns-3.30.1 + tarako + Jupyter analysis
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SIM_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$SIM_DIR/.." && pwd)"

NS3_ARCHIVE="$REPO_ROOT/research_lorawan_network/simulator/ns-allinone-3.30.1.tar.bz2"
TARAKO_MOD="$REPO_ROOT/ns3-tarako-module"
TARAKO_SCRATCH="$REPO_ROOT/ns3-tarako-scratch"
NS3_DIR="$SIM_DIR/ns-3.30.1"

if [ ! -d "$NS3_DIR" ]; then
  echo "==> Extracting ns-3.30.1..."
  mkdir -p "$NS3_DIR"
  tar -xjf "$NS3_ARCHIVE" -C "$NS3_DIR" --strip-components=2 ns-allinone-3.30.1/ns-3.30.1
fi

if [ ! -d "$NS3_DIR/src/lorawan" ]; then
  echo "==> Cloning signetlabdei/lorawan (v0.3.0)..."
  git clone --branch v0.3.0 --depth 1 https://github.com/signetlabdei/lorawan.git "$NS3_DIR/src/lorawan"
fi

echo "==> Linking tarako module and scratch..."
ln -sfn "$TARAKO_MOD" "$NS3_DIR/src/tarako"
if [ -d "$NS3_DIR/scratch" ] && [ ! -L "$NS3_DIR/scratch" ]; then
  mv "$NS3_DIR/scratch" "$NS3_DIR/scratch.orig"
fi
ln -sfn "$TARAKO_SCRATCH" "$NS3_DIR/scratch"

# Avoid case-insensitive macOS collision between ns-3's VERSION file and C++ <version> header
if [ -f "$NS3_DIR/VERSION" ]; then
  mv "$NS3_DIR/VERSION" "$NS3_DIR/NS3_VERSION"
  sed -i '' 's/open("VERSION"/open("NS3_VERSION"/' "$NS3_DIR/wscript"
fi
if [ -f "$NS3_DIR/src/lorawan/VERSION" ]; then
  mv "$NS3_DIR/src/lorawan/VERSION" "$NS3_DIR/src/lorawan/LORAWAN_VERSION"
fi

SDK_PATH="$(xcrun --show-sdk-path)"
echo "==> Configuring & building ns-3.30.1..."
cd "$NS3_DIR"
CXXFLAGS="-isystem ${SDK_PATH}/usr/include/c++/v1" \
  python3 ./waf configure \
    --disable-werror \
    --disable-python \
    --enable-tests \
    --enable-modules=tarako,lorawan,lr-wpan,applications,buildings,point-to-point,energy,mobility,propagation,spectrum,network,core

python3 ./waf build -j"$(sysctl -n hw.ncpu)"

echo "==> Setting up Python analysis environment (.venv)..."
cd "$SIM_DIR"
if command -v uv >/dev/null 2>&1; then
  uv sync
else
  mise exec uv@0.9.11 python@3.13.3 -- uv sync
fi

echo "==> Done!"
