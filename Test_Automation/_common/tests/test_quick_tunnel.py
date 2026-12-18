"""rootline_common.quick_tunnel without cloudflared or the internet."""

import threading

from rootline_common import quick_tunnel
from rootline_common.quick_tunnel import QuickTunnel


def test_public_addresses_uses_the_first_resolver_that_answers(monkeypatch):
    answers = iter([None, ["104.16.0.1"]])
    monkeypatch.setattr(quick_tunnel, "_ask", lambda url, host, timeout_s: next(answers))
    assert quick_tunnel.public_addresses("a.trycloudflare.com") == ["104.16.0.1"]
    monkeypatch.setattr(quick_tunnel, "_ask", lambda url, host, timeout_s: None)
    assert quick_tunnel.public_addresses("a.trycloudflare.com") is None


def test_dns_ready_once_the_watcher_sees_the_host(monkeypatch):
    monkeypatch.setattr(quick_tunnel, "wait_until_resolvable", lambda host, **kw: 120.0)
    tunnel = QuickTunnel()
    tunnel.host = "a.trycloudflare.com"
    tunnel._watch_dns("a.trycloudflare.com", started=0.0)
    assert tunnel.dns_ready


def test_a_stopped_tunnel_never_becomes_ready(monkeypatch):
    monkeypatch.setattr(quick_tunnel, "wait_until_resolvable", lambda host, **kw: None)
    tunnel = QuickTunnel()
    tunnel.host = "a.trycloudflare.com"
    tunnel._stop = threading.Event()
    tunnel._stop.set()
    tunnel._watch_dns("a.trycloudflare.com", started=0.0)
    assert not tunnel.dns_ready


def test_still_unresolved_after_the_limit_is_handed_out_anyway(monkeypatch):
    monkeypatch.setattr(quick_tunnel, "wait_until_resolvable", lambda host, **kw: None)
    tunnel = QuickTunnel()
    tunnel.host = "a.trycloudflare.com"
    tunnel._watch_dns("a.trycloudflare.com", started=0.0)
    assert tunnel.dns_ready
