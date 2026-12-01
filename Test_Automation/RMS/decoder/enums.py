"""Integer -> label tables for parameter values.

Taken from the original RMS tool and Exicom_AC_Charger_MQTT_Parameter_Master.xlsx. Where
the two disagreed, the workbook's description of the value was used.
"""

ENABLED = {0: "Disabled", 1: "Enabled"}
DETECTED = {0: "Not Detected", 1: "Detected"}
CONNECTED = {0: "Disconnected", 1: "Connected"}
AVAILABLE = {0: "Unavailable", 1: "Available"}
LATCH = {0: "Latched", 1: "Unlatched"}

PHASE_TYPE = {0: "Single Phase", 1: "Three Phase"}
SESSION_TYPE = {0: "Completed", 1: "Ongoing"}
START_MODE = {0: "Plug and Play", 1: "Start Stop"}
IP_MODE = {0: "Static IP", 1: "DHCP"}
LOAD_SHARING = {0: "Parallel Distribution", 1: "Sequential"}
ACCESS_TYPE = {1: "Private", 2: "Public"}
AUTH_MODE = {0: "Plug and Charge", 1: "Authentication", 2: "Stop with Plug and Charge"}
FACTORY_RESET = {
    0: "Threshold Reset",
    1: "Hardware Config Reset",
    2: "Factory Config Restore",
}

CONNECTOR_TYPE = {
    0: "AC Type 2 (IEC 62196-2)",
    1: "AC Type 1 (SAE J1772)",
    2: "CCS Combo 2",
    3: "CHAdeMO",
    4: "GB/T AC",
}

CONNECTOR_FAULT_CODE = 4
CONNECTOR_STATUS = {
    0: "Available",
    1: "Gun Connected",
    2: "Preparing",
    3: "Charging",
    CONNECTOR_FAULT_CODE: "Fault",
    5: "Finishing",
    6: "EVSE Suspended",
    7: "EV Suspended",
    8: "Booting",
    9: "Charger Unavailable",
    10: "Reserved",
}

CP_STATE = {
    0: "State A — No EV Connected",
    1: "State B — EV Connected",
    2: "State C — Charging",
    3: "State D — Charging + Ventilation",
    4: "State E — No Power",
    5: "State F — Error",
}

# The result in ctrl.conf and set.conf.
CTRL_RESULT = {0: "Successful", 3: "Failed", 4: "Unsupported", 7: "Reboot Required"}
