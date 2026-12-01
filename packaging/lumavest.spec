from pathlib import Path
import sys

root = Path(SPECPATH).parent
web_dist = root / "web" / "dist"
app_icon = root / "packaging" / "LumaVest.icns"

a = Analysis(
    [str(root / "lumavest" / "desktop.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[
        (str(web_dist), "webapp"),
        (str(root / "lumavest" / "db" / "schema.sql"), "lumavest/db"),
        (str(root / "lumavest" / "db" / "migrations"), "lumavest/db/migrations"),
        (str(root / "lumavest" / "data" / "security_master.csv"), "lumavest/data"),
    ],
    hiddenimports=[
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan.on",
        "websockets",
        "websockets.legacy",
        "websockets.legacy.server",
        "wsproto",
    ],
    hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=["tkinter"], noarchive=False,
)
pyz = PYZ(a.pure)
# 使用 onedir：桌面 .app 直接携带运行文件，避免 onefile 每次启动重复解压。
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="LumaVest",
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False)
coll = COLLECT(exe, a.binaries, a.datas, a.zipfiles, name="LumaVest")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="LumaVest.app", icon=str(app_icon),
                 bundle_identifier="com.lumavest.app",
                 info_plist={
                     "CFBundleShortVersionString": "0.1.0",
                     "CFBundleVersion": "1",
                     "LSMinimumSystemVersion": "11.0",
                 })
