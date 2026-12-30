import json
import urllib.error
import urllib.request
from datetime import datetime

from lanxang.web.cabling_map import _ends, arrange, drawing, key, tree
from lanxang.web.cabling_page import _boxes, _layout, cabling_csv, render_cabling_page
from lanxang.wiring.build import build_wiring
from lanxang.wiring.unifi import parse_unifi
from tests.test_web_server import running_server  # noqa: F401  (fixture)
from tests.test_wiring_build import CABLING, CLIENTS, DEVICES, INVENTORY, SWITCH


def _latest(name_override=None):
    switch = dict(SWITCH, name=name_override) if name_override else SWITCH
    snapshot = build_wiring([switch], parse_unifi(DEVICES, CLIENTS), INVENTORY, CABLING)
    return {"taken_at": datetime(2026, 1, 1, 12, 0), "snapshot": snapshot,
            "raw": {"switches": {switch["name"]: switch}, "unifi": parse_unifi(DEVICES, CLIENTS)},
            "sources": {switch["name"]: {"ok": True, "error": "", "stale": False, "note": "weak privacy (DES)"},
                        "unifi": {"ok": False, "error": "UniFi unreachable: timed out", "stale": True, "note": ""}}}


def test_disabled_and_empty_states():
    assert "cabling.example.yaml" in render_cabling_page(None, [], False)
    page = render_cabling_page(None, [], True)
    assert "No wiring scan yet" in page and 'id="wiring-refresh"' in page


def test_page_with_snapshot():
    page = render_cabling_page(_latest(), [{"type": "moved", "text": "nas moved: core-switch gi5 → core-switch gi7"}],
                               True, now=datetime(2026, 1, 1, 12, 30))
    assert 'id="wiring-data"' in page and '/static/elk.bundled.js' in page
    assert "PP1-05" in page and "Rack - nas" in page and "30 min ago" in page
    assert "gi5 · 1G · nas" in page                                  # faceplate tooltip
    assert "2 links between gateway and core-switch" in page          # warning
    assert "nas moved" in page and "chip stale" in page and "weak privacy (DES)" in page


def test_map_legend_counts_each_type_group_and_boxes_carry_their_style():
    page = render_cabling_page(_latest(), [], True, now=datetime(2026, 1, 1, 12, 30))
    legend = page.split('class="type-legend"', 1)[1].split("</div>", 1)[0]
    assert 'data-group="network"' in legend and "Network gear" in legend and 'aria-pressed="false"' in legend
    assert "var(--t-net)" in legend
    data = json.loads(page.split('id="wiring-data">', 1)[1].split("</script>", 1)[0])["map"]
    gateway = next(n for n in data["nodes"] if n["name"] == "gateway")
    assert gateway["color"] == "var(--t-net)" and "<" in gateway["icon"]     # icon = SVG path markup for the box


def test_script_breakout_is_escaped():
    page = render_cabling_page(_latest("</script><b>x"), [], True, now=datetime(2026, 1, 1, 13))
    data = page.split('id="wiring-data">', 1)[1].split("</script>", 1)[0]
    assert "\\u003c/script>" in data and "<" not in data and "<b>x" not in page
    json.loads(data)


def test_csv_header_and_formula_guard():
    latest = _latest()
    latest["snapshot"]["links"][0]["label"] = "=cmd()"
    text = cabling_csv(latest["snapshot"])
    assert text.splitlines()[0] == "switch,port,device,device_port,speed,up,via,patch,label"
    assert "'=cmd()" in text


