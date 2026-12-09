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


# A Mac that is switched off: macOS can take 5 s to give up on its name, and remembers that only
# for a few seconds. Apps such as Offivelle Bots wait 1.5 s for the model list, so Cluster must
# answer from what it knows and check the missing Mac in the background.

@pytest.fixture
def fresh_memory():
    for memory in (address._down, address._rechecked, address._rechecks):
        memory.clear()
    yield
    for memory in (address._down, address._rechecked, address._rechecks):
        memory.clear()


def _timed_route(url, timeout):
    """route() and how long it took, measured inside the loop (as the running app sees it)."""
    import time

    async def go():
        started = time.monotonic()
        found = await address.route(url, timeout=timeout)
        return found, time.monotonic() - started
    return asyncio.run(go())


def _slow_lookup(monkeypatch, seconds=3.0):
    import time
    monkeypatch.setattr(address, "resolve", lambda host: time.sleep(seconds) or ["127.0.0.1"])


def test_a_slow_name_lookup_gives_up_quickly(monkeypatch, fresh_memory):
    _slow_lookup(monkeypatch)
    found, seconds = _timed_route("http://switched-off-mac.local:9", 0.3)
    assert found is None and seconds < 1.5


def test_a_mac_that_did_not_answer_is_reported_off_at_once(monkeypatch, fresh_memory):
    assert asyncio.run(address.route("http://192.0.2.1:9", timeout=0.3)) is None
    _slow_lookup(monkeypatch)
    found, seconds = _timed_route("http://192.0.2.1:9", 0.3)
    assert found is None and seconds < 0.2


def test_a_mac_that_comes_back_is_found_again(listener, fresh_memory):
    import time
    url = f"http://127.0.0.1:{listener}"
    address._down[url] = time.monotonic()  # it was off a moment ago

    async def twice():
        first = await address.route(url, timeout=1.0)  # answered at once from memory...
        await asyncio.sleep(0.5)  # ...while a check in the background finds it again
        return first, await address.route(url, timeout=1.0)

    first, second = asyncio.run(twice())
    assert first is None and second == (url, f"127.0.0.1:{listener}")


def test_a_mac_that_stays_off_is_still_answered_at_once_much_later(monkeypatch, fresh_memory):
    import time
    address._down["http://switched-off-mac.local:9"] = time.monotonic() - 3600  # off for an hour
    _slow_lookup(monkeypatch)
    found, seconds = _timed_route("http://switched-off-mac.local:9", 0.3)
    assert found is None and seconds < 0.2


def test_a_switched_off_mac_is_checked_again_at_most_every_few_seconds(monkeypatch, fresh_memory):
    import time
    lookups = []
    monkeypatch.setattr(address, "resolve", lambda host: lookups.append(host) or [])
    address._down["http://switched-off-mac.local:9"] = time.monotonic()

    async def asked_often():
        for _ in range(5):
            assert await address.route("http://switched-off-mac.local:9", timeout=0.3) is None
            await asyncio.sleep(0.05)
    asyncio.run(asked_often())
    assert len(lookups) == 1
