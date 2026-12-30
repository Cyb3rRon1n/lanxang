from lanxang.wiring.build import build_wiring, server_macs
from lanxang.wiring.unifi import parse_unifi

DEVICES = [  # same shapes as tests/test_wiring_unifi.py
    {"mac": "02:00:00:00:00:01", "name": "gateway", "model": "UCGF", "type": "udm", "ip": "192.0.2.1",
     "port_table": [{"port_idx": 1, "name": "Port 1", "up": True, "speed": 1000, "mac": "02:00:00:00:00:02"},
                    {"port_idx": 2, "name": "Port 2", "up": True, "speed": 1000, "mac": "02:00:00:00:00:06"},
                    {"port_idx": 3, "name": "Port 3", "up": True, "speed": 2500},
                    {"port_idx": 4, "name": "Port 4", "up": True, "speed": 2500},
                    {"port_idx": 5, "name": "Port 5", "up": True, "speed": 2500}],
     "last_uplink": {"type": "wire", "uplink_mac": "00:00:5e:00:53:99", "port_idx": 5}},
    {"mac": "02:00:00:00:00:03", "name": "ap-express", "model": "UX7", "type": "udm", "radio_table": [{}],
     "port_table": [{"port_idx": 1, "up": True, "speed": 2500}, {"port_idx": 2, "up": True, "speed": 2500}],
     "last_uplink": {"type": "wire", "uplink_mac": "02:00:00:00:00:01", "uplink_remote_port": 4, "port_idx": 2}},
    {"mac": "02:00:00:00:00:04", "name": "mesh-ap", "type": "uap",
     "last_uplink": {"type": "wireless", "uplink_mac": "02:00:00:00:00:03"}},
]
CLIENTS = [
    {"mac": "02:00:00:00:00:10", "is_wired": True, "hostname": "core-switch", "ip": "192.0.2.2",
     "sw_mac": "02:00:00:00:00:01", "sw_port": 2},
    {"mac": "00:00:5e:00:53:01", "is_wired": True, "hostname": "nas", "ip": "192.0.2.10",
     "sw_mac": "02:00:00:00:00:01", "sw_port": 1},                     # really behind core-switch gi5
] + [{"mac": f"00:00:5e:00:53:{40 + i:02x}", "is_wired": True, "hostname": f"tv-{i}",
      "sw_mac": "02:00:00:00:00:01", "sw_port": 3} for i in range(5)]    # unmanaged bridge on Port 3

SWITCH = {
    "name": "core-switch", "host": "192.0.2.2", "sys_name": "core-switch", "chassis_mac": "02:00:00:00:00:10",
    "weak_privacy": False,
    "ports": {"gi1": {"index": 49, "up": True, "speed": 1000, "alias": ""},
              "gi2": {"index": 50, "up": True, "speed": 1000, "alias": ""},
              "gi5": {"index": 53, "up": True, "speed": 1000, "alias": ""},
              "gi6": {"index": 54, "up": False, "speed": 0, "alias": ""}},
    "neighbors": [{"port": "gi1", "chassis_mac": "02:00:00:00:00:02", "chassis": "", "remote_port": "",
                   "remote_port_mac": "02:00:00:00:00:02", "remote_port_desc": "", "sys_name": "gateway"},
                  {"port": "gi2", "chassis_mac": "02:00:00:00:00:06", "chassis": "", "remote_port": "",
                   "remote_port_mac": "02:00:00:00:00:06", "remote_port_desc": "", "sys_name": "gateway"}],
    "fdb": [{"port": "gi1", "mac": f"00:00:5e:00:53:{40 + i:02x}", "vlan": 1} for i in range(5)]
           + [{"port": "gi5", "mac": "00:00:5e:00:53:01", "vlan": 1},
              {"port": "gi5", "mac": "bc:24:11:00:00:01", "vlan": 1}],
}
INVENTORY = [{"id": 7, "name": "nas", "kind": "server", "sightings": [{"mac": "00:00:5e:00:53:01"}]},
             {"id": 8, "name": "nas-guest", "kind": "other", "sightings": [{"mac": "bc:24:11:00:00:01"}]}]
CABLING = {"panels": [{"panel": "PP1", "port": 5, "switch": "core-switch", "switch_port": "gi5",
                       "label": "Rack - nas", "color": "blue"},
                      {"panel": "PP1", "port": 9, "switch": "core-switch", "switch_port": "gi30",
                       "label": "", "color": ""}],
           "ports": {"gateway:Port 3": {"label": "ISP Wi-Fi bridge", "color": "yellow"}}, "error": None}


