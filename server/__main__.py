"""Launcher.

    python -m server                 start on a random free port with a fresh token, open the browser
    python -m server --no-browser    same, for the login service
    python -m server open            open the already-running instance in the browser
    python -m server --desktop       used by the desktop shell: prints `TVWS_READY {"url","token"}` on stdout
                                     when listening, and exits when stdin closes (shell quit or crashed)
    PORT=8000 python -m server       fixed port (e.g. for the Vite dev proxy)

The URL + token of the running instance are written to <data dir>/launch.json (0600) so
`open` (and later the desktop shell) can reach it. The token travels to the page in the URL
fragment (#t=...), which browsers never send to servers or put in Referer headers.
"""

import argparse
import atexit
import json
import os
import secrets
import socket
import stat
import sys
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _data_dir():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.config import data_dir
    return data_dir()


def _launch_file():
    return os.path.join(_data_dir(), "launch.json")


def _write_private(path, obj):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def running_instance():
    """launch.json of a live server using this data dir, else None."""
    import requests
    try:
        with open(_launch_file(), encoding="utf-8") as f:
            info = json.load(f)
        r = requests.get(info["url"] + "/api/auth", headers={"Authorization": "Bearer " + info["token"]}, timeout=3)
        return info if r.ok and r.json().get("ok") else None
    except Exception:
        return None


def open_running():
    info = running_instance()
    if not info:
        print("chart server is not running. Start it with: python -m server", file=sys.stderr)
        return 1
    webbrowser.open(f"{info['url']}/#t={info['token']}")
    print(info["url"])
    return 0


def attach_desktop(info):
    """Desktop shell started while another server (e.g. the launchd service) owns the data dir:
    hand that one to the shell instead of running a second alert engine on the same files.
    Exit when it goes away (the shell then restarts us and we start our own) or when stdin closes."""
    import threading
    import time
    print("TVWS_READY " + json.dumps({"url": info["url"], "token": info["token"]}), flush=True)
    done = threading.Event()

    def watch_stdin():
        try:
            while sys.stdin.buffer.read(1024):
                pass
        except Exception:
            pass
        done.set()
    threading.Thread(target=watch_stdin, daemon=True).start()
    while not done.wait(10):
        if not running_instance():
            break


def _exit_when_stdin_closes(server):
    """The desktop shell keeps our stdin open; EOF means it is gone -> shut down instead of lingering."""
    import threading

    def watch():
        try:
            while sys.stdin.buffer.read(1024):
                pass
        except Exception:
            pass
        server.should_exit = True
    threading.Thread(target=watch, daemon=True, name="stdin-watch").start()


def serve(open_browser, desktop=False):
    import uvicorn

    # one server per data dir: two alert engines would fire twice and overwrite each other's files
    other = running_instance()
    if other:
        if desktop:
            return attach_desktop(other)
        print(f"already running at {other['url']} - opening it", flush=True)
        if open_browser:
            webbrowser.open(f"{other['url']}/#t={other['token']}")
        return

    host = os.getenv("HOST", "127.0.0.1")
    os.environ.setdefault("APP_TOKEN", secrets.token_urlsafe(32))
    os.environ["TVWS_LAUNCHER"] = "1"
    token = os.environ["APP_TOKEN"]

    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, int(os.getenv("PORT", "0"))))  # 0 = OS picks a free port
    port = sock.getsockname()[1]
    url_host = "127.0.0.1" if host in ("0.0.0.0", "::") else (f"[{host}]" if ":" in host else host)
    url = f"http://{url_host}:{port}"

    path = _launch_file()
    _write_private(path, {"url": url, "token": token, "pid": os.getpid()})

    def cleanup():
        try:  # only our own file: a newer instance may have replaced it
            with open(path, encoding="utf-8") as f:
                if json.load(f).get("pid") == os.getpid():
                    os.remove(path)
        except (OSError, ValueError):
            pass
    atexit.register(cleanup)

    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.app import app, save_state  # import the object (not a string) so frozen builds work
    config = uvicorn.Config(app, log_level="info", access_log=False)
    server = uvicorn.Server(config)
    if desktop:  # no terminal: keep a rotating log in <data dir>/logs
        import logging
        from logging.handlers import RotatingFileHandler
        os.makedirs(os.path.join(_data_dir(), "logs"), exist_ok=True)
        fh = RotatingFileHandler(os.path.join(_data_dir(), "logs", "server.log"), maxBytes=2_000_000, backupCount=3,
                                 encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        for name in ("", "uvicorn"):  # uvicorn.error propagates to uvicorn
            logging.getLogger(name).addHandler(fh)
    orig_shutdown = server.shutdown

    async def shutdown(sockets=None):  # uvicorn re-raises SIGTERM after this, so atexit alone is not enough
        await orig_shutdown(sockets)
        save_state()
        cleanup()
    server.shutdown = shutdown
    orig = server.startup

    async def startup(sockets=None):
        await orig(sockets)
        if desktop:
            print("TVWS_READY " + json.dumps({"url": url, "token": token}), flush=True)
        elif open_browser:
            webbrowser.open(f"{url}/#t={token}")
    server.startup = startup
    if desktop:
        _exit_when_stdin_closes(server)
    print(f"chart server: {url}  (open again: python -m server open)", flush=True)
    server.run(sockets=[sock])


def main():
    p = argparse.ArgumentParser(prog="python -m server")
    p.add_argument("command", nargs="?", choices=["serve", "open"], default="serve")
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--desktop", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.command == "open":
        return open_running()
    serve(open_browser=not a.no_browser, desktop=a.desktop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
