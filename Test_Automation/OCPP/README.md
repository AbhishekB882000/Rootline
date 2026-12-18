# OCPP

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

Two things live here:

- **The test CSMS** (`csms/`): a central system with a screen, for testing real charge points. See [Test CSMS](#test-csms).
- **The `ocpp` library** (`ocpp/`): the JSON variant of the Open Charge Point Protocol. It handles message framing, schema validation, routing and serialisation, and has no user interface. The full specification is in [md_files/](md_files/00-README.md).

| Version | Package | Status | In the test CSMS |
|---|---|---|---|
| OCPP 1.6 (with the Security Extension) | `ocpp.v16` | Stable | Yes |
| OCPP 2.0.1 | `ocpp.v201` | Stable | Yes |
| OCPP 2.1 | `ocpp.experimental.v21` | Experimental | No |

## Test CSMS

Double-click `OCPP_CSMS.bat`, or use **Launch** in the portal. The first run creates `.venv`, which needs Python 3.11+ and internet. The screen opens at `http://127.0.0.1:5100`.

**Connect a charger:**

1. Put the charger and this PC on the same network. On **Connect a charger**, type the charger's ID. If the PC is on more than one network (Wi-Fi and its own hotspot, say), pick the charger's. Both are remembered.
2. Click **Copy** and enter the address on the charger, then restart it: `ws://<this PC>:9091/CP001`. The server, port and path are also shown separately. A longer path such as `/ocpp/CP001` also works, because the last part is taken as the ID.
3. The charger's page opens by itself when it connects. If an attempt fails or is refused, the reason shows on the same page.
4. Allow Python through the PC's firewall when asked. That may be Windows Firewall or company security software such as Symantec. If the Network log shows no connection at all while the charger retries, this is the first thing to check.

**Set up the charger over Bluetooth** (on **Connect a charger**, below the address) writes the address into the charger, instead of typing it on the charger. Turn Bluetooth on, keep the PC within a few metres of the charger, choose **Same Wi-Fi, LAN or hotspot** or **Charger on a SIM** (remembered), and click **Set up charger**. It then:

1. **Finds the charger.** Chargers (BLE names ending in `_` and 4 hex digits, such as `LCMERGERTEST_D6DC`) are listed first, and the one set up last from this PC is chosen. If there are several and none was used before, pick yours in the list and click **Set up charger** again.
2. **Connects over Bluetooth** and reads its settings. An empty **Charger ID** box is filled with the charger's own ID.
3. **Gets the address.** On a SIM it opens the public address for that ID if it isn't open, then waits until the address is ready. A Cloudflare address can take a few minutes to be published (up to 6 min is allowed).
4. **Writes** the server, port and charger ID, reads each back and shows what was stored.
5. **Restarts the charger** (untick **Restart the charger afterwards** under **Charger settings and step-by-step** to skip), which then connects here. The charger ID is added to the allowed IDs, and to the public address's IDs if that has a list.

**Charger settings and step-by-step** shows what the charger holds now, and has **Write the address only**, **Read again** and **Disconnect**.

The firmware stores a path but always dials `/ocpp/<charger ID>` (bench 2026-12-16), so the charger ID is what names it here. A busy charger can take up to a minute to answer. It uses EVAC Testing's BLE driver and item table (`../EVAC Testing`, which must sit next to this folder) and the default BLE password. Every step goes to the Network log as **BLE**.

**Chargers can't connect: ... 'network.csmsAdapterIp' is invalid?** The bench adapter chosen in Rootline's settings isn't connected, usually the Windows hotspot (`192.168.137.1`) being off. The CSMS then listens on this PC only, so chargers on Wi-Fi, LAN or hotspot can't reach it. A charger on a SIM isn't affected, because it uses the public address. Turn the hotspot on, or choose another adapter, then restart the CSMS.

**Like the older in-house CSMS**, so a charger set up for it connects here unchanged:

- **Port 9091** by default. Change it in Settings, or start with `--ws-port`.
- **No subprotocol offered:** it's taken as OCPP 1.6. An unsupported one, such as `ocpp1.5` on its own, is still refused.
- **No ID in the URL** (`ws://<this PC>:9091`): the charger is named after its address, such as `CP-192.168.137.152`, and flagged so the ID gets added. Over the public address an ID is still required.
- **Unanswered pings don't drop the charger.** The CSMS pings every 30 s to keep the link alive, but some firmware ignores pings, so a charger is never disconnected for not answering.

**Charger on a SIM?** A charger on a mobile network reaches the internet, not this PC's private address (`192.168.x.x`), so its connections time out (`ERROR_TIMEOUT` in the charger log). On **Connect a charger**, choose **Charger on a SIM**:

1. Type the charger's ID, such as `CP001`, and click **Open public address**. Only that ID can connect this way. To add another, type its ID and click **Also allow**.
2. Copy the address to the charger exactly as shown: `ws://bore.pub:<port>/CP001`, or `wss://<words>.trycloudflare.com/CP001` when bore.pub can't be reached (below). Or write it over Bluetooth (above).
3. Click **Close public address** when you're done. The top bar shows while it's open.

How it works: the CSMS connects out to the free public relay [bore.pub](https://github.com/ekzhang/bore), which forwards connections on that port back to it (`csms/tunnel.py`). Nothing is installed, there's no account, and no firewall change is needed. The relay passes the bytes on without reading them, and only the charger port is forwarded, never the screen. Limits:

- **It's open to the internet while it's on.** Anyone who finds the port reaches the charger port, so set the allowed IDs. An ID that isn't listed is refused and shown under **Refused connections**. Chargers on your own network aren't affected by the list.
- **Not encrypted through bore.pub.** Traffic is plain `ws://`, as on the local network. Through Cloudflare it's `wss://` to Cloudflare.
- **The charger's own IP isn't visible.** Chargers connected this way show as "the public address (bore.pub)".
- **The port is kept.** The CSMS asks the relay for the same port again after a restart or a network drop, so the charger setting stays valid. If that port has been taken, a new one is given, and a warning at the top says to update the charger.
- **It reopens on the next start** if it was on when the CSMS closed. Start with `--public` to open it straight away.
- **bore.pub is a free service with no guarantee.** On 2026-12-16 its DNS failed for everyone (`[Errno 11002] getaddrinfo failed`, shown now as "Can't look up the relay's address in DNS"). When bore.pub can't be reached (a DNS failure at once, other errors twice in a row), the CSMS opens a **Cloudflare quick tunnel** instead, with the same `cloudflared` EVAC uses (`winget install --id Cloudflare.cloudflared`; path in `tools.OCPP.cloudflaredPath` if it isn't found). The address is then `wss://<words>.trycloudflare.com/<ChargePointId>` (port 443, encrypted), new each time the public address opens, and it waits until public DNS knows the name before showing it, because a charger's network caches a "not found" for minutes. It stays on Cloudflare until closed. **Close public address** keeps the Cloudflare tunnel running in the background, refusing everything that comes through it, so reopening gives the same, already published address at once (a new name took 4-5 minutes to be published on 2026-12-16). Closing the CSMS ends it. Through it the charger's own IP is shown (Cloudflare passes it on). Without cloudflared, the top bar shows **Public address reconnecting** with the reason, and it keeps trying.
- **A SIM locked to the manufacturer's servers** (a private APN) can't reach bore.pub either. If the charger still times out while the top bar shows **Public address open**, use Wi-Fi or Ethernet instead.

**Charger not connecting?** Click **Network log** on the left. It shows what happens before any OCPP message, newest first, and also writes it to the CSMS log and to `network.log` in the session folder of each charger connected at the time:

- **Relay:** connecting to bore.pub, the port it gave, drops and retries. Once a minute with no connections it says so.
- **Public:** each connection to the public address, numbered (`#1`, `#2`, ...), as it arrives. Then what the charger sent, the CSMS's answer, and how long it lasted and who closed it. A charger set to `wss://` shows up here as a TLS handshake.
- **Local:** each connection to the charger port (9091) on your own network, with the same detail.
- **OCPP:** a charge point connecting, refused (and why) or disconnecting.

The log shows the request path, the subprotocols offered, Host and User-Agent, and whether an `Authorization` header was sent. It never shows the header's value or any message content.

**Test public address** (on **Connect a charger**, while it's open) connects to the public address from this PC, out through bore.pub (or Cloudflare) and back. If it passes but no `#` line appears while the charger is retrying, the charger's traffic isn't reaching bore.pub. Check its mobile data and APN, and the host, port and `ws://` set on it.

**What it does:**

| Tab | Use |
|---|---|
| Overview | Everyday control on one page: one button to start or stop charging, the tag, a current limit, live readings, unlock, availability, requests and resets (a reset asks for a second click). Then sessions and charger details. If the charger hasn't sent its details, **Get charger details** asks for them, its status and its configuration |
| All commands | Every command the CSMS can send, grouped by purpose. Each opens a form built from the schema with the known values filled in and the optional fields folded away. It can also be edited as JSON. A checkbox skips the schema check, to send a wrong message on purpose |
| Configuration | Read from the charger when you first open it, with the most used settings first. Change a value and press Enter: `GetConfiguration` and `ChangeConfiguration` on 1.6, `GetBaseReport` and `SetVariables` on 2.0.1 |
| Messages | Every frame with its timing, a filter, and **Problems only** |

**Current limit** sends `SetChargingProfile` with a `TxDefaultProfile` (profile ID 1001, stack level 0), and **Clear** removes that profile only. The charger must support smart charging.

### OCA tests

A pre-check for OCPP 1.6 certification. Click **OCA tests** on the left, or on a charger's page. It runs the charge point test cases of the Open Charge Alliance (OCA) against the connected charger, and says what is wrong and why. It's an in-house tool, not the OCPP Compliance Testing Tool (OCTT), so a pass here isn't a certification result.

1. **About this charger:** what the charger says about itself is already ticked. Check the rest once and click **This is right**. This decides which tests apply, as the PICS does in the test plan.
2. **Cards and test values:** tap a card on the charger, then click **Use last card**. Two cards are needed for the card tests. The other values already follow the test plan.
3. **Run automatic tests** needs nobody. **Run all with your help** asks for one thing at a time: plug in, unplug, tap a card, switch the power. It goes on by itself when the charger reacts. Click **I can't do this** to skip a test.
4. Click a test to see its steps. **Open report** gives one page with every result, step and message, to save or print.

| Result | Meaning |
|---|---|
| Passed | Every check of the case was right |
| Failed | The charger did something the case doesn't allow, or didn't do something it must. The first reason is shown |
| No result | The test couldn't be judged: it was stopped, or the tester couldn't do a step |

**What it covers:** 100 of the 107 charge point cases. The other 7 (TC_074, 077, 078, 083, 084, 086 and 087) need a secure connection (`wss://`), which this CSMS doesn't have. They are listed, but can't be run.

**Good to know:**

- **It changes settings, and puts them back.** After each case it ends the session, cancels its reservations, clears all charging profiles it caused, empties the local list if it sent one, and restores the configuration values it changed. If something can't be put back, the steps say so. A local list that was on the charger before is lost.
- **Offline tests** need no unplugged cable: the CSMS cuts the connection and refuses the charger (HTTP 503) until the test goes on.
- **The car may stay plugged in** between tests that allow it. The OCTT would start each test from an idle charger.
- **Some tests run only if you tick them:** the ones that install firmware or a certificate, or need a fault. The certificates are test roots whose private keys don't exist, and they are removed afterwards. On a charger that holds only one root certificate, they may replace the real one.
- **File tests** need a server you run (FTP or HTTP), because this CSMS doesn't host files.
- **The Basic auth password** is kept in memory only, and masked in the results. The normal message log (`ocpp_messages.log`) isn't masked.
- **While a test runs** the CSMS answers that charger as the test needs, not as Settings say, and other commands to it are refused.

Settings are kept in `%APPDATA%\Rootline\config.json` and the results in `%APPDATA%\Rootline\OCPP\oca\`. The cases are in `csms/oca/cases.py`. They were written from *Test case document OCTT for OCPP 1.6* (2026-02) and *OCPP 1.6 Test Procedure & Test Plans* V2.4.1. `tests/csms/test_oca.py` runs all 100 against a simulated charger that follows the documents, and plants single faults that the tests must find.

**Settings** choose how the CSMS answers, so you can test the charger's reaction: the boot answer (Accepted, Pending or Rejected), heartbeat interval, the status of each tag and of unlisted tags, and the DataTransfer answer.

**What counts as a problem:** a message that breaks the schema or isn't valid OCPP-J, a binary frame, a message ID over 36 characters, a charger ID over 48 characters, an answer to nothing, a command with no answer in time, an answer that breaks the schema, and a stop or update for an unknown transaction. Connections it refuses, and why, are listed on **Connect a charger**. A `CALLERROR` the charger sends in answer to a command is shown, but isn't counted, because refusing can be correct behaviour. No flagged problems doesn't mean a charger conforms: only the checks above are made, and there's no check of message order, timing or firmware behaviour.

**Evidence:** every frame goes to `ocpp_messages.log` in the connection's session folder, in UTC. Clear screen doesn't touch it. Errors in the CSMS itself go to the CSMS log, `%LOCALAPPDATA%\Rootline\Logs\OCPP.log`.

### Where are my files?

In your Rootline data folder: `{dataRoot}\OCPP\<YYYY-MM>\<session>\`. Set or change it in the portal under Settings.

- **One session per charger connection.** It starts when the CSMS accepts the WebSocket and is named after the charge point ID and the start time, for example `OCPP_CP001_2026-12-14_09-30-05_UTC+0530`. It holds `session.json`, `ocpp_messages.log` (every frame) and `network.log` (connection events while it was open).
- **It ends when the connection closes:** `completed` for a normal close (code 1000), `failed` for any other close code, `aborted` when the CSMS is closed while the charger is connected. A new connection with the same ID ends the old session first.
- **No data folder set:** chargers are refused, with the reason under **Refused connections**, and the top of the screen has a **Choose data folder** button. Nothing is ever written in the program folder.
- **A write error** (disk full, drive gone) shows **LOGGING FAILED** at the top and marks the session `failed`.
- **Open session folder** (Messages tab) opens the selected charger's session; **Open data folder** (Network log) opens `{dataRoot}\OCPP`.
- **Older versions** kept `csms_data\` and `logs\` in the program folder. On the first start the settings and OCA results are moved to `%APPDATA%\Rootline` and the old files renamed `*.migrated`. The old `logs\` folder is left as it is: move it into your data folder if you need it.

**Limits:**

- **`ws://` only.** There's no TLS, so no `wss://` and no Security Profile 2 or 3.
- **Basic auth isn't checked.** Any password is accepted. The user name is shown, and the password is never stored.
- **No security for a shared network.** The screen answers only on this PC, but the charger port (9091) is open to your network and any device that reaches it can connect as a charger. Use a test network. With the public address on, the charger port is reachable from the internet too (see above).
- **Certificates:** `SignCertificate` is always rejected and the 15118 certificate requests fail, because there's no certificate authority behind it.
- **Firmware and diagnostics:** it sends `UpdateFirmware` and `GetDiagnostics` with the URL you give, but doesn't host the files.
- **Screen state isn't saved.** Connectors, transactions and messages are held in memory and start empty after a restart. Settings and the next transaction ID are kept in `config.json`, and the logs stay in the session folders.
- **Port:** change it in Settings and restart, or start with `--ws-port`.

**No charger to hand?** Run `.venv\Scripts\python.exe examples\simulated_charger.py --version 1.6` to try the screen. It only does enough to exercise the screen, so passing against it says nothing about a real charger.

## Try the library

Double-click `OCPP_Demo.bat`. The first run creates `.venv`, which needs Python 3.11+ and internet. It then runs a charge point against a central system on this PC and prints every frame.

## Use it

```python
from datetime import datetime, timezone

from ocpp.routing import after, on
from ocpp.v16 import ChargePoint, call, call_result
from ocpp.v16.enums import Action, RegistrationStatus


class MyCentralSystem(ChargePoint):
    @on(Action.boot_notification)
    def on_boot(self, charge_point_vendor, charge_point_model, **kwargs):
        return call_result.BootNotification(
            current_time=datetime.now(timezone.utc).isoformat(),
            interval=300,
            status=RegistrationStatus.accepted,
        )

    @after(Action.boot_notification)
    async def after_boot(self, **kwargs):
        await self.call(call.Reset(type="Soft"))
```

Any connection with async `send(str)` and `recv()` works. Run `await cp.start()` as a task, and pass fields by keyword.

**Don't `await self.call()` inside an `@on` handler.** Messages are handled one at a time, so the response could never be read and the call would time out. Use an async `@after` hook, as above.

## Examples

Install first with `.venv\Scripts\python.exe -m pip install -e .` (the demo's first run does this).

| Run | Role |
|---|---|
| `examples\v16\central_system.py` / `charge_point.py` | OCPP 1.6 |
| `examples\v201\central_system.py` / `charge_point.py` | OCPP 2.0.1 |
| `examples\v21\central_system.py` / `charge_point.py` | OCPP 2.1 |

Central systems listen on `127.0.0.1:9000` (this PC only) and charge points connect to `localhost:9000`. Set `CSMS_HOST` and `CSMS_PORT` to change either; a charger on the bench network needs `CSMS_HOST` set to this PC's bench adapter address.

## Test

```powershell
.venv\Scripts\python.exe -m pytest --cov=ocpp
.venv\Scripts\python.exe -m ruff check .   # rules in the repo's root ruff.toml
```

`tests/test_schema_coverage.py` checks every message, field, key name and enum value against the schema files.

## Security

The library has no authentication, rate limiting or TLS; those belong to the application. The example central systems accept any client and listen on all network interfaces, so use them on a test network only. On a real server:

- Set `max_size` on the WebSocket server. The examples use 1 MB.
- Limit connections per IP and messages per charge point.
- Check the charge point ID and credentials before starting a `ChargePoint`.

## Types are generated

`enums.py`, `call.py` and `call_result.py` for every version, and `datatypes.py` for 2.0.1 and 2.1, are generated from the schemas by `scripts/generate_types.py`. Don't edit them by hand. `ocpp/v16/datatypes.py` is hand-written because 1.6 schemas have no shared type definitions.

The JSON schema files come unchanged from the MIT-licensed `ocpp` 2.2.0rc1 package on PyPI (The Mobility House), as `md_files/11-rebuild-instructions.md` instructs, and its licence is in [LICENSE](LICENSE). The Python code was written from `md_files`.

## Differences from md_files

| Topic | md_files | This build | Why |
|---|---|---|---|
| Validation errors in 1.6 | The mapping table always says `FormatViolation` | 1.6 sends `FormationViolation` | `07-api.md` and the 1.6 spec use that spelling |
| Key names | `soc` → `SoC`, etc. | Whole-word rules, plus the 2.1 irregular names such as `limit_L2` and `taxRuleID` | The listed rules get 44 OCPP 2.1 names wrong |
| `targetSoC` in Python | Would be `target_so_c` | `target_soc` | Matches the documented `soc` |
| `priceScheduleID` (2.1) | Not covered | `price_schedule_i_d` | 2.1 also has `priceScheduleId`, so it needs its own name |
| Decimal validation | Payload parsed as `Decimal` | A checked copy is parsed; handlers still receive floats | Validation shouldn't change the data |
| `Firmware.signature` (1.6) | Listed as optional | The dataclass keeps it optional, but sending without it is refused | The schema requires it |
| `_is_optional_field` | `Optional[X]` | Also accepts `X \| None` | Same meaning |
| Failing after-hook | Not specified | Logged. The response has already gone out | A hook can't take a response back |
| Unexpected handler error | Not specified | Sent as `InternalError` with no details | Keeps paths and internals off the wire |
| Action name in a schema path | Not specified | Letters and digits only | Keeps wire data from choosing a file path |
| Version | README says 2.2.0rc1, rebuild steps say 1.0.0 | 1.0.0 | This is a rebuild, not that release |

`_raise_key_error` keeps its imports inside the function, unlike the rebuild note: the version packages import `charge_point`, so importing them at the top would be circular.

**Schemas:** `md_files` says all are Draft-4, but many files declare draft-06. They are validated with `Draft4Validator` as specified, and the tests load every schema and validate a sample message against it.

## Not included

- **OCPP 2.1 message types 5 and 6.** `md_files` only covers 2, 3 and 4. `NotifyPeriodicEventStream`, the one-way 2.1 message, has a dataclass but can't be sent with `call()`, and unknown message types are logged and dropped.
- **Vendor data is converted too.** Key conversion is recursive, as specified, so keys inside `custom_data` or an object in `DataTransfer.data` also change between camelCase and snake_case, and unusual vendor keys may not come back identical.
- **Project scaffolding from `md_files`:** `Makefile`, Sphinx docs, GitHub workflows, `poetry.lock` and the community files (contributing guide and so on).
