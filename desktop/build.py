"""Build the desktop app.

    python desktop/build.py            web UI -> Python server folder (PyInstaller --onedir) in desktop/build/dist
    python desktop/build.py --app      ... and then `tauri build` (needs Rust; installs desktop/node_modules)

The server folder is shipped as an app resource (tauri.conf.json > bundle.resources) and started by
the shell with `--desktop`. --onedir instead of --onefile: onefile unpacks ~35 MB to a temp dir on
every start (7 s on macOS vs 0.3 s).
"""

import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WIN = sys.platform == "win32"


def run(cmd, cwd=None):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True, shell=WIN and cmd[0] in ("npm", "npx"))


def build_web():
    web = os.path.join(ROOT, "web")
    if not os.path.isdir(os.path.join(web, "node_modules")):
        run(["npm", "ci", "--no-audit", "--no-fund"], cwd=web)
    run(["npm", "run", "build"], cwd=web)


def build_sidecar():
    work = os.path.join(HERE, "build")
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--log-level", "WARN",
         "--name", "tvws-server",
         "--distpath", os.path.join(work, "dist"), "--workpath", os.path.join(work, "work"), "--specpath", work,
         "--paths", ROOT, "--paths", os.path.join(ROOT, "src"),
         "--add-data", f"{os.path.join(ROOT, 'web', 'dist')}{os.pathsep}web/dist",
         "--hidden-import", "server.app",
         "--collect-submodules", "uvicorn",
         "--collect-submodules", "keyring.backends",
         "--copy-metadata", "keyring",
         # research helpers are not used by the server
         "--exclude-module", "pandas", "--exclude-module", "numpy", "--exclude-module", "tkinter",
         os.path.join(HERE, "sidecar.py")])
    print("server ->", os.path.join(work, "dist", "tvws-server"))


def build_app():
    if not os.path.isdir(os.path.join(HERE, "node_modules")):
        run(["npm", "ci", "--no-audit", "--no-fund"], cwd=HERE)
    run(["npx", "tauri", "build"], cwd=HERE)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--app", action="store_true", help="also run `tauri build`")
    p.add_argument("--skip-web", action="store_true")
    a = p.parse_args()
    if not a.skip_web:
        build_web()
    build_sidecar()
    if a.app:
        build_app()
