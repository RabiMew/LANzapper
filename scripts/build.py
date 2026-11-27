#!/usr/bin/env python3
"""Build helper for LANzapper.

Builds the mobile PWA frontend (`web/`), bundles `web/dist/` into
`server/lanzapper/static/`, and optionally packages a single-file
PyInstaller executable (`--exe`).
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = REPO_ROOT / "web"
WEB_DIST_DIR = WEB_DIR / "dist"
SERVER_DIR = REPO_ROOT / "server"
STATIC_DIR = SERVER_DIR / "lanzapper" / "static"
ENTRYPOINT = SERVER_DIR / "lanzapper" / "__main__.py"
BUILD_DIR = REPO_ROOT / "build"
DIST_DIR = REPO_ROOT / "dist"

PYINSTALLER_HIDDEN_IMPORTS = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "pystray._win32",
    "PIL._tkinter_finder",
    "lanzapper.adapters.manager",
    "lanzapper.adapters.browser",
    "lanzapper.adapters.keysim",
    "lanzapper.adapters.kodi",
    "lanzapper.adapters.mpc",
    "lanzapper.adapters.mpv_ipc",
    "lanzapper.adapters.potplayer",
    "lanzapper.adapters.process",
    "lanzapper.adapters.vlc",
    "lanzapper.adapters.win32_audio",
    "lanzapper.adapters.win32_input",
    "lanzapper.adapters.win32_process",
]


def _run(cmd: list[str], *, cwd: Path = REPO_ROOT) -> None:
    print(f"[build] Running: {' '.join(cmd)} (cwd={cwd})")
    subprocess.run(cmd, cwd=str(cwd), check=True)


def _find_npm() -> str:
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        raise FileNotFoundError(
            "npm was not found in PATH. Please install Node.js (>=18) to build `web/`."
        )
    return npm


def clean_outputs() -> None:
    """Remove generated build directories."""
    for path in (STATIC_DIR, WEB_DIST_DIR, BUILD_DIR, DIST_DIR):
        if path.exists():
            print(f"[build] Removing {path.relative_to(REPO_ROOT)}")
            shutil.rmtree(path)


def build_frontend(*, force_install: bool = False) -> None:
    """Install dependencies (if needed) and build the Vite PWA frontend."""
    npm = _find_npm()
    node_modules = WEB_DIR / "node_modules"
    if force_install or not node_modules.exists():
        install_cmd = "ci" if (WEB_DIR / "package-lock.json").exists() else "install"
        _run([npm, install_cmd], cwd=WEB_DIR)
    _run([npm, "run", "build"], cwd=WEB_DIR)


def copy_static_assets() -> tuple[int, int]:
    """Copy `web/dist/` into `server/lanzapper/static/`."""
    index_html = WEB_DIST_DIR / "index.html"
    if not index_html.is_file():
        raise FileNotFoundError(
            f"Frontend build output not found at {index_html}. Run without --skip-web first."
        )

    if STATIC_DIR.exists():
        shutil.rmtree(STATIC_DIR)
    shutil.copytree(WEB_DIST_DIR, STATIC_DIR)

    files = [p for p in STATIC_DIR.rglob("*") if p.is_file()]
    total_bytes = sum(p.stat().st_size for p in files)
    print(
        f"[build] Bundled {len(files)} files ({total_bytes / 1024:.1f} KiB) "
        f"-> {STATIC_DIR.relative_to(REPO_ROOT)}"
    )
    return len(files), total_bytes


def build_executable(*, windowed: bool = False) -> Path:
    """Package LANzapper into a single-file PyInstaller executable."""
    if importlib.util.find_spec("PyInstaller") is None:
        raise RuntimeError(
            'PyInstaller is not installed. Install optional build deps first:\n'
            '  pip install -e ".[build]"'
        )
    if not (STATIC_DIR / "index.html").is_file():
        raise FileNotFoundError(
            f"Bundled static assets missing at {STATIC_DIR}. Cannot package executable."
        )

    add_data = f"{STATIC_DIR}{os.pathsep}lanzapper/static"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        "LANzapper",
        "--paths",
        str(SERVER_DIR),
        "--add-data",
        add_data,
    ]
    if windowed:
        cmd.append("--windowed")
    for mod in PYINSTALLER_HIDDEN_IMPORTS:
        cmd.extend(["--hidden-import", mod])
    cmd.append(str(ENTRYPOINT))

    _run(cmd, cwd=REPO_ROOT)

    exe_name = "LANzapper.exe" if sys.platform == "win32" else "LANzapper"
    output_path = DIST_DIR / exe_name
    print(f"[build] Single-file executable ready: {output_path}")
    return output_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build LANzapper frontend assets into server/lanzapper/static/ (and optional --exe)."
    )
    parser.add_argument(
        "--skip-web",
        action="store_true",
        help="Skip `npm run build` and reuse existing `web/dist/`.",
    )
    parser.add_argument(
        "--install-web",
        action="store_true",
        help="Run `npm ci` / `npm install` in `web/` before building.",
    )
    parser.add_argument(
        "--exe",
        action="store_true",
        help="Build a single-file PyInstaller executable in `dist/`.",
    )
    parser.add_argument(
        "--windowed",
        action="store_true",
        help="Used with --exe: hide the console window (tray-only mode).",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Clean generated static/dist/build outputs before building.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.clean:
        clean_outputs()
    if not args.skip_web:
        build_frontend(force_install=args.install_web)
    copy_static_assets()
    if args.exe:
        build_executable(windowed=args.windowed)
    print("[build] Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
