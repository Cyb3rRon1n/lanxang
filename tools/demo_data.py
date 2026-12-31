"""
Made-up home network for screenshots: python tools/demo_data.py <dir> [--degraded | --wide]

Writes <dir>/lanxang.yaml and <dir>/inventory/lanxang.db (plus a small maker table) through the same store APIs
the scans use. Everything is invented: addresses on 192.0.2.0/24 (TEST-NET-1), example.org names.
Run the web UI from <dir> to see it, with a week of history behind the current state. --degraded puts the NAS
pool "tank" in DEGRADED for the hardware docs (and skips the history, which takes most of the run). --wide (also
without history) wires 20 more devices into a 32-port core-switch, to check how the cabling map copes with a wide switch.
"""

import os
import sys
from datetime import datetime, time, timedelta
from pathlib import Path

DIR = Path(sys.argv[1] if len(sys.argv) > 1 else "demo").resolve()
DEGRADED = "--degraded" in sys.argv
WIDE = "--wide" in sys.argv
(DIR / "inventory").mkdir(parents=True, exist_ok=True)
os.chdir(DIR)                                   # the stores open inventory/lanxang.db relative to here

(DIR / "lanxang.yaml").write_text("""\
name: homeserver
web: {auth: proxy}
notify: {ntfy: {url: "https://ntfy.example.org", topic: home-alerts}}
proxmox: {enabled: true, host: 192.0.2.11}
nas: {enabled: true, kind: truenas, url: "https://192.0.2.12", user: lanxang, name: storage}
ups: {enabled: true, host: 192.0.2.10}
wiring: {enabled: true, unifi: {enabled: true, url: "https://192.0.2.1"}}
uptime:
  checks:
    - {name: Photos, target: "https://photos.example.org"}
    - {name: Media, target: "https://media.example.org"}
    - {name: Files, target: "192.0.2.12:445"}
updates: {enabled: true, hosts: [{name: mini, host: 192.0.2.14}]}
""")

# Maker names by MAC prefix (the IEEE oui.csv format); the prefixes are invented for this demo.
MAKERS = {"0C1001": "Apple, Inc.", "0C1002": "Samsung Electronics Co.,Ltd", "0C1003": "Intel Corporate",
          "0C1004": "Ubiquiti Inc", "0C1005": "Super Micro Computer, Inc.", "0C1006": "Brother Industries, LTD.",
          "0C1007": "Roku, Inc", "0C1008": "Sonos, Inc.", "0C1009": "Espressif Inc.", "0C100A": "Google, Inc.",
          "0C100B": "Netgear", "0C100C": "iXsystems, Inc.", "0C100D": "Raspberry Pi Trading Ltd",
          "0C100E": "Nintendo Co.,Ltd", "0C100F": "Signify Netherlands B.V.", "0C1010": "Dell Inc."}
(DIR / "inventory" / "oui.csv").write_text("Registry,Assignment,Organization Name,Organization Address\n" + "".join(
    f'MA-L,{prefix},"{maker}",-\n' for prefix, maker in MAKERS.items()))

from lanxang.alerts import AlertStore                                   # noqa: E402 (after the chdir)
from lanxang.clock import utcnow                                        # noqa: E402
from lanxang.config.models import LanxangConfig                           # noqa: E402
from lanxang.devices import Sighting                                    # noqa: E402
from lanxang.devices.store import InventoryStore                        # noqa: E402
from lanxang.events import LanxangEvent                                   # noqa: E402
from lanxang.intelligence.context import LanxangEnvironmentContext        # noqa: E402
from lanxang.knowledge.store import KnowledgeStore                      # noqa: E402
from lanxang.monitoring import nas, ups                                 # noqa: E402
from lanxang.monitoring.uptime import UptimeStore                       # noqa: E402
from lanxang.posture.store import PostureStore                          # noqa: E402
from lanxang.updates import UpdateStore                                  # noqa: E402
from lanxang.wiring.scan import run_scan                                # noqa: E402
from lanxang.wiring.store import WiringStore                            # noqa: E402
from lanxang.wiring.unifi import parse_unifi, sightings                 # noqa: E402

