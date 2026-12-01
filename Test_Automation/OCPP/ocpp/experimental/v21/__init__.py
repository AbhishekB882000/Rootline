"""OCPP 2.1, experimental: the API may change."""

from ocpp.charge_point import ChargePoint as cp
from ocpp.experimental.v21 import call, call_result


class ChargePoint(cp):
    _call = call
    _call_result = call_result
    _ocpp_version = "2.1"
