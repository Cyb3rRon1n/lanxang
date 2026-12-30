from lanxang.web.hosts_page import (build_history, handle_expected, load_expected, look_at, machine_rows,
                                   render_hosts_summary)
from lanxang.web.render import render_overview_page


HOSTS = {"rows": [{"name": "homeserver", "cpu": 20, "mem": 50, "disk": 40, "detail": "", "problems": []}]}
STORAGE = {"rows": []}
TOPOLOGY = {"docker": {"networks": {"web": [{"name": "app", "status": "running"}],
                                    "db": [{"name": "app", "status": "running"}]}},       # one container, two networks
            "proxmox": {"guests": [{"name": "vm1", "status": "running"}]},
            "lan": [{"name": "nas", "reachable": True}, {"name": "tv", "reachable": False}]}
HISTORY = {"homeserver": {"cpu": [10, 20, 30], "mem": [40, 41, 42], "disk": [50, 50, 51]}}


def test_overview_host_trend_lines():

    html = render_hosts_summary(HOSTS, STORAGE, TOPOLOGY, HISTORY)
    box = html.split('<section class="hbox')[1]
    assert box.count("<polyline") == 3
    assert "<title>homeserver CPU" in box

    assert "<polyline" not in render_hosts_summary(HOSTS, STORAGE, TOPOLOGY)
    assert "<polyline" not in render_hosts_summary(HOSTS, STORAGE, TOPOLOGY, {"other": HISTORY["homeserver"]})


def test_containers_and_guests_are_folded_and_counted_once():

    html = render_hosts_summary(HOSTS, STORAGE, TOPOLOGY)
    assert '<details class="fold" id="containers"><summary>1 container running' in html       # on two networks: one
    assert '<details class="fold" id="guests"><summary>1 guest running' in html and "All good." in html
    assert 'id="guests"' not in render_hosts_summary(HOSTS, STORAGE, {**TOPOLOGY, "proxmox": {}})

    page = render_overview_page({"system": {"os": "Linux"}}, None, html)
    assert '<details class="raw"><summary>Raw snapshot</summary>' in page


def _c(name, status="running", **more):
    return {"name": name, "status": status, **more}


def test_what_needs_a_look_comes_first():

    topology = {"host": "attic", "docker": {"networks": {"stack_default": [
        _c("ok"), _c("sick", health="unhealthy"), _c("crashed", "exited", exit_code=1), _c("parked", "exited", exit_code=0),
        _c("wanted", "exited", exit_code=0), _c("game", "exited", exit_code=0, on_demand=True), _c("quiet", "exited", exit_code=2)]}}}
    hosts = {"rows": [{"name": "attic", "cpu": 1, "mem": 1, "disk": 1, "detail": "", "problems":
             ["sick unhealthy", "crashed stopped (exit code 1)", "quiet stopped (exit code 2)", "media is 93% full", "cpu at 99\u00b0C"]}]}
    storage = {"rows": [{"name": "media", "full": 93, "detail": "93% of 1 TB", "warn": True},
                        {"name": "nas tank", "full": 88, "detail": "ONLINE", "warn": False},
                        {"name": "small", "full": 84, "detail": "84%", "warn": False},
                        {"name": "nas disks", "detail": "1 needs a look", "warn": True, "summary": True}]}
    updates = [{"host": "desk", "payload": {"reboot_required": True}, "state": {}},
               {"host": "lab", "payload": {"security": 2}, "state": {}},
               {"host": "gone", "payload": {}, "state": {"unreachable": True}},
               {"host": "fine", "payload": {"pending": 3}, "state": {}}]
    found = [title for title, _, _ in look_at(hosts, storage, topology, updates, ["web", "old"], {"wanted"},
                                              {"uptime:down:old", "host:container:quiet"}.__contains__)]
    assert found == ["sick unhealthy", "crashed stopped (exit code 1)", "media", "cpu at 99\u00b0C", "web isn't answering",
                     "parked is stopped", "nas tank is 88% full", "desk needs a restart",
                     "lab has 2 security updates waiting", "gone: updates can't be checked"]
    html = render_hosts_summary(hosts, storage, topology, updates=updates, expected={"wanted"})
    assert 'data-expected="parked">This is expected' in html and 'data-expected="crashed"' not in html
    assert "wanted is stopped on purpose" in html and 'data-expected="wanted" data-forget' in html
    assert html.index("to look at") < html.index('class="mgrid"') < html.index('id="containers"')