settings = LanxangConfig.model_validate(__import__("yaml").safe_load((DIR / "lanxang.yaml").read_text()))
now = utcnow()


def mac(maker, n):
    prefix = next(p for p, m in MAKERS.items() if m.startswith(maker))
    return f"{prefix[0:2]}:{prefix[2:4]}:{prefix[4:6]}:00:00:{n:02x}".lower()


# (last octet, name, kind, maker, wired?, state). "new" ones are left for the owner to name.
DEVICES = [
    (1, "gateway", "network", "Ubiquiti", True, "known"), (2, "core-switch", "network", "Ubiquiti", True, "known"),
    (3, "living-room-ap", "network", "Ubiquiti", True, "known"), (4, "desk-switch", "network", "Netgear", True, "known"),
    (10, "homeserver", "container-host", "Super Micro", True, "known"), (11, "pve1", "server", "Dell", True, "known"),
    (12, "storage", "server", "iXsystems", True, "known"), (13, "pi-dns", "server", "Raspberry", True, "known"),
    (20, "office-desktop", "workstation", "Intel", True, "known"), (21, "work-laptop", "workstation", "Dell", False, "known"),
    (22, "kitchen-laptop", "workstation", "Apple", False, "known"), (23, "study-laptop", "workstation", "Intel", False, "known"),
    (30, "printer", "other", "Brother", True, "known"), (31, "living-room-tv", "tv", "Samsung", True, "known"),
    (32, "bedroom-tv", "tv", "Roku", False, "known"), (33, "kitchen-speaker", "iot", "Sonos", False, "known"),
    (34, "lounge-speaker", "iot", "Sonos", False, "known"), (35, "game-console", "other", "Nintendo", False, "known"),
    (36, "media-stick", "tv", "Google", False, "known"), (37, "tablet", "phone", "Apple", False, "known"),
    (40, "phone-a", "phone", "Apple", False, "known"), (41, "phone-b", "phone", "Samsung", False, "known"),
    (42, "phone-c", "phone", "Google", False, "known"), (43, "phone-d", "phone", "Apple", False, "known"),
    (44, "watch", "phone", "Apple", False, "known"),
    (50, "hall-light", "iot", "Signify", False, "known"), (51, "porch-light", "iot", "Signify", False, "known"),
    (52, "lounge-light", "iot", "Signify", False, "known"), (53, "thermostat", "iot", "Espressif", False, "known"),
    (54, "doorbell", "iot", "Espressif", False, "known"), (55, "smart-plug-1", "iot", "Espressif", False, "known"),
    (56, "smart-plug-2", "iot", "Espressif", False, "known"), (57, "air-sensor", "iot", "Espressif", False, "known"),
    (58, "garden-camera", "iot", "Espressif", False, "known"), (59, "hub", "iot", "Signify", True, "known"),
    (70, "Galaxy-Tab", "other", "Samsung", False, "new"), (71, "192.0.2.71", "other", "Espressif", False, "new"),
]
GUESTS = [(100, "photos", "running"), (101, "media", "running"), (102, "backup", "running"),
          (103, "home-automation", "running"), (104, "test-vm", "stopped")]

# UniFi: gateway Port 1 -> core-switch Port 1 (uplink), switch ports to the servers, the AP on PoE Port 8.
GW, SW, AP = mac("Ubiquiti", 1), mac("Ubiquiti", 2), mac("Ubiquiti", 3)
switch_port = {10: 3, 11: 4, 12: 5}
desk = {4, 13, 20, 31, 59}               # behind desk-switch (unmanaged) on the gateway's Port 3
if WIDE:                                  # 20 of the wireless ones plugged into core-switch Ports 6-25 instead
    switch_port.update({octet: 6 + i for i, octet in enumerate([d[0] for d in DEVICES if d[0] > 20 and d[0] not in desk
                                                                 and d[0] != 30][:20])})
