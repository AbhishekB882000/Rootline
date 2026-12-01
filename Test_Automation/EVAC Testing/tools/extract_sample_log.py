"""Copy the sample UART boot log out of docs/EVAC_Charger_Info_Sheet.xlsx into
tests/fixtures/sample_uart_boot.log (the UART parser's unit-test fixture).

    .venv\\Scripts\\python.exe tools\\extract_sample_log.py
"""
from __future__ import annotations

import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent


def main() -> int:
    import openpyxl
    wb = openpyxl.load_workbook(APP_DIR / "docs" / "EVAC_Charger_Info_Sheet.xlsx", data_only=True)
    best = ""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and "Starting Bootloader" in cell.value and len(cell.value) > len(best):
                    best = cell.value
    if not best:
        print("no sample log found in the info sheet")
        return 1
    out = APP_DIR / "tests" / "fixtures" / "sample_uart_boot.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(best, encoding="utf-8")
    print(f"wrote {out.relative_to(APP_DIR)} ({len(best)} chars)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
