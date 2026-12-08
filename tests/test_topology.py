"""Which cable joins which Macs, and the loop MLX's ring needs (from each Mac's port IDs)."""
from orchard.cluster import topology


def port(uuid, peer=None, device="en2", address=None):
    return {"uuid": uuid, "peer_uuid": peer, "connected": peer is not None,
            "device": device, "address": address}


def mac(*ports):
    return {"thunderbolt_ports": list(ports)}


def joined(pairs, n):
    """Macs 0..n-1 with one cable per pair; Mac i's end of cable to j is 169.254.i.j on en{j}."""
    macs = [[] for _ in range(n)]
    for a, b in pairs:
        macs[a].append(port(f"{a}-{b}", f"{b}-{a}", f"en{b}", f"169.254.{a}.{b}"))
        macs[b].append(port(f"{b}-{a}", f"{a}-{b}", f"en{a}", f"169.254.{b}.{a}"))
    return [mac(*p) for p in macs]


def test_two_macs_one_cable():
    macs = joined([(0, 1)], 2)
    plan = topology.ring(macs)
    assert plan.order == [0, 1]
    # Each Mac listens on its own end of the cable from the Mac before it in the loop.
    assert plan.addresses == ["169.254.0.1", "169.254.1.0"]
    assert plan.devices == ["en1", "en0"]


def test_three_macs_in_a_loop():
    plan = topology.ring(joined([(0, 1), (1, 2), (2, 0)], 3))
    assert plan.order[0] == 0 and sorted(plan.order) == [0, 1, 2]
    o = plan.order
    for k in range(3):
        left = o[k - 1]
        assert plan.addresses[k] == f"169.254.{o[k]}.{left}"


def test_four_macs_wired_in_a_loop_out_of_order():
    plan = topology.ring(joined([(0, 2), (2, 1), (1, 3), (3, 0)], 4))
    assert plan.order in ([0, 2, 1, 3], [0, 3, 1, 2])
    assert plan.addresses[1] == f"169.254.{plan.order[1]}.0"


def test_a_chain_is_not_a_loop():
    assert topology.ring(joined([(0, 1), (1, 2)], 3)) is None


def test_a_cable_without_an_address_does_not_count():
    macs = joined([(0, 1), (1, 2), (2, 0)], 3)
    macs[2]["thunderbolt_ports"][1]["address"] = None  # 2's end of the cable to 0 has no address yet
    assert topology.ring(macs) is None


def test_macs_from_an_older_orchard_give_no_plan():
    assert topology.ring([{}, {}]) is None
    assert topology.ring([mac(port("a", "b")), {}]) is None


def test_the_real_mini_and_studio_cable():
    mini = mac(port("90C192CF", "0CB1E29C", "en4", "169.254.11.11"), port("8D116ECE", None, "en3"))
    studio = mac(port("0CB1E29C", "90C192CF", "en3", "169.254.22.22"))
    plan = topology.ring([mini, studio])
    assert plan.addresses == ["169.254.11.11", "169.254.22.22"]
    assert plan.devices == ["en4", "en3"]