UNIFI_DEVICES = [
    {"mac": GW, "name": "gateway", "model": "UCG-Ultra", "type": "udm", "ip": "192.0.2.1",
     "port_table": [{"port_idx": i, "name": f"Port {i}", "up": i in (1, 3, 5), "speed": 2500 if i == 5 else 1000 if i in (1, 3) else 0,
                     "rx_bytes": 10**9, "tx_bytes": 10**9} for i in range(1, 6)],
     "last_uplink": {"type": "wire", "uplink_mac": "02:00:5e:00:53:99", "port_idx": 5}},
    {"mac": SW, "name": "core-switch", "model": "USW-Lite-16-PoE", "type": "usw", "ip": "192.0.2.2", "total_max_power": 45,
     "port_table": [{"port_idx": i, "name": f"Port {i}", "up": i in (1, 8) or i in switch_port.values(),
                     "speed": 1000 if i in (1, 8) or i in switch_port.values() else 0, "full_duplex": True,
                     **({"port_poe": True, "poe_enable": True, "poe_mode": "auto", "poe_power": "6.4", "poe_class": "Class 4"}
                        if i == 8 else {})} for i in range(1, 33 if WIDE else 17)],
     "last_uplink": {"type": "wire", "uplink_mac": GW, "uplink_remote_port": 1, "port_idx": 1}},
    {"mac": AP, "name": "living-room-ap", "model": "U6-Lite", "type": "uap", "ip": "192.0.2.3", "radio_table": [{}],
     "port_table": [{"port_idx": 1, "up": True, "speed": 1000}],
     "last_uplink": {"type": "wire", "uplink_mac": SW, "uplink_remote_port": 8, "port_idx": 1}},
]
UNIFI_CLIENTS = [{"mac": mac(maker, octet), "ip": f"192.0.2.{octet}", "hostname": "" if name.startswith("192.") else name, "network": "Default",
                  **({"is_wired": True, "sw_mac": SW, "sw_port": switch_port[octet]} if octet in switch_port else
                     {"is_wired": True, "sw_mac": GW, "sw_port": 3} if octet in desk else
                     {"is_wired": False, "essid": "home", "ap_mac": AP, "signal": -48 - octet % 17,
                      "radio": "na" if octet % 3 else "ng"})}
                 for octet, name, _, maker, _, _ in DEVICES if octet > 3 and octet != 30]
lan = [Sighting("lan", mac(maker, octet), ip=f"192.0.2.{octet}", mac=mac(maker, octet),
                hostname=None if name.startswith("192.") else name,
                detail={"gateway": True} if octet == 1 else {})
       for octet, name, _, maker, _, _ in DEVICES]
inventory = InventoryStore()

# A week of history before the current state, written through the same stores at back-dated times: every 15 minutes
# a run of each source, a host sample and the uptime checks; every hour a Proxmox scan. UniFi's login timed out for
# all of days -5 and -2, and Media was down for 20 minutes on day -3. The two "new" devices aren't in it.
known = [s for s in lan if s.ip not in ("192.0.2.70", "192.0.2.71")]
seen_by_unifi = sightings(parse_unifi(UNIFI_DEVICES, UNIFI_CLIENTS))
guests = [Sighting("proxmox", f"pve:{vmid}", ip=f"192.0.2.{vmid - 20}" if up == "running" else None,
                   hostname=name, detail={"type": "qemu" if vmid != 103 else "lxc"}) for vmid, name, up in GUESTS]