def _build():
    return build_wiring([SWITCH], parse_unifi(DEVICES, CLIENTS), INVENTORY, CABLING)


def _link(snapshot, a_name, a_port):
    names = {n["id"]: n["name"] for n in snapshot["nodes"]}
    return [l for l in snapshot["links"] if names[l["a"]] == a_name and l["a_port"] == a_port]


def test_infrastructure_links():
    snap = _build()
    names = {n["id"]: n for n in snap["nodes"]}
    assert any(n["kind"] == "wan" for n in snap["nodes"])
    assert "mesh-ap" not in {n["name"] for n in snap["nodes"]}                 # no cable: listed apart
    assert [(ap["name"], names[ap["parent"]]["name"]) for ap in snap["wireless"]] == [("mesh-ap", "ap-express")]
    express = _link(snap, "gateway", "Port 4")[0]
    assert names[express["b"]]["name"] == "ap-express" and express["b_port"] == "Port 2" and express["speed"] == 2500
    core = _link(snap, "gateway", "Port 1")[0]
    assert names[core["b"]]["name"] == "core-switch" and core["b_port"] == "gi1" and core["via"] == "lldp"


def test_hosts_from_fdb_with_guests_behind_and_patch():
    snap = _build()
    names = {n["id"]: n for n in snap["nodes"]}
    nas_link = _link(snap, "core-switch", "gi5")[0]
    nas = names[nas_link["b"]]
    assert nas["name"] == "nas" and nas["device_id"] == 7 and nas["behind"] == ["nas-guest"]
    assert nas_link["patch"] == "PP1-05" and nas_link["label"] == "Rack - nas" and nas_link["color"] == "blue"
    assert not _link(snap, "gateway", "Port 1")[0]["b"].startswith("h:")     # nas not placed on the gateway


def test_unmanaged_bridge_and_port_label():
    snap = _build()
    names = {n["id"]: n for n in snap["nodes"]}
    bridge_link = _link(snap, "gateway", "Port 3")[0]
    bridge = names[bridge_link["b"]]
    assert bridge["kind"] == "bridge" and bridge["name"] == "ISP Wi-Fi bridge" and len(bridge["behind"]) == 5
    assert bridge_link["color"] == "yellow"


def test_warnings_double_link_and_bad_panel():
    snap = _build()
    assert any("2 links between gateway and core-switch" in w for w in snap["warnings"])
    assert any("PP1-09: core-switch has no port gi30" in w for w in snap["warnings"])
    panel = next(p for p in snap["panels"] if p["port"] == 5)
    assert panel["device"] == "nas" and panel["speed"] == 1000 and panel["up"] is True


def test_snmp_only_no_unifi():
    snap = build_wiring([SWITCH], None, INVENTORY, {"panels": [], "ports": {}, "error": None})
    assert any(n["name"] == "nas" for n in snap["nodes"])
    assert all(n["kind"] != "wan" for n in snap["nodes"])

def test_hypervisor_with_guests_stays_a_host():
    switch = dict(SWITCH, fdb=[{"port": "gi5", "mac": "00:00:5e:00:53:01", "vlan": 1}]
                  + [{"port": "gi5", "mac": f"bc:24:11:00:00:0{i}", "vlan": 1} for i in range(1, 6)])
    snap = build_wiring([switch], None, INVENTORY, {"panels": [], "ports": {}, "error": None})
    host = next(n for n in snap["nodes"] if n["name"] == "nas")
    assert len(host["behind"]) == 5


def test_named_device_beats_unnamed_bmc_on_the_same_port():
    switch = dict(SWITCH, fdb=[{"port": "gi5", "mac": "00:00:5e:00:53:0b", "vlan": 1},
                               {"port": "gi5", "mac": "00:00:5e:00:53:01", "vlan": 1}])
    inventory = INVENTORY + [{"id": 9, "name": "192.0.2.98", "kind": "other",
                              "sightings": [{"mac": "00:00:5e:00:53:0b"}]}]
    snap = build_wiring([switch], None, inventory, {"panels": [], "ports": {}, "error": None})
    host = next(n for n in snap["nodes"] if n["kind"] == "host")
    assert host["name"] == "nas" and host["behind"] == ["192.0.2.98"]


