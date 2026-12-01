"""Entry point: ``python energy_meter_app.py`` (or Energy_Meter.bat, which sets up the environment)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from energy_meter.app import main  # noqa: E402

if __name__ == "__main__":
    main()
