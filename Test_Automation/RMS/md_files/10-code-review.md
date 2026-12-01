# Code Review

## Summary

The codebase is clean and well-structured for a desktop engineering tool. The decoder package is especially well-organized. The main risks are around the monolithic `dashboard.html` (nearly 4000 lines), the absence of input sanitization for subprocess arguments, and the dual `cfg.conf` key in `MESSAGE_TYPES`.

---

## Findings

### HIGH Severity

---

#### CR-01: Shell Injection Risk in MQTT Publish (Windows Path)

**File:** `app.py:580-588`  
**Severity:** HIGH  
**Type:** Security

**Issue:**
```python
payload_esc = payload.replace('\\', '\\\\').replace('"', '\\"')
cmd_str = (f'{_q(exe)} pub -l mqtts'
           f' -h {_q(sc["rms_url"])} -p {sc["rms_port"]}'
           f' -t "{topic}" -m "{payload_esc}"'
           ...)
proc = subprocess.run(cmd_str, ..., shell=True, ...)
```

The `topic` value is not sanitized before insertion into the shell command string. A topic containing shell metacharacters (e.g. `"; del C:\\ &`) could execute arbitrary commands. `rms_url` and path values from `_session_config` are also interpolated.

**Fix during rebuild:** Use `subprocess.run(list_form, shell=False)` on all platforms. Build the argument list directly rather than a command string, or rigorously validate/escape all values before shell interpolation.

---

#### CR-02: Dual Key in MESSAGE_TYPES (`cfg.conf` appears twice)

**File:** `decoder/protocol.py:35,51`  
**Severity:** HIGH  
**Type:** Bug — silent data loss

**Issue:**
```python
MESSAGE_TYPES = {
    ...
    "cfg.conf": {"label": "Configuration Report", "category": "settings", ...},   # line 35
    ...
    "cfg.conf": {"label": "Configuration Report", "category": "settings", ...},   # line 51
}
```

`cfg.conf` is defined twice in the same dict literal. Python silently uses the second definition. The two definitions happen to have the same content, so there is no current behavioral difference — but this is a maintenance hazard and will break if either entry is updated.

**Fix:** Remove the duplicate entry (line 35 or 51).

---

### MEDIUM Severity

---

#### CR-03: Profiles Contain Real Credentials (Sensitive Data in JSON)

**File:** `profiles.json`  
**Severity:** MEDIUM  
**Type:** Security

**Issue:** Saved profiles include full filesystem paths to client certificates and private keys. While they do not contain the key material itself, they reveal infrastructure paths and make it easy to accidentally commit credentials to source control.

**Fix:** The profiles file should be added to `.gitignore`. The rebuild should add a `.gitignore` entry for `profiles.json`.

---

#### CR-04: Bare `except` Clauses Swallow All Errors

**File:** `app.py:293`, `app.py:349-351`, `app.py:516-517`, and others  
**Severity:** MEDIUM  
**Type:** Error handling

**Issue:**
```python
except: pass
except: data = {}
```

Bare `except` clauses catch `SystemExit`, `KeyboardInterrupt`, and `GeneratorExit` in addition to application errors. This can mask fatal errors and make debugging impossible.

**Fix:** Replace with `except Exception:` everywhere. Add logging to at least capture what was swallowed.

---

#### CR-05: tkinter File Dialogs Are Windows-Only and Hang Without Timeout Feedback

**File:** `app.py:466-479`, `app.py:482-497`  
**Severity:** MEDIUM  
**Type:** Platform limitation / UX

**Issue:** The 120-second timeout is silently applied. If the user forgets to interact with the dialog, the API call hangs for 2 minutes with no feedback to the frontend. On non-Windows platforms, tkinter may not have a graphical backend, causing a crash.

**Fix during rebuild:** Provide a platform-appropriate file-picker. On a web rebuild, use `<input type="file">` elements and upload the cert data, or use the File System Access API.

---

#### CR-06: No Request Body Validation in `/api/start`

**File:** `app.py:400-405`  
**Severity:** MEDIUM  
**Type:** Validation

