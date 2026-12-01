# Code Review

This document records bugs, security issues, code-quality findings,
and patterns that should be fixed during a rebuild.

---

## Severity Key

| Level | Meaning |
|-------|---------|
| **HIGH** | Security vulnerability or data-loss bug |
| **MEDIUM** | Incorrect behaviour, significant reliability risk |
| **LOW** | Code quality, maintainability, or minor logic issue |

---

## Findings

### 1. Module-level `routables` list causes cross-instance route contamination

**File:** `ocpp/routing.py:3`
**Severity:** MEDIUM
**Lines:**
```python
routables = []
```
**Problem:** The `routables` list is global at the module level. Every time a
handler is decorated with `@on` or `@after`, its function name is appended to
this list. If two different classes define a method with the same name (e.g.
`heartbeat`), both will accumulate in the list. `create_route_map` handles this
correctly by looking up the attribute on the actual instance, but the ever-growing
list is never cleared — it accumulates across the entire Python process lifetime.
In test environments that create many `ChargePoint` subclasses, or production
servers that hot-reload modules, this can grow unboundedly and cause subtle
issues if function names collide across unrelated classes.

**Recommended fix:** Use a per-class registry (class-level dict) instead of a
module-level list, or use `inspect.getmembers` to discover decorated handlers
directly on the object rather than relying on the global list.

---

### 2. `snake_to_camel_case` applies substitutions repeatedly and in a fragile order

**File:** `ocpp/charge_point.py:93-118`
**Severity:** MEDIUM
**Problem:** The function applies string substitutions in sequence using
`key.replace()` calls, which can interact unexpectedly. For example,
`soc` → `SoC` is applied before `SoCket` → `Socket`, meaning a field
named `socket` would first become `SoCket` (if it contained `soc`) and
then be corrected. Any field name containing `soc`, `csms`, or `url` as
a substring (not just as a standalone word) will be incorrectly mangled.
Test `test_snake_to_camel_case` partially covers this but does not test
all combinations.

**Recommended fix:** Use word-boundary-aware regex replacements instead of
plain string `replace()`, or apply substitutions to the whole key only when
the substring is a complete component (split by `_` first).

---

### 3. `_raise_key_error` imports inside a function and uses wrong v201 Action enum for v2.1

**File:** `ocpp/charge_point.py:208-239`
**Severity:** LOW
**Lines:**
```python
from ocpp.v16.enums import Action as v16_Action
from ocpp.v201.enums import Action as v201_Action
...
elif version in ["2.0", "2.0.1", "2.1"]:
    try:
        v201_Action(action)
```
**Problem 1:** Imports inside a function are re-executed on every call.
Although Python caches imported modules, this is non-idiomatic and slightly
slower than top-level imports.

**Problem 2:** OCPP 2.1 uses the v201 `Action` enum for action validation.
If OCPP 2.1 introduces new actions not in v201's enum, they will be
incorrectly reported as `NotSupportedError` instead of `NotImplementedError`.

**Recommended fix:** Move imports to the top of `charge_point.py`. Import
the v21 `Action` enum separately and use it when version is `"2.1"`.

---

### 4. `_get_specific_response` is recursive and can overflow the stack

**File:** `ocpp/charge_point.py:498-518`
**Severity:** LOW
**Lines:**
```python
async def _get_specific_response(self, unique_id, timeout):
    ...
    return await self._get_specific_response(unique_id, timeout_left)
```
**Problem:** If many CallResult/CallError messages arrive with non-matching
unique IDs, the function recurses once per message. In a high-traffic
environment this could hit Python's recursion limit (default 1000).

**Recommended fix:** Convert to an iterative loop:
```python
async def _get_specific_response(self, unique_id, timeout):
    wait_until = time.time() + timeout
    while True:
        timeout_left = wait_until - time.time()
        if timeout_left <= 0:
            raise asyncio.TimeoutError
        response = await asyncio.wait_for(self._response_queue.get(), timeout_left)
        if response.unique_id == unique_id:
            return response
        self.logger.error("Ignoring response with unknown unique id: %s", response)
```

---

### 5. `SecurityEventNotification.tech_info` incorrectly typed as non-optional

