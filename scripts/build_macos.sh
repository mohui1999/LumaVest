#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
BUILD_VENV=".build-venv"
if [[ ! -x "$BUILD_VENV/bin/python" ]]; then
  python3 -m venv "$BUILD_VENV"
fi
"$BUILD_VENV/bin/python" -m pip install -e '.[desktop,build]'
(cd web && npm ci && npm run build)
find build dist_pkg -depth -delete 2>/dev/null || true
"$BUILD_VENV/bin/python" -m PyInstaller --noconfirm --clean packaging/lumavest.spec
test -d dist/LumaVest.app
mkdir -p dist_pkg
hdiutil create -volname "LumaVest" -srcfolder dist/LumaVest.app -ov -format UDZO dist_pkg/LumaVest.dmg
echo "完成：$ROOT_DIR/dist_pkg/LumaVest.dmg"
