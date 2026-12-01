from ocpp.routing import after, create_route_map, on
from ocpp.v16.enums import Action


class Base:
    @on(Action.heartbeat)
    def heartbeat(self):
        return "base"

    @after(Action.heartbeat, inject_response=True)
    def heartbeat_done(self):
        pass

    @on("Authorize", skip_schema_validation=True)
    def authorize(self):
        pass

    def plain(self):
        pass


def test_route_map_structure():
    routes = create_route_map(Base())
    assert set(routes) == {"Heartbeat", "Authorize"}
    assert routes["Heartbeat"]["_on_action"]() == "base"
    assert routes["Heartbeat"]["_skip_schema_validation"] is False
    assert routes["Heartbeat"]["_inject_response"] is True
    assert "_after_action" in routes["Heartbeat"]
    assert routes["Authorize"]["_skip_schema_validation"] is True
    assert "_after_action" not in routes["Authorize"]


def test_enum_and_string_actions_are_the_same_key():
    assert isinstance(next(iter(create_route_map(Base()))), str)


def test_handlers_are_bound_to_the_instance():
    a, b = Base(), Base()
    assert create_route_map(a)["Heartbeat"]["_on_action"].__self__ is a
    assert create_route_map(b)["Heartbeat"]["_on_action"].__self__ is b


def test_inherited_and_overridden_handlers():
    class Child(Base):
        @on(Action.heartbeat)
        def heartbeat(self):
            return "child"

    assert create_route_map(Child())["Heartbeat"]["_on_action"]() == "child"


def test_same_method_name_in_unrelated_classes_does_not_leak():
    class First:
        @on(Action.authorize)
        def handler(self):
            pass

    class Second:
        @on(Action.heartbeat)
        def handler(self):
            pass

    class Third:
        def handler(self):
            pass

    assert set(create_route_map(First())) == {"Authorize"}
    assert set(create_route_map(Second())) == {"Heartbeat"}
    assert create_route_map(Third()) == {}


def test_building_the_map_does_not_run_properties():
    calls = []

    class WithProperty:
        @property
        def touched(self):
            calls.append(1)
            return 1

    create_route_map(WithProperty())
    assert calls == []