**File:** `ocpp/v16/call.py:236`
**Severity:** LOW
**Lines:**
```python
@dataclass
class SecurityEventNotification:
    type: str
    timestamp: str
    tech_info: Optional[str]   # missing = None default
```
**Problem:** `tech_info` is typed as `Optional[str]` but has no default
value (`= None`). This means it is effectively a required positional argument,
but callers would expect it to be optional. Attempting to omit it raises
`TypeError: __init__() missing 1 required positional argument: 'tech_info'`.

**Recommended fix:** Change to `tech_info: Optional[str] = None`.

---

### 6. `remove_nones` removes `None` items from lists, which may be incorrect

**File:** `ocpp/charge_point.py:198-205`
**Severity:** LOW
**Lines:**
```python
elif isinstance(data, list):
    return [remove_nones(v) for v in data if v is not None]
```
**Problem:** Filtering `None` from lists removes items, which changes the
length and semantics of list-type fields. If an OCPP payload legitimately
contains `None` in a list position (unlikely but possible with `custom_data`),
it will be silently dropped.

**Recommended fix (for rebuild):** Be aware this is intentional — it keeps
optional list items from being transmitted. Verify against the OCPP schema
that no list field should ever contain `None` items.

---

### 7. No rate limiting or message-size limiting

**File:** `ocpp/charge_point.py:291-296`
**Severity:** HIGH (for production deployments)
**Problem:** The `start()` loop calls `recv()` and processes messages without
any rate limiting, maximum message size enforcement, or DoS protection. A
malicious charge point could flood the server with large or many messages.

**Recommended fix:** This is a library, so rate limiting belongs in the
application layer. Document clearly in the rebuild that:
- The WebSocket library's `max_size` parameter should be set (e.g. 1 MB).
- The server should enforce connection limits per IP.
- The CSMS should implement per-charge-point message rate limiting.

---

### 8. `charge_point.py` has a comment referencing internal company context

**File:** `ocpp/charge_point.py:269`
**Severity:** LOW
**Lines:**
```python
# A connection to the client. Currently this is an instance of gh
```
**Problem:** The comment is truncated/unclear ("instance of gh" — likely
meant "GitHub" or a library name). This is dead/misleading documentation.

**Recommended fix:** Remove or rewrite the comment.

---

### 9. `_DecimalEncoder` falls back silently on non-serialisable objects

**File:** `ocpp/messages.py:63-66`
**Severity:** LOW
**Lines:**
```python
try:
    return obj.to_json()
except AttributeError:
    raise e
```
**Problem:** The encoder tries `obj.to_json()` as a fallback for any
non-serialisable type. If an object happens to have a `to_json()` method
that returns something inappropriate, the resulting JSON may be malformed
without a clear error.

**Recommended fix (for rebuild):** Remove the fallback and let the original
`TypeError` propagate cleanly, or document the expected use of `to_json()`.

---

### 10. Examples hardcode "The Mobility House" as vendor name

**File:** `examples/v16/charge_point.py:26`
**Severity:** LOW
**Lines:**
```python
charge_point_vendor="The Mobility House"
```
**Problem:** This is an identity artifact from the original company that
developed the library. Should be replaced with a generic placeholder for
a neutral rebuild.

**Recommended fix:** Replace with `"VendorX"` or a configurable variable.

---

## Issues to Fix During Rebuild

The following issues from above **should be fixed** in the rebuilt version:

| # | Issue | Fix |
|---|-------|-----|
| 1 | Global `routables` list | Per-class handler registry |
| 4 | Recursive `_get_specific_response` | Iterative while loop |
| 5 | `tech_info` missing default `= None` | Add `= None` default |
| 7 | No message-size limiting | Document + add max_size to WebSocket server |
| 10 | Hardcoded vendor name in examples | Use generic placeholder |

Issues 2, 3, 6, 8, and 9 are low-risk quality improvements recommended
but not blocking for a functional rebuild.

---

## What Was NOT Found

- No exposed API keys or secrets in the codebase.
- No SQL injection risks (no database layer).
- No XSS risks (no UI layer).
- No insecure deserialization beyond the standard `json.loads`.
- No hardcoded credentials.
- No use of `eval()` or `exec()`.
- Schema validation comprehensively covers all OCPP message types.
