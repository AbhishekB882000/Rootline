# DLB Packet Protocol

## Frame Format

Every DLB status packet is exactly **25 bytes** with a fixed 3-byte header.

```
Byte  Field                    Type     Scale   Unit    Description
────  ─────────────────────── ──────   ──────  ─────   ───────────────────────────────────
0     Header[0]                const    —       —       0xAA (fixed)
1     Header[1]                const    —       —       0xBB (fixed)
2     Header[2]                const    —       —       0xCC (fixed)
3     Charger Address          uint8    ×1      —       Network address of the charger (0–255)
4     Charging Power           uint8    ×1      kW      Allocated charging power
5     Active Charger Count     uint8    ×1      —       Number of active chargers in the network
6-7   Max Grid Power           uint16   ×1      kW      Maximum available grid power (big-endian)
8     Config Changed           bool     —       —       1 = configuration changed flag
9     Charging Status          enum     —       —       Gun state enum (see GUN_STATE)
10-11 Actual Charging Power    uint16   ×0.1    kW      Measured power (raw ÷ 10)
12    Power Change Offset      uint8    ×1      kW      Power hysteresis offset
13    Safe Power Offset        uint8    ×1      kW      Safety headroom
14    WLC Priority             enum     —       —       Load balancing mode (see WLC_MODE)
15    WLC Priority Mode Changed bool    —       —       1 = priority mode changed flag
16    Comm Charger Count       uint8    ×1      —       Chargers in communication
17    Final Previous Current   uint8    ×1      A       Last applied current
18    Network ID               uint8    ×1      —       Network group identifier
19    Active Priority Count    uint8    ×1      —       Chargers with active priority
20-21 Dynamic Grid Current     uint16   ×1      raw     Master only: raw CT/EM current
22    Solar Flag               uint8    ×1      —       Master only: solar direction
23-24 Checksum                 uint16   —       —       sum(bytes 0..22) & 0xFFFF, big-endian
```

---

## Checksum

```python
cs_calc = sum(raw[:23]) & 0xFFFF          # sum bytes 0–22, keep lower 16 bits
cs_pkt  = (raw[23] << 8) | raw[24]        # big-endian uint16 from bytes 23–24
cs_ok   = (cs_calc == cs_pkt)
```

---

## Enumerations

### GUN_STATE (byte 9)

| Value | Name | Description |
|---|---|---|
| 0 | `IDLE` | No vehicle connected |
| 1 | `CONNECTED` | Vehicle connected, not charging |
| 2 | `WAIT_START` | Waiting for authorization |
| 3 | `STARTING` | Charging session initializing |
| 4 | `CHARGING` | Active charging session |
| 5 | `FINISHING` | Charging session ending |
| 6 | `ERROR` | Fault condition |

### WLC_MODE (byte 14)

| Value | Name | Description |
|---|---|---|
| 0 | `PARALLEL` | All chargers share power equally |
| 1 | `PRIORITY` | One charger gets priority allocation |
| 2 | `SEQUENTIAL` | Chargers served one at a time |

---

## Packet Detection

The decoder scans a rolling byte buffer for the `AA BB CC` header pattern:

```python
def extract_from_buffer(buf: list):
    packets, i = [], 0
    while i <= len(buf) - PKT_LEN:          # PKT_LEN = 25
        if buf[i] == 0xAA and buf[i+1] == 0xBB and buf[i+2] == 0xCC:
            pkt = decode_packet(buf[i:i + PKT_LEN])
            if pkt:
                packets.append(pkt)
            i += PKT_LEN
        else:
            i += 1                          # skip one byte and retry
    return packets, buf[i:]                 # leftover bytes carried forward
```

Partial packets at the buffer tail are carried to the next `feed()` call, so the decoder is safe across chunk boundaries.

---

## Docklight Log Line Format

When sourcing from a Docklight `.txt` log file, each RX line matches:

```
DD-MM-YYYY HH:MM:SS.mmm [RX] - AA BB CC XX XX ...
```

Example:

```
26-08-2026 12:43:26.123 [RX] - AA BB CC 01 1E 03 00 64 00 04 00 FA 0A 05 00 00 03 00 12 00 00 64 00 00 0A 3C
```

Only `[RX]` lines are decoded. `[TX]` lines are ignored by the file reader.

---

## Decoded Dict Keys

After `decode_packet()` the returned dict contains:

```python
{
    "addr":           int,    # charger address
    "chg_pwr":        int,    # kW allocated
    "active_cnt":     int,    # active chargers
    "grid_max":       int,    # kW max grid
    "cfg_chg":        int,    # config changed flag
    "gun":            int,    # GUN_STATE value
    "actual_pwr":     float,  # kW measured (÷10)
    "pwr_off":        int,    # kW hysteresis
    "safe_off":       int,    # kW safety headroom
    "wlc_prio":       int,    # WLC_MODE value
    "prio_chg":       int,    # priority changed flag
    "comm_cnt":       int,    # communicating chargers
    "prev_curr":      int,    # A last current
    "net_id":         int,    # network ID
    "prio_active":    int,    # active priority count
    "grid_current":   int,    # raw CT/EM current, master only
    "solar":          int,    # solar flag
    "cs_ok":          bool,   # checksum passed
}
```
