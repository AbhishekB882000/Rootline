"""Entry point: ``python main.py``."""
import sys

from serial_dbg.app import run

if __name__ == "__main__":
    sys.exit(run())
