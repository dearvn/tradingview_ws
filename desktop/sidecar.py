"""PyInstaller entry point for the bundled chart server (the desktop app's sidecar)."""
import multiprocessing
import sys

from server.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
