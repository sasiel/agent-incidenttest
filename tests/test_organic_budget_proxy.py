import io
import socket
import threading

import pytest

from incidenttest.organic.budget import Ledger
from incidenttest.organic.proxy import make_server


def test_ledger_counts_and_refuses(tmp_path):
    ledger = Ledger(tmp_path / "spend.json", 5)
    assert ledger.can_start(3) and ledger.spent_usd == 0
    assert ledger.add("run-1", 1.25, 3) == 1.25
    assert ledger.add("run-2", None, 3) == 3  # no cost reported: the worst case is counted
    assert ledger.spent_usd == 4.25
    assert not ledger.can_start(3) and ledger.can_start(0.75)
    again = Ledger(tmp_path / "spend.json", 5)  # survives a restart
    assert again.spent_usd == 4.25 and not again.can_start(1)


@pytest.mark.parametrize("bad", [True, -1, "2", float("nan")])
def test_ledger_treats_odd_costs_as_unknown(tmp_path, bad):
    ledger = Ledger(tmp_path / "spend.json", 10)
    assert ledger.add("r", bad, 3) == 3


def test_ledger_needs_a_positive_cap(tmp_path):
    with pytest.raises(ValueError):
        Ledger(tmp_path / "s.json", 0)


@pytest.fixture
def proxy():
    upstream = socket.socket()
    upstream.bind(("127.0.0.1", 0))
    upstream.listen(1)
    log = io.StringIO()
    server = make_server({"allowed.test"}, host="127.0.0.1", port=0, log=log)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield server.server_address[1], log
    server.shutdown()
    server.server_close()
    upstream.close()


def ask(port, request):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(request)
        return s.recv(200).decode("latin-1")


@pytest.mark.parametrize(
    "request_line",
    [
        b"CONNECT example.com:443 HTTP/1.1\r\n\r\n",
        b"CONNECT allowed.test:22 HTTP/1.1\r\n\r\n",
        b"CONNECT allowed.test.evil.com:443 HTTP/1.1\r\n\r\n",
        b"CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n",
        b"GET http://allowed.test/ HTTP/1.1\r\nHost: allowed.test\r\n\r\n",
        b"\r\n",
    ],
)
def test_proxy_refuses_everything_not_on_the_list(proxy, request_line):
    port, log = proxy
    assert ask(port, request_line).startswith("HTTP/1.1 403")
    assert "DENIED" in log.getvalue()


def test_proxy_tries_to_connect_for_an_allowed_host(proxy):
    port, log = proxy
    # allowed.test does not resolve, so the proxy answers 502: it accepted the host and tried
    assert ask(port, b"CONNECT Allowed.Test:443 HTTP/1.1\r\n\r\n").startswith("HTTP/1.1 502")


# --- final review (plan 3) ---
def test_reserve_before_running_and_settle_after(tmp_path):
    a = Ledger(tmp_path / "s.json", 6)
    b = Ledger(tmp_path / "s.json", 6)  # a second invocation looking at the same file
    assert a.reserve("a1", 3) and b.reserve("b1", 3)
    assert not a.reserve("a2", 3) and not b.reserve("b2", 3)  # both see the other's reservation
    a.settle("a1", 1.0)
    assert b.reserve("b2", 2) and Ledger(tmp_path / "s.json", 6).spent_usd == 6.0


def test_unsettled_reservation_keeps_its_worst_case(tmp_path):
    a = Ledger(tmp_path / "s.json", 10)
    a.reserve("crashed-run", 3)
    assert Ledger(tmp_path / "s.json", 10).spent_usd == 3


def test_settle_with_unknown_cost_keeps_the_worst_case(tmp_path):
    a = Ledger(tmp_path / "s.json", 10)
    a.reserve("r", 3)
    a.settle("r", None)
    assert a.spent_usd == 3


# --- pre-publication review ---
@pytest.mark.parametrize("content", ["{broken", '{"entries": 5}', '{"entries": [{"run": "r"}]}',
                                     '{"entries": [{"run": "r", "counted_usd": -50}]}', "[]"])
def test_unreadable_ledger_is_an_error_not_a_reset(tmp_path, content):
    path = tmp_path / "s.json"
    path.write_text(content)
    with pytest.raises(ValueError, match="cannot be read"):
        Ledger(path, 10)
    assert path.read_text() == content


def test_release_and_private_file(tmp_path):
    ledger = Ledger(tmp_path / "s.json", 6)
    assert ledger.reserve("a", 3) and ledger.reserve("b", 3)
    ledger.release("a")
    assert ledger.spent_usd == 3 and ledger.reserve("c", 3)
    assert (tmp_path / "s.json").stat().st_mode & 0o077 == 0