def _port(name, mac, master=None, perm_mac=None):
    return {"name": name, "mac": mac, "perm_mac": perm_mac, "speed": 1000, "up": True, "bus": None,
            "master": master, "master_mac": None}


PVE1 = {"upd:pve1": {"name": "pve1", "host": "192.0.2.11",
                     "ports": [_port("eno1", "aa:bb:cc:00:00:01"), _port("eno2", "aa:bb:cc:00:00:02")]}}
NO_CABLING = {"panels": [], "ports": {}, "error": None}


def _server_switch(fdb, neighbors=()):
    ports = {str(n): {"index": n, "up": True, "speed": 1000, "alias": ""} for n in (14, 15)}
    return dict(SWITCH, ports=ports, neighbors=list(neighbors),
                fdb=[{"port": port, "mac": mac, "vlan": 1} for port, mac in fdb])


def test_server_with_two_cables_is_one_box():
    switch = _server_switch([("14", "aa:bb:cc:00:00:01"), ("15", "aa:bb:cc:00:00:02")])
    snap = build_wiring([switch], None, INVENTORY, NO_CABLING, servers=PVE1)
    servers = [n for n in snap["nodes"] if n["id"].startswith("srv:")]
    assert [(n["id"], n["kind"], n["name"], n["ip"]) for n in servers] == [("srv:upd:pve1", "server", "pve1", "192.0.2.11")]
    assert {"aa:bb:cc:00:00:01", "aa:bb:cc:00:00:02"} <= set(servers[0]["macs"])
    assert sorted((l["a_port"], l["b_port"]) for l in snap["links"] if l["b"] == "srv:upd:pve1") == \
        [("14", "eno1"), ("15", "eno2")]
    assert not [n for n in snap["nodes"] if n["id"].startswith("h:")]
    assert set(servers[0]["ports"]) == {"eno1", "eno2"}


def test_bridge_guests_stay_behind():
    switch = _server_switch([("14", "aa:bb:cc:00:00:01")] + [("14", f"bc:24:11:00:00:0{i}") for i in range(1, 4)])
    snap = build_wiring([switch], None, INVENTORY, NO_CABLING, servers=PVE1)
    server = next(n for n in snap["nodes"] if n["id"] == "srv:upd:pve1")
    assert _link(snap, "core-switch", "14")[0]["b"] == "srv:upd:pve1"
    assert server["behind"] == ["nas-guest", "bc:24:11:00:00:02", "bc:24:11:00:00:03"]


def test_bond_slaves_share_the_bond_name_unless_lldp_names_them():
    bonded = {"upd:pve1": {"name": "pve1", "host": "192.0.2.11",
                           "ports": [_port("eno1", "aa:bb:cc:00:00:10", "bond0"),
                                     _port("eno2", "aa:bb:cc:00:00:10", "bond0")]}}
    fdb = [("14", "aa:bb:cc:00:00:10"), ("15", "aa:bb:cc:00:00:10")]
    snap = build_wiring([_server_switch(fdb)], None, INVENTORY, NO_CABLING, servers=bonded)
    assert [l["b_port"] for l in snap["links"] if l["b"] == "srv:upd:pve1"] == ["bond0", "bond0"]

    lldp = {"port": "15", "chassis_mac": "aa:bb:cc:00:00:10", "chassis": "", "remote_port": "eno2",
            "remote_port_mac": None, "remote_port_desc": "", "sys_name": "pve1"}
    snap = build_wiring([_server_switch(fdb, [lldp])], None, INVENTORY, NO_CABLING, servers=bonded)
    assert {l["a_port"]: l["b_port"] for l in snap["links"] if l["b"] == "srv:upd:pve1"} == {"14": "bond0", "15": "eno2"}


def test_server_without_a_cable_adds_nothing():
    assert build_wiring([SWITCH], parse_unifi(DEVICES, CLIENTS), INVENTORY, CABLING, servers=PVE1) == _build()


def test_servers_none_is_unchanged():
    assert build_wiring([SWITCH], parse_unifi(DEVICES, CLIENTS), INVENTORY, CABLING, servers={}) == _build()


