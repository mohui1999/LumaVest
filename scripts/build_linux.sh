#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_VENV="$ROOT_DIR/.build-venv"
ARCH="$(uname -m)"

cd "$ROOT_DIR"
python3 -m venv "$BUILD_VENV"
"$BUILD_VENV/bin/python" -m pip install --upgrade pip
"$BUILD_VENV/bin/python" -m pip install -e ".[desktop,build]"

(cd web && npm ci && npm run build)

rm -rf build dist_pkg
"$BUILD_VENV/bin/python" -m PyInstaller --noconfirm --clean packaging/lumavest.spec
test -x dist/LumaVest/LumaVest

mkdir -p dist_pkg
cp packaging/run_lumavest_web.sh dist/LumaVest/run-web.sh
chmod +x dist/LumaVest/run-web.sh
tar -C dist -czf "dist_pkg/LumaVest-linux-${ARCH}.tar.gz" LumaVest

echo "Linux portable bundle: $ROOT_DIR/dist_pkg/LumaVest-linux-${ARCH}.tar.gz"
echo "Run desktop: $ROOT_DIR/dist/LumaVest/LumaVest"
echo "Run browser: $ROOT_DIR/dist/LumaVest/run-web.sh"