def test_machines_known_from_their_checks_get_a_card():

    from lanxang.config.models import LanxangConfig

    settings = LanxangConfig(**{
        "updates": {"enabled": True, "hosts": [{"name": "attic", "host": "192.0.2.1"}, {"name": "lab", "host": "192.0.2.2"},
                                               {"name": "desk", "host": "192.0.2.3"}]},
        "uptime": {"checks": [{"name": "Wiki", "target": "http://192.0.2.2:80/x"}, {"name": "lab ssh", "target": "lab.lan:22"},
                              {"name": "Other", "target": "192.0.2.20:80"}, {"name": "lab new", "target": "192.0.2.2:1"}]}})
    down = {"Wiki": False, "lab ssh": True, "Other": True}
    rows = machine_rows(settings, lambda c: down.get(c.name), ["Attic"])
    assert [(r["name"], r["detail"], r["problems"]) for r in rows] == [("lab", "1 of 2 services answering", ["lab ssh"])]
    html = render_hosts_summary({"rows": []}, STORAGE, None, machines=rows)
    assert "lab</h2>" in html and "1 of 2 services answering" in html


def test_marking_a_stopped_container_as_expected(isolated_cwd):

    topology = {"docker": {"networks": {"n": [_c("vault", "exited", exit_code=0)]}}}
    for bad in (None, {}, {"name": "vault"}, {"name": 1, "expected": True}, {"name": "vault", "expected": 1},
                {"name": "other", "expected": True}):
        assert handle_expected(bad, topology)[0] == 400
    assert load_expected() == set()
    assert handle_expected({"name": "vault", "expected": True}, topology)[0] == 200 and load_expected() == {"vault"}
    assert handle_expected({"name": "vault", "expected": False}, None)[0] == 200 and load_expected() == set()


def test_drives_picture_replaces_its_storage_rows():

    storage = {"rows": [{"name": "nas tank", "full": 88, "server": "nas", "detail": "ONLINE", "warn": False},
                        {"name": "media", "full": 10, "detail": "10% of 1 TB", "warn": False}]}
    html = render_hosts_summary(HOSTS, storage, None, drives='<section class="dv" id="drives-nas"></section>')
    assert "Other storage" in html and "<span>nas tank</span>" not in html and "<span>media</span>" in html
    assert 'href="#drives-nas">See its drives' in html
    assert "<h2>Storage</h2>" in render_hosts_summary(HOSTS, storage, None)


def test_build_history_maps_host_and_proxmox_node():

    samples = [(None, {"cpu": 1, "mem": 2, "disk": 3}), (None, {"cpu": 4, "mem": None, "disk": 6})]
    scans = [(None, {"nodes": [{"name": "pve", "cpu": 0.25, "mem": 50, "maxmem": 100, "disk": 1, "maxdisk": 4}]}),
             (None, {"nodes": [{"name": "pve", "status": "offline"}]}),
             (None, {"nodes": [{"name": "pve", "mem": 50, "maxmem": 100, "disk": 1, "maxdisk": 4}]})]   # no cpu read
    history = build_history(samples, scans, "homeserver", {"pve": "nas"})
    assert history["homeserver"] == {"cpu": [1, 4], "mem": [2, None], "disk": [3, 6]}
    assert history["nas"]["cpu"] == [25.0, None] and history["nas"]["mem"] == [50.0, 50.0]
    assert build_history([], [], "x", {}) == {}
