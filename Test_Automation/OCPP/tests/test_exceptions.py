import pytest

from ocpp import exceptions as ex

CODES = {
    ex.NotImplementedError: "NotImplemented",
    ex.NotSupportedError: "NotSupported",
    ex.InternalError: "InternalError",
    ex.ProtocolError: "ProtocolError",
    ex.SecurityError: "SecurityError",
    ex.FormatViolationError: "FormatViolation",
    ex.FormationViolationError: "FormationViolation",
    ex.PropertyConstraintViolationError: "PropertyConstraintViolation",
    ex.OccurenceConstraintViolationError: "OccurenceConstraintViolation",
    ex.OccurrenceConstraintViolationError: "OccurrenceConstraintViolation",
    ex.TypeConstraintViolationError: "TypeConstraintViolation",
    ex.GenericError: "GenericError",
}


@pytest.mark.parametrize("error,code", CODES.items())
def test_codes_and_defaults(error, code):
    assert issubclass(error, ex.OCPPError)
    assert error.code == code
    instance = error()
    assert instance.description == error.default_description
    assert instance.details == {}


def test_custom_description_and_details():
    error = ex.ProtocolError("Nope", {"cause": "x"})
    assert (error.description, error.details) == ("Nope", {"cause": "x"})
    assert "Nope" in str(error) and "ProtocolError" in str(error)


def test_equality_compares_type_and_content():
    assert ex.ProtocolError("a") == ex.ProtocolError("a")
    assert ex.ProtocolError("a") != ex.ProtocolError("b")
    assert ex.ProtocolError("a") != ex.GenericError("a")


def test_internal_exceptions_are_not_wire_errors():
    assert not issubclass(ex.ValidationError, ex.OCPPError)
    assert not issubclass(ex.UnknownCallErrorCodeError, ex.OCPPError)
