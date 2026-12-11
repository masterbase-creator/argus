"""PyInstaller entry script for the desktop app (see argus/desktop.py)."""
import multiprocessing

from argus.desktop import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
