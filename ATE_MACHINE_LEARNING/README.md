# EV charger ATE

The specification is in [ATE_SPEC.md](ATE_SPEC.md). [SKILLS_MAP.md](SKILLS_MAP.md) shows
which existing script covers which skill.

## Status

Layers 1 (connections), 2 (skills) and 3 (brain) are built and run against **simulated
devices only**. Real device adapters that wrap the EVAC drivers are written in
`ate/real/`, but they have only been tested with fake drivers, never on hardware.
Layer 4 (AI) is not built.

## Layout

| Path | What |
|---|---|
| `settings/connections.json` | Per link: time limits, retries, loss action, port, and the script it will wrap |
| `ate/connections/link.py` | One link: health check, time limit, retries, no blind resend, responsible side |
| `ate/connections/bench.py` | All links, the loss rules and the safe state on every exit |
| `ate/connections/policy.py` | What a lost link means: ATE_ERROR, NOT_TESTED or NOT_VERIFIED |
| `settings/skills.json` | Frames, OCPP payloads, methods table and poll times, each with its source |
| `ate/skills/charger.py` | BLE, CMS, RMS and RFID skills: identify, mode, start, stop, reset |
| `ate/skills/station.py` | IO card, meters, load, DSO and UART skills, and timed watches |
| `ate/skills/methods.py` | The start, stop, reset and power-cut methods, and which are usable now |
| `ate/skills/interfaces.py` | What a real adapter for each link must offer |
| `settings/limits.json` | Pass/fail limits, time limits, ratings, models and the station's load |
| `ate/brain/run.py` | TC01 to TC13 in the spec's run order, with the safe state on every exit |
| `ate/brain/identify.py` | Part number and version → rating and model; mismatch stops the run |
| `ate/brain/chooser.py` | Method chooser: usable, least used, then seeded random; every choice recorded |
| `ate/brain/db.py` | SQLite: part numbers, units, runs, results, method use |
| `ate/brain/explain.py` | Likely causes of a failure (spec section 10 rules) |
| `ate/brain/report.py` | `report.json` and `report.txt` |
| `ate/real/` | Real adapters around the EVAC drivers. NOT RUN ON HARDWARE YET |
| `ate/sim/` | SIMULATION ONLY: a simulated charger and one device per link, with fault injection |
| `tests/` | Tests of every rule, including failure and timeout paths |

## Run

From this folder, with the shared Python environment:

```
..\Test_Automation\_common\.venv\Scripts\python.exe -m pytest
..\Test_Automation\_common\.venv\Scripts\python.exe -m ate health
```

`ate health` checks every link of the simulated station and writes the journal to
`runs\<time>\connections.jsonl`.

```
..\Test_Automation\_common\.venv\Scripts\python.exe -m ate run --seed 5
..\Test_Automation\_common\.venv\Scripts\python.exe -m ate run --mode 1 --fault relay_stuck
..\Test_Automation\_common\.venv\Scripts\python.exe -m ate partnumber add <part_number> 7.4 "Spin LC"
..\Test_Automation\_common\.venv\Scripts\python.exe -m ate partnumber list
```

`ate run` runs TC01 to TC13 on the simulated station (options: `--mode 0|1`,
`--load regen|resistive|none`, `--fault <name>`, `--seed`). It writes `report.json`,
`report.txt` and the journal to `runs\<time>\`, and uses its own database
`runs\sim_ate.sqlite`. `ate partnumber` edits the real part number table in
`data\ate.sqlite`.

## Use from code

```python
from ate.connections import Bench, load
from ate.sim import SimWorld, make_devices

settings = load()
with Bench(settings, make_devices(SimWorld()), run_dir) as bench:
    bench.health_all()
    io = bench.link("io_card")
    io.command(
        "CP 9V",
        lambda: io.device.set_cp("9V"),
        confirm=lambda: io.device.read_cp() == "9V",
    )
# Leaving the block, by any route, runs the safe state and saves the journal.
```

`read()` is for messages that change nothing, and retries them. `command()` is for
messages that change something. After a failure it reads the real state with `confirm`,
and it sends again only if that state shows the command did not take effect.

Real hardware is refused unless the settings mode is not `sim` **and** `allow_real=True`
is passed. That happens only when the user asks for it in the session.

## Skills

```python
from ate.skills import Skills

with Bench(settings, make_devices(SimWorld()), run_dir) as bench:
    skills = Skills(bench)
    mode = skills.ble.read_mode()  # Observation: value 0, 1 or None (mode unknown)
    standby = skills.meter.measure_standby()
    for level in ("12V", "9V", "6V"):
        skills.io.set_cp(level)
    t0 = skills.meter.now()
    sent = skills.methods.run("start", "cms")  # Sent: accepted, reply, time
    watch = skills.meter.wait_current_at_least(15.0, since_t=t0, limit_s=5.0)
    # watch.met, watch.seconds, watch.value_met, watch.samples
```

Skills report values and times. They never decide PASS or FAIL: that is the brain's job.
Commands to the charger are sent once. If the reply is lost they are not sent again.
