"""Stands in for MQTTX in tests, printing exactly what MQTTX 1.10.1 was seen to print.

`sub` prints the lines a test put in a script file, and `pub` records its arguments.
The behaviour comes from environment variables, so a test controls a separate process.
"""

import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    # Real MQTTX (Node) always writes UTF-8. Python would use the PC's code page for a
    # pipe instead, which can't encode "√", so the test would pass or fail by PC locale.
    sys.stdout.reconfigure(encoding="utf-8")
    arguments = sys.argv[1:]
    folder = Path(os.environ["FAKE_MQTTX_DIR"])
    if arguments[0] == "pub":
        with open(folder / "published.jsonl", "a", encoding="utf-8") as log:
            log.write(json.dumps(arguments) + "\n")
        mode = os.environ.get("FAKE_MQTTX_PUB", "ok")
        if mode == "hang":
            time.sleep(60)
        if mode == "refused":
            # What MQTTX really does when it can't connect: prints an error, exits 0.
            print("- Connecting...\n× Error: Connection refused: Not authorized")
            return 0
        print(
            "- Connecting...\n√ Connected\n- Message publishing...\n√ Message published"
        )
        return 0

    with open(folder / "subscribed.jsonl", "a", encoding="utf-8") as log:
        log.write(json.dumps(arguments) + "\n")
    print("- Connecting...\n√ Connected", flush=True)
    print(
        "- Subscribing to rms/dev/ac/x/#...\n√ Subscribed to rms/dev/ac/x/#", flush=True
    )
    script = folder / "script.txt"
    position = 0
    while True:
        if script.exists():
            lines = script.read_text(encoding="utf-8").splitlines()
            for line in lines[position:]:
                if line == "EXIT":
                    script.unlink()
                    return 3
                print(line, flush=True)
            position = len(lines)
        time.sleep(0.02)


if __name__ == "__main__":
    sys.exit(main())
