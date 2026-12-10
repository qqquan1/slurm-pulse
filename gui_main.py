"""PyInstaller entry point: default to tray/GUI mode, pass through extra args."""

import sys

from slurm_pulse.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["gui"]))