**Issue:**
```python
missing = [k for k in required if not str(body.get(k,'')).strip()]
```

The validation only checks that fields are non-empty strings. It does not validate:
- `rms_port` is a valid port number (1–65535)
- `mac_address` is a valid 12-char hex string
- File paths exist on disk before attempting to use them as cert arguments

A malformed port causes a `ValueError` uncaught at `int(body['rms_port'])` inside `_session_config.update()`.

**Fix:** Add type and format validation for all fields before subprocess spawn.

---

#### CR-07: `_field_map` Is Assigned Twice

**File:** `app.py:65`, `app.py:167`  
**Severity:** MEDIUM  
**Type:** Dead code / Confusion

**Issue:**
```python
_field_map: dict = {}   # line 65

# ... later ...

_field_map: dict = {}   # line 167 (re-assigned before use)
for _excel in [...]:
    if _excel.exists():
        _field_map = _build_merged_field_map(...)
        break
```

The variable is declared and immediately re-declared at line 167, making the line 65 declaration dead code. It also causes the type annotation to appear twice.

**Fix:** Remove the line 65 declaration.

---

#### CR-08: No Rate Limiting on Publish API

**File:** `app.py:563-605`  
**Severity:** MEDIUM  
**Type:** Abuse prevention

**Issue:** The `/api/mqtt/publish` endpoint spawns a new `mqttx pub` subprocess on every call with no rate limiting. A rapid sequence of publish requests would spawn many processes simultaneously.

**Fix:** Add a simple debounce/lock (e.g. reject if a publish is already in-flight).

---

### LOW Severity

---

#### CR-09: RECONNECT_DELAY Is a Module-Level Magic Number

**File:** `app.py:328`  
**Severity:** LOW  
**Type:** Maintainability

**Issue:** `_RECONNECT_DELAY = 8` is unexplained and not configurable.

**Fix:** Move to `_DEFAULT_AUTO_CONFIG` or add a comment explaining the value.

---

#### CR-10: `_DURATION_KEYS` Frozenset Hard-Codes Specific Parameter Keys

**File:** `decoder/value_formatter.py:66-69`  
**Severity:** LOW  
**Type:** Maintainability

**Issue:** Duration formatting is keyed to `51.4.2.7.6` and `51.4.3.7.6`. Adding connector 3 or changing the protocol numbering requires updating this set manually.

**Fix:** Add a `"duration": True` flag to field definitions in `field_map.py` and check that flag in `format_value()` instead.

---

#### CR-11: `generate_test_sheet.py` Is Unused/Orphaned

**File:** `generate_test_sheet.py`  
**Severity:** LOW  
**Type:** Dead code

**Issue:** This script exists at the project root but is not imported or called by `app.py`. Its purpose is unclear.

**Fix during rebuild:** Either integrate into the app or remove from the project.

---

#### CR-12: `s.txt`, `se.txt`, `srv.txt`, `srv_e.txt` Are Unclear Temporary Files

**Files:** `s.txt`, `se.txt`, `srv.txt`, `srv_e.txt`  
**Severity:** LOW  
**Type:** Repository hygiene

**Issue:** These small text files in the root are not referenced by code and appear to be captured output from earlier test runs. Their purpose is undocumented.

**Fix:** Delete and add to `.gitignore` if they are transient outputs.

---

## Issues to Fix During Rebuild

Priority order for the rebuild:

1. **CR-01** (HIGH) — Replace shell=True subprocess with list-form to eliminate injection risk
2. **CR-02** (HIGH) — Remove duplicate `cfg.conf` key in MESSAGE_TYPES
3. **CR-06** (MEDIUM) — Add port number and MAC format validation in `/api/start`
4. **CR-04** (MEDIUM) — Replace bare `except` with `except Exception:`
5. **CR-07** (MEDIUM) — Remove duplicate `_field_map = {}` declaration at line 65
6. **CR-03** (MEDIUM) — Add `profiles.json` to `.gitignore`
7. **CR-08** (MEDIUM) — Add per-publish in-flight lock
