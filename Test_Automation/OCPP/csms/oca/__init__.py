"""OCPP 1.6 conformance pre-check for a charge point.

The test cases follow the Open Charge Alliance documents "Test case document OCTT for
OCPP 1.6" (2026-02) and "OCPP 1.6 Test Procedure & Test Plans" V2.4.1. This is not the
OCPP Compliance Testing Tool (OCTT), and a pass here is not a certification result: it
finds problems before the charger goes to a test laboratory.

- engine.py    runs a case: sends commands, waits for messages, asks the tester, judges
- cases.py     the test cases themselves
- settings.py  the test values, and what the charger under test supports (its PICS)
- report.py    the report as one HTML page
"""