def test_routes(running_server):  # noqa: F811
    with urllib.request.urlopen(running_server + "/cabling", timeout=5) as response:
        assert response.status == 200 and "Cabling" in response.read().decode()

    with urllib.request.urlopen(running_server + "/static/elk.bundled.js", timeout=5) as response:
        assert response.status == 200

    request = urllib.request.Request(running_server + "/api/wiring/refresh", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"})
    try:
        urllib.request.urlopen(request, timeout=5)
        assert False, "expected 400"
    except urllib.error.HTTPError as error:
        assert error.code == 400 and "not enabled" in error.read().decode()

    cross = urllib.request.Request(running_server + "/api/wiring/refresh", data=b"{}", method="POST",
                                   headers={"Content-Type": "application/json", "Origin": "http://evil.example"})
    try:
        urllib.request.urlopen(cross, timeout=5)
        assert False, "expected 403"
    except urllib.error.HTTPError as error:
        assert error.code == 403


def _face(latest, node_id, panels=None, layouts=None):
    name, ports, back = next(box[1:] for box in _boxes(latest["snapshot"], latest["raw"], layouts) if box[0] == node_id)
    return _layout(name, ports, back, panels or {})


def test_panels_sit_like_the_real_front():
    page = render_cabling_page(_latest(), [], True, now=datetime(2026, 1, 1, 13))
    face = _face(_latest(), "s:core-switch")
    assert face["rows"] == 1 and [p["name"] for p in face["ports"]] == ["gi1", "gi2", "gi5", "gi6"]
    assert 'style="left:calc(0 * var(--pw));top:calc(0 * var(--ph))"' in page


def test_cable_health_on_faceplate_and_list():
    latest = _latest()
    assert "Cable health" not in render_cabling_page(latest, [], True)       # scan from before cable health
    latest["snapshot"]["health"] = [
        {"device": "core-switch", "port": "gi5", "kind": "crc", "level": "bad",
         "reason": "Likely bad cable or jack", "detail": "520 CRC errors since the last scan (0.52% of packets)"},
        {"device": "core-switch", "port": "gi6", "kind": "speed", "level": "watch",
         "reason": "Speed dropped", "detail": "links at 100 Mbit/s, ran at 1 Gbit/s before"}]
    page = render_cabling_page(latest, [], True, now=datetime(2026, 1, 1, 13))
    assert 'class="port h-bad ' in page and 'class="port h-watch ' in page
    assert "Likely bad cable or jack: 520 CRC errors" in page
    assert page.index("Problem</span><b>core-switch gi5") < page.index("Watch</span><b>core-switch gi6")
    latest["snapshot"]["health"] = []
    assert "every connected port is clean" in render_cabling_page(latest, [], True)


def test_front_panels_first_with_port_detail_and_map_toggle(tmp_path):
    import html as html_lib
    import re
    import shutil
    import subprocess

    latest = _latest()
    latest["snapshot"]["health"] = [{"device": "core-switch", "port": "gi5", "kind": "crc", "level": "bad",
                                     "reason": "Likely bad cable or jack", "detail": "520 CRC errors"}]
    page = render_cabling_page(latest, [], True, now=datetime(2026, 1, 1, 13))
    assert ".pd dd" not in re.sub(r"<style>.*?</style>", "", page, flags=re.S)     # styles stay inside <style>
    assert page.index('id="faceplates"') < page.index('id="diagram"')
    assert 'data-view="faceplates" aria-pressed="true"' in page and 'id="port-detail"' in page
    assert "3 to check" in page and "<details open" in page and 'data-box="core-switch"' in page
    cell = re.search(r'data-detail="([^"]*)"[^>]*title="gi5 ', page)
    pairs = json.loads(html_lib.unescape(cell.group(1)))
    assert pairs[0] == ["Port", "Port 5 → nas"] and ["Status", "1G"] in pairs
    assert ["Problem", "Likely bad cable or jack: 520 CRC errors"] in pairs
    if shutil.which("node"):
        for i, script in enumerate(re.findall(r"<script>(.*?)</script>", page, re.S)):
            path = tmp_path / f"cabling{i}.js"
            path.write_text(script)
            result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
            assert result.returncode == 0, result.stderr[:300]


def test_csv_names_the_server_port():
    ports = [{"name": "eno2", "mac": "00:00:5e:00:53:01", "perm_mac": None, "speed": 1000, "up": True, "bus": None,
              "master": None, "master_mac": None}]
    switch = dict(SWITCH, fdb=[{"port": "gi5", "mac": "00:00:5e:00:53:01", "vlan": 1}])
    snapshot = build_wiring([switch], None, INVENTORY, CABLING, servers={"upd:pve1": {"name": "pve1", "host": "", "ports": ports}})
    row = next(line for line in cabling_csv(snapshot).splitlines() if "pve1" in line)
    assert "eno2" in row


def _server_port(name, mac, up=True):
    return {"name": name, "mac": mac, "perm_mac": None, "speed": 1000 if up else None, "up": up, "bus": None,
            "master": None, "master_mac": None}


def _with_server(name="pve1", mac="00:00:5e:00:53:01"):
    servers = {f"upd:{name}": {"name": name, "host": "", "ports": [_server_port("eno1", mac),
                                                                  _server_port("eno2", "00:00:5e:00:53:99", up=False)]}}
    switch = dict(SWITCH, fdb=[{"port": "gi5", "mac": "00:00:5e:00:53:01", "vlan": 1}])
    latest = _latest()
    latest["snapshot"] = build_wiring([switch], None, INVENTORY, CABLING, servers=servers)
    latest["raw"] = {"switches": {"core-switch": switch}, "unifi": None, "servers": servers}
    return latest


def _panel(page, node_id):
    return page.split(f'id="fp-{node_id}"', 1)[1].split("</details>", 1)[0]


def test_server_gets_a_back_panel():
    page = render_cabling_page(_with_server(), [], True, now=datetime(2026, 1, 1, 13))
    assert '<details open id="fp-srv:upd:pve1"' in page
    panel = _panel(page, "srv:upd:pve1")
    assert "back panel" in panel and "1/2 ports up" in panel
    assert "<b>eno1</b>" in panel and "core-switch gi5" in panel and "1G" in panel
    assert [p["name"] for p in _face(_with_server(), "srv:upd:pve1")["ports"]] == ["eno1", "eno2"]
    assert "1 switch ·" in page


def test_unattached_panel_starts_folded():
    page = render_cabling_page(_with_server("desk", "00:00:5e:00:53:77"), [], True, now=datetime(2026, 1, 1, 13))
    assert '<details id="fp-srv:upd:desk"' in page and '<details open id="fp-s:core-switch"' in page


def test_yaml_faceplate_wins_over_saved_layout():
    saved = {"upd:pve1": {"name": "pve1", "rows": [["eno1"], ["eno2"]], "extras": {}}}
    face = _face(_with_server(), "srv:upd:pve1", {"pve1": [["eno2", "eno1"]]}, saved)
    assert face["rows"] == 1 and [p["name"] for p in face["ports"]] == ["eno2", "eno1"]
    assert _face(_with_server(), "srv:upd:pve1", layouts=saved)["rows"] == 2


def test_unseen_port_is_marked():
    saved = {"upd:pve1": {"name": "pve1", "rows": [["eno1", "eno2", "eno9"]], "extras": {}},
             "box:attic-nas": {"name": "attic-nas", "rows": [["extra:mgmt"]],
                               "extras": {"mgmt": {"label": "IPMI", "device_id": ""}}}}
    page = render_cabling_page(_with_server(), [], True, now=datetime(2026, 1, 1, 13), layouts=saved)
    panel = _panel(page, "srv:upd:pve1")
    assert panel.count(" unseen ") == 1 and 'title="eno9 · not seen' in panel
    assert '<details id="fp-srv:box:attic-nas"' in page and "<b>IPMI</b>" in _panel(page, "srv:box:attic-nas")


def _data(page):
    return json.loads(page.split('id="wiring-data">', 1)[1].split("</script>", 1)[0])


def test_edit_buttons_and_new_box_render():
    saved = {"upd:pve1": {"name": "pve1", "rows": [["eno2"]], "extras": {}}}
    page = render_cabling_page(_with_server(), [], True, now=datetime(2026, 1, 1, 13), layouts=saved)
    assert 'data-edit="srv:upd:pve1"' in _panel(page, "srv:upd:pve1") and 'id="new-box"' in page
    assert 'data-edit="s:core-switch"' not in page
    assert ">Panels</button>" in page and "Front panels" not in page
    back = _data(page)["backs"]["srv:upd:pve1"]
    assert back["box"] == "upd:pve1" and back["saved"] and back["rows"] == [["eno2", "eno1"]]   # eno1 joins late


def test_editor_hidden_when_yaml_wins():
    page = render_cabling_page(_with_server(), [], True, now=datetime(2026, 1, 1, 13), faceplates={"pve1": [["eno1"]]})
    assert "data-edit=" not in page and "srv:upd:pve1" not in _data(page)["backs"]
    assert "set in cabling.yaml" in _panel(page, "srv:upd:pve1")


def test_old_layout_offered_after_rename():
    saved = {"upd:old-pve": {"name": "old-pve", "rows": [["eno2", "eno1"]], "extras": {}}}
    data = _data(render_cabling_page(_with_server(), [], True, now=datetime(2026, 1, 1, 13), layouts=saved))
    assert data["old_layouts"] == saved and not data["backs"]["srv:upd:pve1"]["saved"]
    data = _data(render_cabling_page(_with_server("old-pve"), [], True, now=datetime(2026, 1, 1, 13), layouts=saved))
    assert data["old_layouts"] == {}                               # claimed again: nothing to offer


def test_device_list_in_page_json():
    devices = [{"id": 7, "name": "nas", "sightings": [{"mac": "aa:bb:cc:00:00:07"}]}, {"id": 3, "name": None,
               "sightings": [{"ip": "192.0.2.9", "hostname": None}]}]
    page = render_cabling_page(_with_server(), [], True, now=datetime(2026, 1, 1, 13), devices=devices)
    assert _data(page)["devices"] == [{"id": "3", "name": "192.0.2.9"}, {"id": "7", "name": "nas"}]
    assert "aa:bb:cc:00:00:07" not in page


def test_hand_port_named_like_a_reported_port_gets_no_cable():
    saved = {"upd:pve1": {"name": "pve1", "rows": [["eno1", "extra:x"]],
                          "extras": {"x": {"label": "eno1", "device_id": ""}}}}
    panel = _panel(render_cabling_page(_with_server(), [], True, now=datetime(2026, 1, 1, 13), layouts=saved),
                   "srv:upd:pve1")
    assert panel.count("<small>core-switch gi5</small>") == 1


def test_page_json_escapes_every_angle_bracket():
    devices = [{"id": 7, "name": "<!--<script>", "sightings": []}]
    page = render_cabling_page(_with_server(), [], True, now=datetime(2026, 1, 1, 13), devices=devices)
    script = page.split('id="wiring-data">', 1)[1].split("</script>", 1)[0]
    assert "<" not in script and _data(page)["devices"][0]["name"] == "<!--<script>"


def test_deleted_box_left_in_the_last_scan_is_not_drawn():
    latest = _with_server()
    latest["raw"]["servers"] = {**latest["raw"]["servers"], "box:gone": {"name": "gone", "host": "", "ports": []}}
    page = render_cabling_page(latest, [], True, now=datetime(2026, 1, 1, 13), layouts={})
    assert "srv:box:gone" not in page


def test_map_has_zoom_controls():
    page = render_cabling_page(_latest(), [], True, now=datetime(2026, 1, 1, 13))
    frame = page.split('<div class="frame"', 1)[1].split("<svg", 1)[0]
    assert 'tabindex="0"' in frame and 'role="group" aria-label="Map zoom"' in frame
    for zoom, label in (("in", "Zoom in"), ("out", "Zoom out"), ("fit", "Fit the whole map"),
                        ("actual", "Actual size, 100%"), ("full", "Full screen")):
        assert f'data-zoom="{zoom}" aria-label="{label}"' in frame
    assert 'aria-label="Full screen" hidden>' in frame           # shown only where the Fullscreen API exists


def _net():
    """internet - router - switch (one cable and a spare) - a server on two cables, a camera, a dead printer; an
    access point with another one joined over Wi-Fi."""

    def node(node_id, kind, **extra):
        return {"id": node_id, "name": node_id, "kind": kind, "ip": "", "mac": "", "device_id": None, "behind": [],
                "model": "", "type": None, "group": "other", **extra}

    def link(a, port, b, speed=1000, up=True, **extra):
        return {"id": f"{a}{port}", "a": a, "a_port": port, "b": b, "b_port": "", "speed": speed, "up": up, "via": "snmp",
                "patch": "", "label": "", "color": "", **extra}

    return {"nodes": [node("wan", "wan"), node("router", "gateway"), node("switch", "switch"),
                      node("pve1", "server", type="Server", behind=["vm1", "vm2"], device_id=4), node("cam", "host"),
                      node("printer", "host"), node("ap", "ap", wifi=5)],
            "links": [link("wan", "", "router", 2500, bps=26e6), link("router", "1", "switch"),
                      link("router", "2", "switch", standby=True), link("switch", "1", "pve1", bps=5e6, load=0.9),
                      link("switch", "2", "pve1"), link("switch", "3", "cam", 100), link("switch", "4", "printer", 0, up=False),
                      link("router", "3", "ap", 2500)],
            "poe": [{"device": "switch", "port": "3", "delivering": True}],
            "wireless": [{"id": "mesh", "name": "mesh", "ip": "192.0.2.8", "mac": "", "parent": "ap", "wifi": 1}]}


def test_map_says_little_in_simple_and_all_in_detailed():
    drawn = drawing(_net(), {"switch": (4, 8)})
    lines = {(c["a"], c["b"]): c for c in drawn["cables"]}
    assert drawn["usual"] == 1000 and len(lines) == 7                       # parallel cables are one line
    says = {pair: (c["short"], c["text"]) for pair, c in lines.items()}
    assert says[("router", "switch")] == ("", "1G + spare") and lines[("router", "switch")]["spare"]
    assert says[("switch", "pve1")] == ("", "2 × 1G") and lines[("switch", "pve1")]["load"] == 0.9
    assert says[("switch", "cam")] == ("100M", "100M") and says[("switch", "printer")] == ("down", "down")
    assert lines[("switch", "printer")]["down"] and lines[("ap", "mesh")]["wireless"]
    boxes = {n["id"]: n for n in drawn["nodes"]}
    assert boxes["switch"]["says"] == "Device · 4 of 8 ports in use" and boxes["wan"]["says"] == "26 Mb/s now"
    assert boxes["pve1"]["says"] == "Server · 2 inside" and boxes["cam"]["says"] == "Device · PoE"
    assert boxes["ap"]["says"] == "Wi-Fi · 5 devices" and boxes["mesh"]["says"] == "Wi-Fi · 1 device"
    assert boxes["ap"]["count"] == 5 and "switch 1, 1G, 5 Mb/s now" in boxes["pve1"]["facts"]
    assert "joined over Wi-Fi to ap" in boxes["mesh"]["facts"]
    text = key(drawn)
    assert "Cables are 1G unless marked." in text and "Dotted = spare" in text and "Red dashes = down." in text


def test_phone_list_has_every_box_once_even_in_a_loop():
    net = _net()
    net["links"].append({**net["links"][1], "id": "back", "a": "switch", "b": "router"})
    html = tree(drawing(net))
    assert all(html.count(f'data-node="{n}"') == 1 for n in ("wan", "router", "switch", "pve1", "cam", "printer", "ap", "mesh"))
    ring = {**net, "nodes": net["nodes"][1:3], "links": [net["links"][1], net["links"][-1]], "wireless": []}
    assert tree(drawing(ring)).count("data-node=") == 2                     # nothing at the top: still listed
    net["nodes"][3]["name"] = "<b>x"
    assert "<b>x" not in tree(drawing(net))


def test_map_opens_simple_with_a_switch_and_draws_old_scans():
    latest = _latest()
    latest["snapshot"].pop("wireless")                                      # a scan from before 2.5.0
    page = render_cabling_page(latest, [], True, now=datetime(2026, 1, 1, 13))
    assert 'data-look="simple" hidden' in page and 'data-look="detailed" aria-pressed="false">Detailed' in page and 'data-look="ports"' in page
    assert 'class="map-tree"' in page


def test_diagram_gets_physical_faces():
    page = render_cabling_page(_latest(), [], True, now=datetime(2026, 1, 1, 13))
    data = json.loads(page.split('id="wiring-data">', 1)[1].split("</script>", 1)[0])
    face = data["faces"]["s:core-switch"]
    assert face["rows"] == 1 and [p["name"] for p in face["ports"]] == ["gi1", "gi2", "gi5", "gi6"]
    assert 'style="left:calc(0 * var(--pw));top:calc(0 * var(--ph))"' in page


def test_server_port_squares_get_distinct_labels():
    from lanxang.wiring.faceplate import short_labels

    assert short_labels(["enp5s0", "enp6s0"]) == {"enp5s0": "5s0", "enp6s0": "6s0"}
    assert short_labels(["enp3s0f0", "enp3s0f1"]) == {"enp3s0f0": "0", "enp3s0f1": "1"}
    labels = short_labels(["enp5s0f0", "enp5s0f1", "enp6s0f0"])
    assert len(set(labels.values())) == 3
    assert short_labels(["eno1", "eno2", "enp3s0f0", "enp3s0f1"]) == {"eno1": "1", "eno2": "2", "enp3s0f0": "0f0",
                                                                  "enp3s0f1": "0f1"}
    assert len(set(short_labels(["a1", "b1", "ab", "abab"]).values())) == 4
    assert short_labels(["eno1"]) == {"eno1": "1"} and short_labels([]) == {}
    servers = {"upd:pve1": {"name": "pve1", "host": "", "ports": [_server_port("enp5s0", "00:00:5e:00:53:05"),
                                                                 _server_port("enp6s0", "00:00:5e:00:53:06")]}}
    latest = _latest()
    latest["snapshot"] = build_wiring([SWITCH], None, INVENTORY, CABLING, servers=servers)
    latest["raw"] = {"switches": {"core-switch": SWITCH}, "unifi": None, "servers": servers}
    face = _data(render_cabling_page(latest, [], True, now=datetime(2026, 1, 1, 13)))["faces"]["srv:upd:pve1"]
    assert [(p["name"], p["label"]) for p in face["ports"]] == [("enp5s0", "5s0"), ("enp6s0", "6s0")]


def test_ports_look_names_both_ends_of_every_cable():

    net = _net()
    drawn = drawing(net)
    assert sum(not x["wireless"] for x in drawn["links"]) == len(net["links"])       # every real cable, none merged
    first = net["links"][0]
    line = next(x for x in drawn["links"] if x["b"] == first["b"])
    assert (line["a_port"], line["b_port"]) == (first["a_port"], first["b_port"])
    node = next(n for n in drawn["nodes"] if n["id"] == first["b"])
    assert all(end in tree(drawn) for end in node["ends"]) and node["ends"][0] == line["text"]
    base = {"a_port": "Port 4", "b_port": "eno1", "up": True, "speed": 1000}
    assert _ends(base) == "Port 4 \u21c4 eno1 \u00b7 1G"
    assert _ends({**base, "b_port": "", "up": False, "patch": "A-03"}) == "Port 4 \u00b7 down \u00b7 A-03"
    assert _ends({**base, "standby": True, "lag": "po1"}) == "Port 4 \u21c4 eno1 \u00b7 1G standby \u00b7 po1"


def test_boxes_have_one_order_for_every_look():
    """By port, a box with many behind it last; a loop or a cable to nowhere doesn't break it."""

    def link(a, b, port=""):
        return {"a": a, "b": b, "a_port": port}
    links = [link("router", "core", "1"), link("router", "camera", "4"), link("router", "ap", "3"), link("core", "nas", "9"),
             link("core", "pc", "2"), link("core", "tv", "1"), link("core", "mystery", "?"), link("core", "nas", "3"),
             link("ap", "mesh"), link("mesh", "ap"), link("core", "gone", "1")]
    drawn = {"nodes": [{"id": i} for i in ("mesh", "core", "nas", "pc", "tv", "mystery", "camera", "ap", "router", "lonely")],
             "links": links, "cables": list(reversed(links))}
    ports = {"ports": [{"name": str(n), "x": (n - 1) // 2, "row": (n - 1) % 2} for n in range(1, 11)]}
    found = arrange(drawn, {"router": ports, "core": ports})
    assert [n["id"] for n in found["nodes"]] == ["router", "ap", "mesh", "camera", "core", "tv", "pc", "nas", "mystery", "lonely"]
    assert [c["b"] for c in found["cables"] if c["a"] == "router"] == ["ap", "camera", "core"]
