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
