"""OCPP errors. `code` is the errorCode string used on the wire.

See md_files/03-design-system.md.
"""


class OCPPError(Exception):
    """Base of the errors that can travel in a CALLERROR."""

    code = ""
    default_description = "Error"

    def __init__(self, description=None, details=None):
        super().__init__(description or self.default_description)
        self.description = description or self.default_description
        self.details = details if details is not None else {}

    def __eq__(self, other):
        return (
            type(self) is type(other)
            and self.description == other.description
            and self.details == other.details
        )

    __hash__ = Exception.__hash__

    def __str__(self):
        return (
            f"<{type(self).__name__} - description={self.description}, "
            f"details={self.details}>"
        )


class NotImplementedError(OCPPError):  # noqa: A001 - the name the OCPP API documents
    code = "NotImplemented"
    default_description = (
        "Request Action is recognized but not supported by the receiver"
    )


class NotSupportedError(OCPPError):
    code = "NotSupported"
    default_description = "Requested Action is not known by receiver"


class InternalError(OCPPError):
    code = "InternalError"
    default_description = (
        "An internal error occurred and the receiver was not able to process "
        "the requested Action successfully"
    )


class ProtocolError(OCPPError):
    code = "ProtocolError"
    default_description = "Payload for Action is incomplete"


class SecurityError(OCPPError):
    code = "SecurityError"
    default_description = (
        "During the processing of Action a security issue occurred preventing "
        "receiver from completing the Action successfully"
    )


class FormatViolationError(OCPPError):
    code = "FormatViolation"
    default_description = (
        "Payload for Action is syntactically incorrect or structure for Action"
    )


class FormationViolationError(OCPPError):
    """The OCPP 1.6 spelling of FormatViolation."""

    code = "FormationViolation"
    default_description = FormatViolationError.default_description


class PropertyConstraintViolationError(OCPPError):
    code = "PropertyConstraintViolation"
    default_description = (
        "Payload is syntactically correct but at least one field contains an "
        "invalid value"
    )


class OccurenceConstraintViolationError(OCPPError):
    """The OCPP 1.6 / 2.0.1 spelling."""

    code = "OccurenceConstraintViolation"
    default_description = (
        "Payload for Action is syntactically correct but at least one of the "
        "fields violates occurence constraints"
    )


class OccurrenceConstraintViolationError(OCPPError):
    """The OCPP 2.1 spelling."""

    code = "OccurrenceConstraintViolation"
    default_description = OccurenceConstraintViolationError.default_description


class TypeConstraintViolationError(OCPPError):
    code = "TypeConstraintViolation"
    default_description = (
        "Payload for Action is syntactically correct but at least one of the "
        "fields violates data type constraints"
    )


class GenericError(OCPPError):
    code = "GenericError"
    default_description = "Any other error not all other OCPP defined errors"


class ValidationError(Exception):
    """Internal validation failure. Never sent on the wire."""


class UnknownCallErrorCodeError(Exception):
    """A CALLERROR arrived with an errorCode that OCPP doesn't define."""
