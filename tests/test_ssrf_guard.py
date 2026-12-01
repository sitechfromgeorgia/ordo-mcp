"""Offline tests for the SSRF guard's connect-time check (DNS rebinding)."""

import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import court_api  # noqa: E402


def _fake_getaddrinfo(answers):
    """getaddrinfo that returns a different answer on each call (rebinding)."""
    calls = iter(answers)

    def fake(host, port, *a, **kw):
        ip = next(calls)
        fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(fam, socket.SOCK_STREAM, 6, "", (ip, port or 80))]
    return fake


def test_connect_refuses_private_answer(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo(["127.0.0.1"]))
    try:
        court_api._guarded_create_connection(("evil.example", 80), 2)
    except OSError as e:
        assert "non-public" in str(e)
    else:
        raise AssertionError("private address was not refused at connect time")


def test_rebinding_between_check_and_connect_is_refused(monkeypatch):
    # first lookup (URL check) says public, second (connect) says loopback
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo(["93.184.216.34", "127.0.0.1"]))
    assert court_api._check_public_url("http://rebind.example/x.pdf") == ""
    opener = court_api._safe_opener()
    try:
        opener.open("http://rebind.example/x.pdf", timeout=2)
    except Exception as e:  # urllib wraps the OSError in URLError
        assert "non-public" in str(e)
    else:
        raise AssertionError("rebinding to loopback was not refused")


def test_ipv4_mapped_private_refused(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo(["::ffff:10.0.0.1"]))
    try:
        court_api._guarded_create_connection(("m.example", 443), 2)
    except OSError as e:
        assert "non-public" in str(e)
    else:
        raise AssertionError("ipv4-mapped private address was not refused")


def test_opener_has_guarded_handlers():
    opener = court_api._safe_opener(["supremecourt.ge"])
    kinds = {type(h).__name__ for h in opener.handlers}
    assert {"_GuardedHTTPHandler", "_GuardedHTTPSHandler", "_SafeRedirectHandler"} <= kinds
    assert "HTTPHandler" not in kinds and "HTTPSHandler" not in kinds


if __name__ == "__main__":
    from _harness import run
    run(globals())