outage = datetime.combine(now.date() - timedelta(days=3), time(14, 0))
tick = (now - timedelta(days=7)).replace(minute=0, second=0, microsecond=0)
while not (DEGRADED or WIDE) and tick < now - timedelta(minutes=45):    # ~50 s; the degraded copy needs none
    k = int((tick - now).total_seconds() // 900)                   # a steady wobble from the tick's position
    inventory.record_run("lan", known, now=tick)
    if (tick.date() - now.date()).days in (-5, -2):
        inventory.record_run("unifi", [], ok=False, error="login timed out", now=tick)
    else:
        inventory.record_run("unifi", seen_by_unifi, now=tick)
    inventory.record_run("proxmox", guests, now=tick)
    hours = (tick - now).total_seconds() / 3600
    KnowledgeStore().save_event(LanxangEvent("lanxang.host.sample", "HostSample", {
        "cpu": round(8 + 6 * (tick.hour in range(18, 23)) + k % 5, 1), "mem": round(41 + k % 7 / 2, 1),
        "disk": round(37 + hours / 168, 1), "temp": 46 + k % 4, "storage": {"tank": round(43.75 + hours / 336, 2)}},
        timestamp=tick))
    KnowledgeStore().save_event(LanxangEvent("lanxang.machine.sample", "updates", {"at": tick.isoformat(), "nodes": [
        {"name": "mini", "status": "online", "machine": True, "cpu": 0.09 + k % 6 / 60, "mem": (7 + k % 3 / 2) * 2**30,
         "maxmem": 32 * 2**30, "disk": 540 * 10**9, "maxdisk": 960 * 10**9}]}, timestamp=tick))
    if tick.minute == 0:
        KnowledgeStore().save_event(LanxangEvent("lanxang.proxmox.scan.completed", "proxmox", {"nodes": [
            {"name": "pve1", "status": "online", "cpu": 0.05 + k % 4 / 100, "mem": (16 + k % 3) * 2**30,
             "maxmem": 64 * 2**30, "disk": round((310 + hours / 24) * 2**30), "maxdisk": 960 * 2**30,
             "zfs": [{"name": "rpool", "health": "ONLINE", "size": 1800 * 10**9, "alloc": round((620 + hours / 6) * 10**9)}]}]},
            timestamp=tick))
    down = outage <= tick < outage + timedelta(minutes=20)
    UptimeStore().save({"Internet": (True, 14.0 + k % 5, ""),
                        **{c.name: (not (down and c.name == "Media"), 40.0 + k % 7, "timed out" if down and c.name == "Media" else "")
                           for c in settings.uptime.checks}}, tick)
    if tick == outage:                                             # finer results through the outage: 20 min down
        for minutes, ok in ((5, False), (10, False), (20, True)):
            UptimeStore().save({"Media": (ok, 40.0, "" if ok else "timed out")}, tick + timedelta(minutes=minutes))
    tick += timedelta(minutes=15)

# Three LAN scans ten minutes apart; the printer answered only the first, so it now shows as offline.
for i, minutes in enumerate((30, 20, 10)):
    inventory.record_run("lan", [s for s in lan if i == 0 or s.ip != "192.0.2.30"], now=now - timedelta(minutes=minutes))
inventory.record_run("proxmox", guests, now=now - timedelta(minutes=10))

# pve1 reports its ports over the Updates script (two onboard, a two-port card), so it gets a back panel.
UpdateStore().save("mini", "ssh", {"os": "Debian GNU/Linux 13", "package_manager": "apt", "pending": 0, "packages": [], "security": 0,
                                   "reboot_required": False, "auto_updates": "security", "cache_age_hours": 3, "now": True, "drives": True}, "", now)
UpdateStore().save("pve1", "ssh", {"ports": [
    {"name": name, "mac": mac("Dell", 11) if name == "eno1" else f"02:00:5e:00:53:{n:02x}", "perm_mac": None,
     "speed": 1000 if name == "eno1" else None, "up": name == "eno1", "bus": bus, "master": None, "master_mac": None}
    for n, (name, bus) in enumerate([("eno1", "0000:00:1f.6"), ("eno2", "0000:00:1f.7"),
                                     ("enp3s0f0", "0000:03:00.0"), ("enp3s0f1", "0000:03:00.1")], 0x40)]}, "", now)
run_scan(settings, WiringStore(), inventory.devices(), env={}, now=now - timedelta(minutes=5),
         fetch=lambda *a, **k: parse_unifi(UNIFI_DEVICES, UNIFI_CLIENTS))

for device in inventory.devices():                    # the owner named and typed what they recognise
    row = next((d for d in DEVICES if f"192.0.2.{d[0]}" == device["ip"]), None)
    if row and row[5] == "known":
        inventory.set_fields(device["id"], {"name": row[1], "kind": row[2], "state": "known"})
    elif device["sightings"][0]["source"] == "proxmox":
        inventory.set_fields(device["id"], {"state": "known"})

# What the map and a Proxmox scan would have saved.
environment = LanxangEnvironmentContext()
environment.update("topology", {
    "host": "homeserver",
    "docker": {"available": True, "networks": {"apps": [
        {"name": n, "status": "running", "health": "healthy", "public": [f"{n}.example.org"] if web else [], "ports": ports}
        for n, web, ports in (("reverse-proxy", False, [80, 443]), ("photos", True, []), ("media", True, []),
                              ("files", True, []), ("dns", False, [53]), ("home-automation", True, []),
                              ("backups", False, []), ("monitoring", True, []))]}},
    "proxmox": {"host": "192.0.2.11", "guests": [{"name": n, "status": s, "template": False} for _, n, s in GUESTS
                                                  if s == "running"]},
    "lan": [{"name": name, "address": f"192.0.2.{octet}", "reachable": octet != 30}
            for octet, name, _, _, _, _ in DEVICES[:13]]})
KnowledgeStore().save_environment(environment)
KnowledgeStore().save_event(LanxangEvent("lanxang.proxmox.scan.completed", "proxmox", {"nodes": [
    {"name": "pve1", "status": "online", "cpu": 0.07, "mem": 17 * 2**30, "maxmem": 64 * 2**30,
     "disk": 310 * 2**30, "maxdisk": 960 * 2**30,
     "zfs": [{"name": "rpool", "health": "ONLINE", "size": 1800 * 10**9, "alloc": 620 * 10**9},
             {"name": "tank", "health": "ONLINE", "size": 24000 * 10**9, "alloc": 15100 * 10**9, "drives": 6, "lost": 0, "lose": 2}],
     "disks": [{"dev": "/dev/nvme0n1", "type": "nvme", "model": "Example NVMe", "size": 2000 * 10**9, "serial": "DEMON1",
                "health": "PASSED", "life": 97, "temp": 44, "bad": 0, "pool": "rpool", "state": "ONLINE"}]
              + [{"dev": f"/dev/sd{c}", "type": "ssd", "model": "Example SSD", "size": 4000 * 10**9, "serial": f"DEMOSSD{i}",
                  "health": "PASSED", "life": 99 - 2 * i, "temp": 33 + i, "bad": 0, "pool": "tank", "state": "ONLINE"}
                 for i, c in enumerate("abcdef")]}]}))

posture = PostureStore()
posture.set_status("machine-drives", True, {"machines": {"mini": {"name": "mini", "at": now.isoformat(), "smart": True, "zfs": [], "disks": [
    {"dev": "/dev/nvme0n1", "type": "nvme", "model": "Example NVMe", "size": 1000 * 10**9, "serial": "DEMOMINI", "health": "PASSED",
     "life": 98, "temp": 41, "bad": 0, "full": 59}]}}}, now)
nas.run(settings, posture, now - timedelta(minutes=2), send=lambda text: None, get=lambda config: {
    "kind": "TrueNAS", "pools": [{"name": "tank", "health": "DEGRADED" if DEGRADED else "ONLINE",
                                  "size": 16 * 10**12, "alloc": 7 * 10**12}],
    "disks": [{"dev": f"sd{c}", "type": "hdd", "serial": f"DEMO{i}", "health": "PASSED", "temp": 34 + i}
              for i, c in enumerate("abcd")]})
ups.run(settings, posture, now - timedelta(minutes=1), send=lambda text: None, get=lambda *a: {"rack": {
    "ups.status": "OL", "battery.charge": "100", "battery.runtime": "2700", "ups.load": "21",
    "device.mfr": "APC", "device.model": "Back-UPS 1500"}})
# Services lanes: websecure routes count as internet (public connections to 443 right now), the tunnel route always
# does, and the route on an entrypoint whose port Lanxang can't tell (Internet view is off) lands in "Maybe".
posture.save_routes([{"name": n, "hosts": [f"{n}.example.org"], "entrypoints": [entry], "protection": protection}
                     for n, entry, protection in (("photos", "websecure", "public"), ("media", "websecure", "authelia"),
                                                  ("files", "websecure", "authelia"),
                                                  ("home-automation", "tunnel", "public"),
                                                  ("monitoring", "lan", "authelia"))],
                    now)

# The security posture collectors' last readings: tunnel up, VPN exit differs from home, a few bans, LAN fine.
for source, detail in (("tunnel", {"connections": 4}), ("gluetun", {"exit_ip": "198.51.100.7"}),
                       ("public_ip", {"ip": "203.0.113.20"}), ("crowdsec", {"active": 7}),
                       ("lan", {"issues": [], "offers": [{"server": "192.0.2.1"}]}),
                       ("inbound", {"public": 6, "private": 2}),
                       ("ports", {"forwards_source": "UniFi console", "upnp": False, "forwards": {"open": [
                           {"protocol": "tcp", "external": 443, "client": "192.0.2.10", "port": 443,
                            "description": "web"}], "known": []}})):
    posture.set_status(source, True, detail, now)
for hour in range(24, 0, -1):                          # a day of outbound traffic, busier in the evening
    load = 1 + (hour % 24 in range(2, 8)) * 3
    posture.record_flows([{"source": src, "band": band, "dest_ip": f"198.51.100.{n}", "dest_port": 443,
                           "proto": "tcp", "asn": 64500 + n, "org": "Example Net", "cc": "US",
                           "bytes_out": load * size // 4, "bytes_in": load * size, "new_conn": True}
                          for n, (src, band, size) in enumerate((("homeserver", "direct", 40 * 10**6),
                                                                 ("media", "vpn", 90 * 10**6)))],
                         now - timedelta(hours=hour), track_seen=False)
for minutes, event_type, payload in ((300, "lanxang.proxmox.changes_detected", {"changes": [
                                         {"type": "guest_status_changed", "vmid": 120, "name": "test-vm",
                                          "from": "running", "to": "stopped"}]}),
                                     (90, "lanxang.monitoring.changes_detected", {"changes": [
                                         {"type": "container_metric_crossed", "container": "photos",
                                          "metric": "memory"}]}),
                                     (40, "lanxang.devices.updated", {"name": "kitchen-speaker"})):
    KnowledgeStore().save_event(LanxangEvent(event_type, "demo", payload))

printer = next(d for d in inventory.devices() if d["ip"] == "192.0.2.30")
AlertStore().sync("devices", [{"key": "offline:printer", "title": "Printer is offline", "level": "problem",
                               "detail": "not seen on the network for 20 minutes", "href": f"/devices/{printer['id']}",
                               "device_id": printer["id"]}], now - timedelta(minutes=20))
speaker = next(d for d in inventory.devices() if d["name"] == "kitchen-speaker")
AlertStore().sync("devices-watch", [{"key": "quiet:kitchen-speaker", "title": "kitchen-speaker went quiet",
                                     "level": "watch", "detail": "not seen on the network for 2 hours",
                                     "href": f"/devices/{speaker['id']}", "device_id": speaker["id"]}],
                  now - timedelta(hours=2))
quiet = next(a for a in AlertStore().listing(now)["watch"] if a["key"] == "devices-watch:quiet:kitchen-speaker")
AlertStore().expect(quiet["id"], "Unplugged at night to save power", 30, now - timedelta(days=3))

uptime = UptimeStore()
for minute in range(60, 0, -1):
    uptime.save({"Internet": (True, 14.0 + minute % 5, ""), **{c.name: (True, 40.0 + minute % 7, "")
                                                               for c in settings.uptime.checks}},
                now - timedelta(minutes=minute))

print(f"{len(inventory.devices())} devices in {DIR / 'inventory' / 'lanxang.db'}")