def test_server_macs_rules():
    servers = {"upd:a": {"name": "a", "host": "192.0.2.21",
                         "ports": [_port("eno1", "aa:bb:cc:00:00:21", "bond0", perm_mac="aa:bb:cc:00:00:31"),
                                   _port("eno2", "aa:bb:cc:00:00:21", "bond0", perm_mac="aa:bb:cc:00:00:32"),
                                   dict(_port("eno3", "aa:bb:cc:00:00:23", "vmbr1"), master_mac="aa:bb:cc:00:00:43"),
                                   _port("eno4", "aa:bb:cc:00:00:99")]},
               "upd:b": {"name": "b", "host": "192.0.2.22", "ports": [_port("eth0", "aa:bb:cc:00:00:99")]}}
    assert server_macs(servers) == {"aa:bb:cc:00:00:21": ("upd:a", "bond0"), "aa:bb:cc:00:00:23": ("upd:a", "eno3"),
                                    "aa:bb:cc:00:00:31": ("upd:a", "eno1"), "aa:bb:cc:00:00:32": ("upd:a", "eno2"),
                                    "aa:bb:cc:00:00:43": ("upd:a", "eno3")}


def test_server_on_a_unifi_port_and_an_snmp_port_is_one_box():
    switch = dict(SWITCH, fdb=SWITCH["fdb"] + [{"port": "gi6", "mac": "aa:bb:cc:00:00:01", "vlan": 1}])
    clients = CLIENTS + [{"mac": "aa:bb:cc:00:00:02", "is_wired": True, "hostname": "pve1-eno2", "ip": "192.0.2.12",
                          "sw_mac": "02:00:00:00:00:01", "sw_port": 6}]
    snap = build_wiring([switch], parse_unifi(DEVICES, clients), INVENTORY, CABLING, servers=PVE1)
    assert sorted((l["via"], l["a_port"], l["b_port"]) for l in snap["links"] if l["b"] == "srv:upd:pve1") == \
        [("fdb", "gi6", "eno1"), ("unifi", "Port 6", "eno2")]
    assert next(n for n in snap["nodes"] if n["id"] == "srv:upd:pve1")["behind"] == []


def test_server_with_guests_on_a_unifi_port_is_not_an_unmanaged_switch():
    # A Proxmox host's guests (virtual MACs) share its cable: they sit behind the server, not a dumb switch.
    clients = CLIENTS + [{"mac": "aa:bb:cc:00:00:01", "is_wired": True, "hostname": "pve1", "ip": "192.0.2.11",
                          "sw_mac": "02:00:00:00:00:01", "sw_port": 6}] \
        + [{"mac": f"bc:24:11:00:01:0{i}", "is_wired": True, "hostname": f"guest-{i}", "ip": f"192.0.2.3{i}",
            "sw_mac": "02:00:00:00:00:01", "sw_port": 6} for i in range(1, 5)]
    snap = build_wiring([SWITCH], parse_unifi(DEVICES, clients), INVENTORY, CABLING, servers=PVE1)
    assert not any(n["kind"] == "bridge" and n["id"].endswith(":Port 6") for n in snap["nodes"])
    server = next(n for n in snap["nodes"] if n["id"] == "srv:upd:pve1")
    assert server["behind"] == [f"guest-{i}" for i in range(1, 5)]


def test_lldp_chassis_of_another_nic_does_not_rename_the_cable():
    lldp = {"port": "15", "chassis_mac": "aa:bb:cc:00:00:01", "chassis": "", "remote_port": "",
            "remote_port_mac": "aa:bb:cc:00:00:02", "remote_port_desc": "uplink to core", "sys_name": "pve1"}
    switch = _server_switch([("14", "aa:bb:cc:00:00:01"), ("15", "aa:bb:cc:00:00:02")], [lldp])
    snap = build_wiring([switch], None, INVENTORY, NO_CABLING, servers=PVE1)
    assert {l["a_port"]: l["b_port"] for l in snap["links"] if l["b"] == "srv:upd:pve1"} == {"14": "eno1", "15": "eno2"}


def test_server_without_name_or_host_still_builds():
    bare = {"upd:pve1": {"ports": PVE1["upd:pve1"]["ports"]}}
    snap = build_wiring([_server_switch([("14", "aa:bb:cc:00:00:01")])], None, INVENTORY, NO_CABLING, servers=bare)
    assert [(n["name"], n["ip"]) for n in snap["nodes"] if n["kind"] == "server"] == [("upd:pve1", "")]


