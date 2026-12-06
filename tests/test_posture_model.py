import time
from datetime import datetime, timedelta

import lanxang.posture.model as model_module
from lanxang.posture.model import _reverse_dns, build_posture, node_details
from lanxang.posture.store import PostureStore


NOW = datetime(2026, 10, 8, 13, 42, 0)


def seed(store):
    d = lambda **o: {**{"source": "sonarr", "band": "direct", "dest_ip": "203.0.113.75", "dest_port": 443,
                       "proto": "tcp", "asn": 64500, "org": "EXAMPLE-NET", "cc": "US", "bytes_out": 5000,
                       "bytes_in": 120000, "new_conn": True}, **o}
    store.record_flows([d(), d(source="jellyfin", dest_ip="198.51.100.10", asn=64501, org="EXAMPLE-CDN",
                            bytes_in=10, bytes_out=900000),
                        d(source="gluetun", band="vpn", dest_ip="198.51.100.44", asn=64502, org="EXAMPLE-VPN",
                          bytes_out=800000, bytes_in=9000000)], NOW - timedelta(minutes=10))
    # First-day baseline: posture_seen's earliest rows are the learning window, never "new".
    store.record_flows([d(source="prowlarr", dest_ip="198.51.100.99", asn=64503, org="EXAMPLE-OLD")],
                       NOW - timedelta(days=3))
    store.mark_known("jellyfin", "AS64501")
    store.set_status("tunnel", True, {"connections": 4}, NOW)
    store.set_status("gluetun", True, {"exit_ip": "198.51.100.9", "country": "NL"}, NOW)
    store.set_status("public_ip", True, {"ip": "192.0.2.10"}, NOW)
    store.set_status("crowdsec", True, {"active": 37}, NOW)
    store.set_status("conntrack", True, {"flows": 330}, NOW)
    store.save_routes([
        {"name": "lanxang", "hosts": ["lanxang.example.test"], "entrypoints": ["tunnel"], "protection": "authelia", "provider": "docker"},
        {"name": "jellyfin", "hosts": ["jellyfin.example.test"], "entrypoints": ["tunnel"], "protection": "public", "provider": "docker"},
    ], NOW)


def strip(result):
    return {item["key"]: item for item in result["strip"]}


