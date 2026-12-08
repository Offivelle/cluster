import asyncio
import socket

import pytest

from orchard.peers import address


def test_order_prefers_cable_then_network_and_drops_link_local_ipv6():
    found = ["fe80::1%en4", "192.168.1.38", "169.254.22.22", "2001:db8::5", "10.0.0.2"]
    assert address.order_candidates(found) == [
        "169.254.22.22",  # Thunderbolt / direct cable: fastest
        "192.168.1.38",
        "10.0.0.2",
        "2001:db8::5",
    ]


def test_order_removes_duplicates():
    assert address.order_candidates(["10.0.0.2", "10.0.0.2"]) == ["10.0.0.2"]


def test_resolve_literal_ip_needs_no_lookup():
    assert address.resolve("192.168.1.5") == ["192.168.1.5"]


def test_resolve_unknown_name_returns_nothing():
    assert address.resolve("no-such-host.invalid") == []


@pytest.fixture
def listener():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    yield server.getsockname()[1]
    server.close()


def test_first_reachable_skips_dead_address(listener):
    # 192.0.2.1 is reserved for documentation and never answers.
    chosen = asyncio.run(address.first_reachable(["192.0.2.1", "127.0.0.1"], listener, timeout=1.0))
    assert chosen == "127.0.0.1"


def test_first_reachable_returns_none_when_nothing_answers():
    assert asyncio.run(address.first_reachable(["192.0.2.1"], 9, timeout=0.3)) is None


def test_first_reachable_prefers_earlier_candidate_when_both_answer(listener):
    chosen = asyncio.run(address.first_reachable(["127.0.0.1", "localhost"], listener, timeout=1.0))
    assert chosen == "127.0.0.1"


def test_route_url_rewrites_host_and_keeps_name_for_host_header(listener):
    url = f"http://localhost:{listener}"
    target, host_header = asyncio.run(address.route(url, timeout=1.0))
    assert target == f"http://127.0.0.1:{listener}"
    assert host_header == f"localhost:{listener}"


def test_route_returns_none_when_unreachable():
    assert asyncio.run(address.route("http://192.0.2.1:9", timeout=0.3)) is None


def test_a_link_local_address_counts_only_over_a_thunderbolt_port():
    from orchard.peers import address
    cable = lambda: {"en4", "bridge0"}
    assert address.over_the_cable("169.254.1.2", interface_of=lambda a: "en4", cable_interfaces=cable)
    assert not address.over_the_cable("169.254.7.7", interface_of=lambda a: "en1", cable_interfaces=cable)  # Wi-Fi
    assert not address.over_the_cable("169.254.7.7", interface_of=lambda a: None, cable_interfaces=cable)
    assert address.over_the_cable("100.101.1.1", interface_of=lambda a: "utun3", cable_interfaces=cable)  # Tailscale: judged elsewhere