def test_a_listed_vm_never_takes_its_hosts_unifi_cable():
    vm1 = {"upd:vm1": {"name": "vm1", "host": "192.0.2.31", "ports": [_port("eth0", "bc:24:11:00:00:05")]}}
    clients = CLIENTS + [{"mac": mac, "is_wired": True, "hostname": name, "ip": ip, "sw_mac": "02:00:00:00:00:01",
                          "sw_port": 6}
                         for mac, name, ip in (("bc:24:11:00:00:05", "vm1", "192.0.2.31"),
                                               ("00:00:5e:00:53:20", "pve", "192.0.2.30"))]
    snap = build_wiring([SWITCH], parse_unifi(DEVICES, clients), INVENTORY, CABLING, servers=vm1)
    assert not [l for l in snap["links"] if l["b"] == "srv:upd:vm1"]

    pve = dict(vm1, **{"upd:pve": {"name": "pve", "host": "192.0.2.30", "ports": [_port("eno1", "00:00:5e:00:53:20")]}})
    snap = build_wiring([SWITCH], parse_unifi(DEVICES, clients), INVENTORY, CABLING, servers=pve)
    assert [(l["a_port"], l["b"], l["b_port"]) for l in _link(snap, "gateway", "Port 6")] == [("Port 6", "srv:upd:pve", "eno1")]


def test_busy_port_with_an_unreadable_ap_shows_the_ap_and_who_is_behind_it():
    # An eero in bridge mode: LLDP names it, Lanxang can't read its ports, its Wi-Fi devices sit on one switch port.
    eero, eero_ip_mac = "02:00:00:00:00:40", "02:00:00:00:00:41"
    phones = [f"00:00:5e:00:53:{0x60 + i:02x}" for i in range(5)]
    switch = {**SWITCH,
              "ports": {**SWITCH["ports"], "gi7": {"index": 55, "up": True, "speed": 1000, "alias": ""}},
              "neighbors": SWITCH["neighbors"] + [
                  {"port": "gi7", "chassis_mac": eero, "chassis": "", "remote_port": "eth0",
                   "remote_port_mac": "", "remote_port_desc": "", "sys_name": "eero",
                   "caps": ["access point", "bridge", "router"]}],
              "fdb": SWITCH["fdb"] + [{"port": "gi7", "mac": mac, "vlan": 1} for mac in [eero, eero_ip_mac, *phones]]}
    inventory = INVENTORY + [{"id": 9, "name": "eero", "kind": "other", "sightings": [{"mac": eero_ip_mac}]},
                             {"id": 10, "name": "desktop-2", "kind": "other", "sightings": [{"mac": phones[0]}]}]

    snap = build_wiring([switch], parse_unifi(DEVICES, CLIENTS), inventory, CABLING)

    [link] = _link(snap, "core-switch", "gi7")
    ap = next(n for n in snap["nodes"] if n["id"] == link["b"])
    assert (ap["name"], ap["kind"], link["b_port"]) == ("eero", "ap", "eth0")
    assert "desktop-2" in ap["behind"] and len(ap["behind"]) == 5      # the eero's own MACs are not "behind" it
    assert any(u["port"] == "gi7" for u in snap["unread"])               # still offered in Setup: its ports stay unread


def test_a_device_named_only_by_its_ip_takes_unifis_hostname():
    clients = CLIENTS + [{"mac": "00:00:5e:00:53:01", "is_wired": True, "hostname": "nas", "ip": "192.0.2.10",
                          "sw_mac": "02:00:00:00:00:01", "sw_port": 1}]
    inventory = [{"id": 7, "name": "192.0.2.10", "kind": "other", "sightings": [{"mac": "00:00:5e:00:53:01"}]}]

    snap = build_wiring([SWITCH], parse_unifi(DEVICES, clients), inventory, CABLING)

    [link] = _link(snap, "core-switch", "gi5")
    node = next(n for n in snap["nodes"] if n["id"] == link["b"])
    assert (node["name"], node["device_id"]) == ("nas", 7)             # still the same inventory device


def test_every_box_has_a_plain_type():
    inventory = INVENTORY + [{"id": 11, "name": "desk-pc", "kind": "workstation",
                              "sightings": [{"mac": "00:00:5e:00:53:01"}]}]
    inventory = [d for d in inventory if d["id"] != 7]                  # the nas MAC is now a desktop

    snap = build_wiring([SWITCH], parse_unifi(DEVICES, CLIENTS), inventory, CABLING)
    types = {n["name"]: n["type"] for n in snap["nodes"]}

    assert types["gateway"] == "Router" and types["core-switch"] == "Switch" and types["ap-express"] == "Wi-Fi access point"
    assert types["desk-pc"] == "Computer"                              # from the inventory's kind
    assert all(n["type"] for n in snap["nodes"])