def test_strip_states(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    s = strip(build_posture(store, NOW))
    assert (s["ingress"]["state"], s["ingress"]["value"]) == ("ok", "Tunnel up")
    assert (s["vpn"]["state"], s["vpn"]["value"]) == ("ok", "Verified")
    assert (s["exposure"]["value"], s["exposure"]["detail"]) == ("2 public routes", "1 without a login in front")
    assert s["blocked"]["value"] == "37"
    assert (s["new"]["state"], s["new"]["value"]) == ("review", "2")   # sonarr + gluetun; jellyfin marked known


def test_vpn_leak_and_unknown(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    store.set_status("gluetun", True, {"exit_ip": "192.0.2.10", "country": "US"}, NOW)
    assert strip(build_posture(store, NOW))["vpn"]["state"] == "warn"
    store.set_status("gluetun", False, {"error": "timeout"}, NOW)
    assert strip(build_posture(store, NOW))["vpn"]["state"] == "unknown"


def test_nodes_edges_and_bands(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    result = build_posture(store, NOW)
    ids = {n["id"] for n in result["nodes"]}
    assert {"in:internet", "in:tunnel", "in:traefik", "src:sonarr", "src:jellyfin", "out:router",
            "dst:AS64500", "dst:AS64501", "vpn:gluetun", "vpn:exit"} <= ids
    assert "src:gluetun" not in ids
    new_edge = next(e for e in result["edges"] if e["target"] == "dst:AS64500")
    assert new_edge["state"] == "review" and new_edge["bytes"] == 125000
    assert next(e for e in result["edges"] if e["target"] == "dst:AS64501")["state"] == "ok"
    assert [b["id"] for b in result["bands"]] == ["inbound", "direct", "vpn"]
    assert all(isinstance(n["x"], int) and isinstance(n["y"], int) for n in result["nodes"])


def test_stale_sources_grey_out_bands(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    store.set_status("conntrack", False, {"error": "Operation not permitted"}, NOW)
    bands = {b["id"]: b for b in build_posture(store, NOW)["bands"]}
    assert bands["direct"]["stale"] and not bands["inbound"]["stale"]
    assert bands["direct"]["failed"] and bands["direct"]["read_at"] is None and bands["direct"]["traffic_at"] is None
    store.set_status("conntrack", True, {"flows": 3}, NOW - timedelta(hours=3))    # an old good reading: say when
    bands = {b["id"]: b for b in build_posture(store, NOW)["bands"]}
    assert bands["direct"]["stale"] and not bands["direct"]["failed"]
    assert bands["direct"]["read_at"] == (NOW - timedelta(hours=3)).isoformat()


def test_a_lane_with_no_collector_reading_says_when_traffic_was_last_seen(temp_db):
    store = PostureStore(temp_db)
    store.record_flows([{"source": "sonarr", "band": "direct", "dest_ip": "203.0.113.75", "dest_port": 443,
                         "proto": "tcp", "asn": 64500, "org": "EXAMPLE-NET", "cc": "US", "bytes_out": 1,
                         "bytes_in": 1, "new_conn": True}], NOW - timedelta(minutes=10))
    store.set_status("tunnel", True, {"connections": 4}, NOW)    # something is set, but conntrack never reported
    direct = {b["id"]: b for b in build_posture(store, NOW)["bands"]}["direct"]
    assert direct["stale"] and not direct["failed"] and direct["read_at"] is None
    assert direct["traffic_at"] == "2026-10-08T13:00:00"         # the hour of the newest traffic: "last traffic seen"


def test_plain_word_subtitles(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    result = build_posture(store, NOW)
    nodes = {n["id"]: n for n in result["nodes"]}
    assert nodes["in:tunnel"]["sub"] == "tunnel · 4 connections" and nodes["vpn:gluetun"]["sub"].startswith("VPN gateway · ")
    s = strip(result)
    assert s["ingress"]["hint"] == "how visitors get in" and s["vpn"]["hint"] == "traffic sent out via the VPN"


def test_window_live_uses_current_hour_only(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    old = NOW - timedelta(hours=3)
    store.record_flows([{"source": "radarr", "band": "direct", "dest_ip": "203.0.113.9", "dest_port": 443,
                         "proto": "tcp", "asn": 64500, "org": "EXAMPLE-NET", "cc": "US", "bytes_out": 1,
                         "bytes_in": 1, "new_conn": True}], old)
    assert "src:radarr" in {n["id"] for n in build_posture(store, NOW, "24h")["nodes"]}
    assert "src:radarr" not in {n["id"] for n in build_posture(store, NOW, "live")["nodes"]}


def test_node_details_for_destination(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    details = node_details(store, "dst:AS64500", NOW, resolve=lambda ip: "edge.example.test")
    assert details["org"] == "EXAMPLE-NET" and details["known"] is False
    assert details["sources"] == [{"source": "sonarr", "bytes": 125000}]
    assert details["ips"][0] == {"ip": "203.0.113.75", "rdns": "edge.example.test"}
    assert node_details(store, "dst:AS99999", NOW) is None
    assert node_details(store, "bogus", NOW) is None


def test_reverse_dns_bound_by_one_second_even_when_lookup_hangs(monkeypatch):

    def slow_lookup(ip):
        time.sleep(2)
        return ("slow.example.test", [], [ip])

    monkeypatch.setattr(model_module.socket, "gethostbyaddr", slow_lookup)

    start = time.monotonic()
    result = _reverse_dns("192.0.2.1")
    elapsed = time.monotonic() - start

    assert result == "" and elapsed < 1.5


def flow(**o):
    return [{**{"source": "lidarr", "band": "direct", "dest_ip": "203.0.113.50", "dest_port": 443, "proto": "tcp",
                "asn": 64504, "org": "EXAMPLE-LATE", "cc": "DE", "bytes_out": 1, "bytes_in": 1, "new_conn": True}, **o}]


def test_first_day_is_a_baseline_and_older_review_items_stay(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    store.record_flows(flow(source="bazarr"), NOW - timedelta(days=3) + timedelta(hours=2))   # inside baseline
    store.record_flows(flow(), NOW - timedelta(hours=36))                                     # after baseline, > 24 h old
    review = {(r["source"], r["asn_key"]) for r in build_posture(store, NOW)["review"]}
    assert review == {("sonarr", "AS64500"), ("gluetun", "AS64502"), ("lidarr", "AS64504")}


def test_enabled_reflects_whether_any_collector_ever_ran(temp_db):
    store = PostureStore(temp_db)
    assert build_posture(store, NOW)["enabled"] is False
    seed(store)
    assert build_posture(store, NOW)["enabled"] is True


def test_node_details_known_only_considers_sources_listed(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    store.record_flows(flow(asn=64500, org="EXAMPLE-NET", cc="US"), NOW - timedelta(days=2))   # lidarr, outside 24 h
    store.mark_known("sonarr", "AS64500")
    details = node_details(store, "dst:AS64500", NOW, resolve=lambda ip: "")
    assert [s["source"] for s in details["sources"]] == ["sonarr"] and details["known"] is True


def test_many_new_destinations_fold_into_one_review_box(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    store.record_flows([{"source": "slskd", "band": "direct", "dest_ip": f"203.0.113.{i}", "dest_port": 2234,
                         "proto": "tcp", "asn": 65000 + i, "org": f"PEER-{i}", "cc": "LT", "bytes_out": 100 + i,
                         "bytes_in": 0, "new_conn": True} for i in range(30)], NOW - timedelta(minutes=5))
    result = build_posture(store, NOW)
    dests = [n for n in result["nodes"] if n["id"].startswith("dst:")]
    named = [n for n in dests if n["id"] not in ("dst:others", "dst:review-more")]
    assert len(named) == model_module.MAX_DESTS
    more = next(n for n in dests if n["id"] == "dst:review-more")
    hidden = 31 - sum(n["state"] == "review" for n in named)   # 30 peers + sonarr's new destination
    assert more["state"] == "review" and more["label"] == f"{hidden} more to review"
    assert node_details(store, "dst:review-more", NOW) is None
    assert len(result["review"]) == 32   # uncapped: the 31 above + gluetun's VPN-band one


def test_long_labels_are_shortened():
    assert model_module._node("dst:x", "IONOS-AS This is the joint network by IONOS", "", "direct", 0, 0)["label"] \
        == "IONOS-AS This is the join\u2026"


def test_build_trends_hours_and_new_per_day(temp_db):
    store = PostureStore(temp_db)
    seed(store)
    trends = model_module.build_trends(store, NOW)
    assert len(trends["hours"]) == 24 and len(trends["new_per_day"]) == 7
    last = trends["hours"][-1]
    assert last["direct"] == 125000 + 900010 and last["vpn"] == 9800000
    assert trends["new_per_day"][-1] == {"day": "2026-10-08", "count": 3}   # sonarr, jellyfin, gluetun today
    assert sum(d["count"] for d in trends["new_per_day"]) == 3              # prowlarr's first day is baseline


def test_build_trends_days_follow_the_display_zone(temp_db):
    from lanxang.config.models import DisplayConfig

    store = PostureStore(temp_db)
    seed(store)
    ahead = model_module.build_trends(store, NOW, DisplayConfig(time_zone="Pacific/Kiritimati"))   # UTC+14
    assert ahead["new_per_day"][-1]["day"] == "2026-10-09"
