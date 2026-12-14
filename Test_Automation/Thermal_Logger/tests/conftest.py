from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rootline_common.testing import cfg_dir, data_root  # noqa: E402,F401  (fixtures)
