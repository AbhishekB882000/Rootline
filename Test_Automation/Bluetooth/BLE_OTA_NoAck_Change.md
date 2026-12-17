# BLE firmware update: data packets are no longer acknowledged

> **Superseded (2026-12-17).** Software No Ack and Brownout No Ack now use BLE OTA mode 0 (packet number, CRC-16, NACK): see `New_No_Ack/`. Software Update and Firmware Brownout select mode 1 (acked) and no longer fall back to this behaviour: in mode 1 a missing data ACK restarts the update from `03 20 20`. This note is kept for history only.

**Applies to:** LightSPinAir LC firmware, SD-card build (`SpinAIrLC_RMS_Wifi` project), from the build dated 2026-11-05.
**Affects:** the mobile app and any test script that performs the BLE firmware update.

## Summary

The charger **no longer sends `00 CC` after each data packet**. The app must send data packets without waiting for an
acknowledgement. **Everything else in the update sequence is unchanged.**

## What changed

| Packet from the app | Old charger reply | New charger reply |
|---|---|---|
| Data packet, full block `FB <chk> 24 <248 bytes>` | `00 CC` | **none** |
| Data packet, 4-byte tail `07 <chk> 24 <4 bytes>` | `00 CC` | **none** |

## What did NOT change

| Packet from the app | Charger reply (same as before) |
|---|---|
| `10 AC 41 01 xx xx xx xx` (arm firmware update) | echo `10 AC 41 01 xx xx xx xx` |
| `03 20 20` (init) | `00 CC` |
| `0B <chk> 21 ...` (file info: size + CRC) | `00 CC` |
| `03 23 23` (sync) | `00 CC 03 40 40` |
| `CC 00 00 00 00 00 00 00` (start / continue) | `00 00 00 00 00` |
| `03 25 25` (verify + reboot) | CRC OK: no reply, the charger reboots and BLE disconnects. CRC failed: `EE EE` |

Packet formats, chunk sizes (248-byte blocks, then 4-byte tail pieces), the file-info layout and the CRC
(CRC-32, as before) are all unchanged.

## Sequence for the app

```
1. 10 AC 41 01 00 00 00 00      -> wait for echo
2. 03 20 20                      -> wait for 00 CC
3. 0B .. 21 .. (size, CRC)       -> wait for 00 CC
4. 03 23 23                      -> wait for 00 CC 03 40 40
5. CC 00 00 00 00 00 00 00       -> wait for 00 00 00 00 00
6. all data packets              -> DO NOT wait; send with a fixed gap (see below)
7. 03 23 23                      -> wait for 00 CC 03 40 40
8. CC 00 00 00 00 00 00 00       -> wait for 00 00 00 00 00
9. 03 25 25                      -> success = BLE disconnect within a few seconds
                                    failure = EE EE
```

## Required: pace the data packets

Without the acknowledgement the charger can no longer slow the app down. If packets arrive faster than the charger
stores them to the SD card, **packets are dropped silently** (no error is sent back). The update then ends with
`EE EE` at step 9.

* Keep a **fixed gap between data packets**. Start with **50 ms**. With acknowledgements the app was sending
  about one packet every 60 to 100 ms, so 50 ms is close to the proven pace.
* Only after several fully successful updates, try lowering it (for example 40 ms, then 30 ms).
  If `EE EE` appears, go back to the last value that always worked.
* Send **one packet per BLE write**. Do not combine several packets in one write.
* **Do not resend data packets.** The charger has no sequence number, so a resent packet is stored twice and
  corrupts the image (the update ends with `EE EE`).
* Expected duration at 50 ms per packet for a ~720 KB image (about 2,950 packets): roughly 2.5 minutes.

## Timeouts (unchanged)

* If the charger receives no update packet for **60 seconds**, it aborts the update and deletes the partial file.
  The gap between data packets must therefore stay well below that.
* After an abort or an `EE EE`, restart the whole sequence from step 1.

## How to report a failure

Please send: the phone model and OS version, the gap value used, the step where it failed, and whether `EE EE`
was received or the connection dropped. The firmware team will match it with the charger's debug log.