def test_a_reporting_machine_takes_its_inventory_type():
    # A laptop that reports its ports (Updates) is drawn like a server, but says what the inventory says it is.
    switch = _server_switch([("14", "aa:bb:cc:00:00:01")])
    inventory = [{"id": 12, "name": "laptop", "kind": "workstation", "ip": "192.0.2.11",
                  "sightings": [{"mac": "aa:bb:cc:00:00:01"}]}]
    snap = build_wiring([switch], None, inventory, NO_CABLING, servers=PVE1)
    box = next(n for n in snap["nodes"] if n["id"] == "srv:upd:pve1")
    assert (box["kind"], box["type"]) == ("server", "Computer")


def test_boxes_carry_a_colour_group():
    inventory = [d for d in INVENTORY if d["id"] != 7] + [
        {"id": 11, "name": "desk-pc", "kind": "workstation", "sightings": [{"mac": "00:00:5e:00:53:01"}]}]
    snap = build_wiring([SWITCH], parse_unifi(DEVICES, CLIENTS), inventory, CABLING)
    groups = {n["name"]: n["group"] for n in snap["nodes"]}

    assert groups["gateway"] == groups["core-switch"] == groups["ap-express"] == "network"
    assert groups["desk-pc"] == "computer"
    assert {n["group"] for n in snap["nodes"]} <= {"network", "server", "computer", "media", "home", "other"}


def test_behind_details_carry_each_devices_type_and_inventory_link():
    eero = "02:00:00:00:00:40"
    phones = [f"00:00:5e:00:53:{0x60 + i:02x}" for i in range(5)]
    switch = {**SWITCH,
              "ports": {**SWITCH["ports"], "gi7": {"index": 55, "up": True, "speed": 1000, "alias": ""}},
              "neighbors": SWITCH["neighbors"] + [
                  {"port": "gi7", "chassis_mac": eero, "chassis": "", "remote_port": "eth0", "remote_port_mac": "",
                   "remote_port_desc": "", "sys_name": "eero", "caps": ["access point"]}],
              "fdb": SWITCH["fdb"] + [{"port": "gi7", "mac": mac, "vlan": 1} for mac in [eero, *phones]]}
    inventory = INVENTORY + [{"id": 10, "name": "iPhone", "kind": "phone", "sightings": [{"mac": phones[0]}]},
                             {"id": 11, "name": "iPhone", "kind": "phone", "sightings": [{"mac": phones[1]}]},
                             {"id": 12, "name": "desk", "kind": "workstation", "sightings": [{"mac": phones[2]}]}]

    snap = build_wiring([switch], parse_unifi(DEVICES, CLIENTS), inventory, CABLING)
    box = next(n for n in snap["nodes"] if n["name"] == "eero")
    detail = {(d["name"], d["device_id"]): (d["type"], d["group"]) for d in box["behind_detail"]}

    assert detail[("iPhone", 10)] == detail[("iPhone", 11)] == ("Phone or tablet", "media")   # same name, two devices
    assert detail[("desk", 12)] == ("Computer", "computer")
    assert len(box["behind_detail"]) == 5 and "behind_macs" not in box


def test_access_points_joined_over_wifi_chain_and_count_their_devices():
    def ap(n, uplink):
        return {"mac": f"02:00:00:00:00:{n:02x}", "name": f"mesh-{n}", "type": "uap",
                "last_uplink": {"type": "wireless", "uplink_mac": uplink}}

    far, near, lost = ap(0x21, "02:00:00:00:00:20"), ap(0x20, "02:00:00:00:00:03"), ap(0x22, "02:00:00:00:00:99")
    unifi = parse_unifi([*DEVICES, far, near, lost], CLIENTS)
    unifi["everyone"] = [{"wifi": {"ap": "mesh-32"}}, {"wifi": {"ap": "ap-express"}}, {"wifi": None}, {}]
    snap = build_wiring([SWITCH], unifi, INVENTORY, CABLING)
    assert [(a["name"], a["wifi"]) for a in snap["wireless"]] == [("mesh-ap", 0), ("mesh-32", 1), ("mesh-33", 0)]
    assert snap["wireless"][2]["parent"] == snap["wireless"][1]["id"]       # found although UniFi listed it first
    assert next(n for n in snap["nodes"] if n["name"] == "ap-express").get("wifi") in (1, None)
