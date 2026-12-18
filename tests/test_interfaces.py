from pathlib import Path

from orchard.node import interfaces

FIXTURES = Path(__file__).parent / "fixtures"


def text(name):
    return (FIXTURES / name).read_text()


def test_hardware_ports_mini():
    ports = interfaces.parse_hardware_ports(text("hardwareports-mini.txt"))
    assert ports["en1"] == "Wi-Fi"
    assert ports["en2"] == "Thunderbolt 1"
    assert ports["en4"] == "Thunderbolt 3"
    assert ports["en0"] == "Ethernet"


def test_thunderbolt_devices_excludes_bridge_and_others():
    ports = {"en1": "Wi-Fi", "en2": "Thunderbolt 1", "bridge0": "Thunderbolt Bridge",
             "en5": "Ethernet Adapter (en5)"}
    assert interfaces.thunderbolt_devices(ports) == ["en2"]


def test_ipv4_addresses_from_ifconfig():
    addrs = interfaces.parse_ifconfig(text("ifconfig-mini.txt"))
    assert addrs["en1"] == ["192.168.1.36"]
    assert addrs["en4"] == ["169.254.11.11"]
    assert "lo0" in addrs


def test_thunderbolt_addresses_mini_skips_non_thunderbolt_link_local():
    # en10 also has a 169.254 address but is not a Thunderbolt port.
    found = interfaces.thunderbolt_addresses(text("hardwareports-mini.txt"), text("ifconfig-mini.txt"))
    assert found == ["169.254.11.11"]


def test_thunderbolt_addresses_studio():
    found = interfaces.thunderbolt_addresses(
        text("hardwareports-studio.txt"), text("ifconfig-studio.txt"))
    assert found == ["169.254.22.22"]


def test_thunderbolt_addresses_none_when_cable_unplugged():
    assert interfaces.thunderbolt_addresses(text("hardwareports-mini.txt"), "lo0: flags=1\n\tinet 127.0.0.1\n") == []


def test_each_thunderbolt_port_has_its_device_and_address():
    found = interfaces.port_links(text("hardwareports-mini.txt"), text("ifconfig-mini.txt"))
    assert found["3"] == ("en4", "169.254.11.11")
    assert found["1"] == ("en2", None)
    studio = interfaces.port_links(text("hardwareports-studio.txt"), text("ifconfig-studio.txt"))
    assert studio["2"] == ("en3", "169.254.22.22")


# A cable can be plugged in while macOS has no network connection for its port (seen on
# 19 Dec: the Thunderbolt services were deleted), so nothing crosses it. Spot that, and fix it.
HARDWARE_PORTS = """Hardware Port: Ethernet
Device: en0
Ethernet Address: 00:00:00:00:00:01

Hardware Port: Wi-Fi
Device: en1
Ethernet Address: 00:00:00:00:00:02

Hardware Port: Thunderbolt 1
Device: en2
Ethernet Address: 00:00:00:00:00:03

Hardware Port: Thunderbolt 2
Device: en3
Ethernet Address: 00:00:00:00:00:04

Hardware Port: Thunderbolt 3
Device: en4
Ethernet Address: 00:00:00:00:00:05
"""
NO_CABLE_SERVICES = """An asterisk (*) denotes that a network service is disabled.
(1) Ethernet
(Hardware Port: Ethernet, Device: en0)

(2) Wi-Fi
(Hardware Port: Wi-Fi, Device: en1)

(3) Tailscale
(Hardware Port: io.tailscale.ipn.macos, Device: )
"""
ONE_PER_PORT = NO_CABLE_SERVICES + """
(4) EXO Thunderbolt 3
(Hardware Port: Thunderbolt 3, Device: en4)

(*5) Thunderbolt 1
(Hardware Port: Thunderbolt 1, Device: en2)
"""
BRIDGE = NO_CABLE_SERVICES + """
(4) Thunderbolt Bridge
(Hardware Port: Thunderbolt Bridge, Device: bridge0)
"""
BRIDGE_IFCONFIG = "bridge0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n" \
                  "\tmember: en2 flags=3<LEARNING,DISCOVER>\n\tmember: en3 flags=3<LEARNING,DISCOVER>\n"


def test_ports_with_no_network_connection_are_found():
    assert interfaces.ports_without_network(HARDWARE_PORTS, NO_CABLE_SERVICES, "") == [("1", "en2", None), ("2", "en3", None), ("3", "en4", None)]


def test_a_port_counts_when_it_has_its_own_enabled_service_or_is_in_a_bridge():
    # Thunderbolt 1's own service is switched off (*): it has no network, and the fix turns it on.
    assert interfaces.ports_without_network(HARDWARE_PORTS, ONE_PER_PORT, "") == [("1", "en2", "Thunderbolt 1"), ("2", "en3", None)]
    assert interfaces.ports_without_network(HARDWARE_PORTS, BRIDGE, BRIDGE_IFCONFIG) == [("3", "en4", None)]


def test_the_fix_adds_a_service_per_port_and_quotes_everything():
    script = interfaces.cable_fix_script([("1", "en2", None), ("3", "en4", "EXO Thunderbolt 3")])
    assert script.startswith("#!/bin/zsh\n")
    assert "sudo networksetup -createnetworkservice 'Thunderbolt 1' en2" in script
    assert "sudo networksetup -setdhcp 'Thunderbolt 1'" in script
    assert "sudo networksetup -setnetworkserviceenabled 'EXO Thunderbolt 3' on" in script
    assert "createnetworkservice 'Thunderbolt 3'" not in script
    assert "password" in script  # tells the person what to type
