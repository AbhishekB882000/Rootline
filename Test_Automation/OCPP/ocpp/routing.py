"""@on / @after handler registration.

Handlers are found on each object's own class when it is created, so there is no
process-wide list and two unrelated classes can't affect each other.
"""

from __future__ import annotations


def _action_name(action) -> str:
    return getattr(action, "value", action)


def on(action, *, skip_schema_validation=False):
    """Register a method as the handler of an action. It returns the response dataclass.

    skip_schema_validation=True skips validating both the request and the response.
    """

    def decorator(func):
        func._on_action = _action_name(action)
        func._skip_schema_validation = skip_schema_validation
        return func

    return decorator


def after(action, inject_response=False):
    """Register a hook that runs after the response was sent.

    inject_response=True passes the response payload (snake_case) as `call_response`.
    """

    def decorator(func):
        func._after_action = _action_name(action)
        func._inject_response = inject_response
        return func

    return decorator


def create_route_map(obj) -> dict:
    routes: dict = {}
    for name in dir(type(obj)):
        # Checked on the class first, so reading the object can't trigger a property.
        declared = getattr(type(obj), name, None)
        if hasattr(declared, "_on_action"):
            route = routes.setdefault(declared._on_action, {})
            route["_on_action"] = getattr(obj, name)
            route["_skip_schema_validation"] = declared._skip_schema_validation
        if hasattr(declared, "_after_action"):
            route = routes.setdefault(declared._after_action, {})
            route["_after_action"] = getattr(obj, name)
            route["_inject_response"] = declared._inject_response
    return routes
