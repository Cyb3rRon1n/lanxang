from datetime import datetime

from lanxang.posture.exposure import count, evidence, route_exposure
from lanxang.posture.model import build_posture
from lanxang.posture.store import PostureStore
from lanxang.web.network_page import classify, render_network_page
from lanxang.web.render import _posture_block


NOW = datetime(2026, 12, 1, 12, 0, 0)
NONE = evidence({})
route = lambda *entrypoints: {"name": "r", "hosts": ["r.example.org"], "entrypoints": list(entrypoints),
                              "protection": "public"}


def view(*ports, known=True):
    return {"internet_view": {"ok": True, "detail": {"known": known, "ports": [{"port": p, "expected": True} for p in ports]}}}


def test_a_tunnel_entrypoint_is_internet_without_any_other_data():
    assert route_exposure(route("tunnel"), NONE) == "internet"
    assert route_exposure(route("cf-tunnel@file"), NONE) == "internet"


def test_websecure_with_443_seen_from_outside_is_internet():
    assert route_exposure(route("websecure"), evidence(view(443))) == "internet"
    assert route_exposure(route("web"), evidence(view(80, 443))) == "internet"


def test_websecure_with_a_checked_internet_view_and_no_443_is_home():
    assert route_exposure(route("websecure"), evidence(view(22))) == "home"
    assert route_exposure(route("websecure"), evidence(view())) == "home"


def test_no_internet_view_and_no_flows_is_unknown():
    assert route_exposure(route("websecure"), NONE) == "unknown"
    # Shodan knowing nothing about the IP is not a check from outside
    assert route_exposure(route("websecure"), evidence(view(known=False))) == "unknown"
    # a conntrack read with no public connections proves nothing either
    quiet = {"inbound": {"ok": True, "detail": {"public": 0, "private": 5}}}
    assert route_exposure(route("websecure"), evidence(quiet)) == "unknown"


def test_public_inbound_connections_make_web_routes_internet():
    busy = {"inbound": {"ok": True, "detail": {"public": 3, "private": 0}}}
    assert route_exposure(route("websecure"), evidence(busy)) == "internet"
    assert route_exposure(route(), evidence(busy)) == "internet"          # no entrypoints = all of them
    assert route_exposure(route("lan"), evidence(busy)) == "unknown"     # port unknown: can't tie it to 80/443


def test_a_router_port_forward_makes_the_matching_routes_internet():
    forwards = {"ports": {"ok": True, "detail": {"forwards": {"open": [{"external": "80,443", "protocol": "tcp"}]}}}}
    assert route_exposure(route("websecure"), evidence(forwards)) == "internet"
    upnp = {"ports": {"ok": True, "detail": {"forwards": {"open": [{"external": 8443, "protocol": "tcp"}]}}}}
    assert route_exposure(route("websecure"), evidence(upnp)) == "unknown"


def test_an_entrypoint_with_an_unknown_port():
    assert route_exposure(route("lan"), evidence(view(443))) == "unknown"   # something is open, can't say which
    assert route_exposure(route("lan"), evidence(view())) == "home"         # nothing open at all


def test_count():
    routes = [route("tunnel"), route("websecure"), route("lan")]
    assert count(routes, evidence(view(443))) == {"internet": 2, "unknown": 1, "home": 0}


def _topology():
    member = lambda name, **o: {"name": name, "status": "running", "public": [], "ports": [], **o}
    return {"host": "homeserver", "docker": {"networks": {"apps": [
        member("photos", public=["photos.example.org"]), member("media", public=["media.example.org"]),
        member("files", public=["files.example.org"]), member("dns", ports=[53]), member("backups")]}}}


ROUTES = [{"name": "photos", "hosts": ["photos.example.org"], "entrypoints": ["websecure"], "protection": "public"},
          {"name": "media", "hosts": ["media.example.org"], "entrypoints": ["websecure"], "protection": "authelia"},
          {"name": "files", "hosts": ["files.example.org"], "entrypoints": ["lan"], "protection": "authelia"}]


def test_classify_puts_each_container_in_its_exposure_lane():
    lanes = classify(_topology(), ROUTES, evidence(view(443)))
    assert [i["name"] for i in lanes["internet"]] == ["media", "photos"]
    assert [i["name"] for i in lanes["unknown"]] == ["files"]
    assert [i["name"] for i in lanes["home"]] == ["dns"]
    assert [i["name"] for i in lanes["background"]] == ["backups"]

    lanes = classify(_topology(), ROUTES, evidence(view()))
    assert lanes["internet"] == [] and lanes["unknown"] == []
    assert [i["name"] for i in lanes["home"]] == ["dns", "files", "media", "photos"]


def test_services_page_says_maybe_and_links_to_internet_view_setup():
    page = render_network_page(_topology(), ROUTES, None, NONE)
    assert "Maybe from the internet" in page and 'href="/settings#internet"' in page
    assert "Cloudflare" not in page and "From the internet</h2>" not in page


def test_services_copy_is_vendor_neutral():
    page = render_network_page(_topology(), ROUTES, None, evidence(view(443)))
    assert "through a tunnel or an open port on your router" in page
    assert "Cloudflare" not in page and "CrowdSec" not in page.split("Background")[0]
    assert "Behind Authelia" in page                       # the middleware Lanxang matched is Authelia
    other = render_network_page(_topology(), ROUTES, None, evidence(view(443)), auth_name="oauth2-proxy")
    assert "Authelia" not in other and "Login in front (1)" in other and "login in front" in other


def test_home_and_services_count_the_same_routes(temp_db):
    store = PostureStore()
    store.set_status("tunnel", True, {"connections": 4}, NOW)
    store.set_status("internet_view", True, {"known": True, "ports": [{"port": 443, "expected": True}]}, NOW)
    store.save_routes(ROUTES + [{"name": "dash", "hosts": ["dash.example.org"], "entrypoints": ["tunnel"],
                                 "protection": "authelia"}], NOW)

    posture = build_posture(store, NOW)
    block = _posture_block(posture)
    page = render_network_page(_topology(), store.latest_routes(), None, evidence(store.statuses()))

    assert (block["routes"], block["routes_internet"], block["routes_unknown"]) == (4, 3, 1)
    assert "3 routes reachable from the internet" in page and "1 Lanxang can't tell yet" in page
    assert [r["reach"] for r in posture["exposure"]] == ["internet", "unknown", "internet", "internet"]


def test_home_security_tile_and_card_name_the_unknown_routes():
    from lanxang.web.home_page import _posture_card, build_vitals
    posture = {"state": "ok", "message": "All good", "vpn": "up", "routes": 3, "routes_unknown": 1, "blocked": "3",
               "review_count": 0, "link": "/posture"}
    tile = next(t for t in build_vitals([], None, None, None, None, posture, None) if "Security" in t)
    assert "3 public routes · 1 can&#x27;t tell yet" in tile
    assert "<dd>3 (+1 can&#x27;t tell yet)</dd>" in _posture_card(posture)


def test_a_published_port_seen_from_outside_is_internet():
    busy = {"inbound": {"ok": True, "detail": {"public": 2, "private": 0}}}
    topology = {"docker": {"networks": {"apps": [{"name": "proxy", "status": "running", "public": [], "ports": [80, 443]},
                                                 {"name": "dns", "status": "running", "public": [], "ports": [53]}]}}}
    lanes = classify(topology, [], evidence(busy))
    assert [i["name"] for i in lanes["internet"]] == ["proxy"] and [i["name"] for i in lanes["unknown"]] == ["dns"]
    assert "open port</span>" in render_network_page(topology, [], None, evidence(busy))
    assert [i["name"] for i in classify(topology, [], evidence(view(53)))["internet"]] == ["dns"]


def test_maybe_lane_with_internet_view_on_points_at_the_router_instead():
    page = render_network_page(_topology(), ROUTES, None, evidence(view(443)))
    assert "Maybe from the internet" in page and "/settings#internet" not in page and "port forwards" in page


# --- no "home only" without evidence ---------------------------------------------------------------------------

def _one(**c):
    return {"docker": {"networks": {"apps": [{"name": "app", "status": "running", "public": [], "ports": [], **c}]}}}


def _lane(lanes):
    return next(name for name, items in lanes.items() if items)


def test_a_public_host_without_a_stored_route_is_unknown_not_home():
    assert _lane(classify(_one(public=["app.example.org"]), [], NONE)) == "unknown"     # posture off / not run yet
    assert _lane(classify(_one(public=["app.example.org"]), [], evidence(view()))) == "home"


def test_every_route_on_a_host_counts_and_the_most_exposed_wins():
    routes = [{"name": "app", "hosts": ["app.example.org"], "entrypoints": ["websecure"], "protection": "public"},
              {"name": "app-http", "hosts": ["app.example.org"], "entrypoints": ["web"], "protection": "public"}]
    for order in (routes, routes[::-1]):
        assert _lane(classify(_one(public=["app.example.org"]), order, evidence(view(80)))) == "internet"


def test_a_port_only_container_needs_evidence_to_be_home():
    assert _lane(classify(_one(ports=[8080]), [], NONE)) == "unknown"
    assert _lane(classify(_one(ports=[8080]), [], evidence(view(443)))) == "home"
    unifi = lambda *forwards, upnp=False: {"ports": {"ok": True, "detail": {"forwards_source": "UniFi console", "upnp": upnp,
        "forwards": {"open": [{"external": e, "port": p, "protocol": "tcp"} for e, p in forwards]}}}}
    assert _lane(classify(_one(ports=[8080]), [], evidence(unifi((443, 443))))) == "home"       # full list, not 8080
    assert _lane(classify(_one(ports=[8080]), [], evidence(unifi((9000, 8080))))) == "unknown"  # forwarded to 8080
    upnp = {"ports": {"ok": True, "detail": {"forwards_source": "UPnP", "forwards": {"open": []}}}}
    assert _lane(classify(_one(ports=[8080]), [], evidence(upnp))) == "unknown"                 # UPnP lists only its own


def test_a_stale_or_failed_internet_view_is_not_a_check():
    failed = view(22)
    failed["internet_view"]["detail"]["ok"] = False
    assert route_exposure(route("websecure"), evidence(failed)) == "unknown"
    moved = view(22)
    moved["internet_view"]["detail"]["ip"] = "203.0.113.5"
    moved["public_ip"] = {"ok": True, "detail": {"ip": "203.0.113.9"}}
    assert route_exposure(route("websecure"), evidence(moved)) == "unknown"
    moved["public_ip"]["detail"]["ip"] = "203.0.113.5"
    assert route_exposure(route("websecure"), evidence(moved)) == "home"


def test_home_lane_says_when_internet_view_checked():
    checked = view(22)
    checked["internet_view"]["detail"]["checked_at"] = "2026-11-30T08:00"
    page = render_network_page(_one(ports=[8080]), [], None, evidence(checked))
    assert "Internet view didn&#x27;t see its port open (checked 2026-11-30)" in page
    assert "no route from the internet" not in page


def test_summary_routes_mean_may_be_public(temp_db):
    store = PostureStore()
    store.set_status("internet_view", True, {"known": True, "ports": [{"port": 443, "expected": True}]}, NOW)
    store.save_routes(ROUTES + [{"name": "admin", "hosts": ["admin.example.org"], "entrypoints": ["web"],
                                 "protection": "public"}], NOW)
    block = _posture_block(build_posture(store, NOW))
    assert (block["routes"], block["routes_internet"], block["routes_unknown"]) == (3, 2, 1)


def test_chat_posture_tool_skips_home_only_routes(isolated_cwd, temp_db):
    from lanxang.config.models import LanxangConfig
    from lanxang.intelligence.tools import build_tools, execute_tool
    settings = LanxangConfig()
    settings.posture.enabled = True
    store = PostureStore()
    store.set_status("tunnel", True, {"connections": 1}, NOW)
    store.set_status("internet_view", True, {"known": True, "ports": [{"port": 443, "expected": True}]}, NOW)
    store.save_routes(ROUTES + [{"name": "admin", "hosts": ["admin.example.org"], "entrypoints": ["web"],
                                 "protection": "public"}], NOW)
    result = execute_tool(build_tools(settings), "get_posture", {})
    assert result["unprotected"] == ["photos"] and result["routes"] == 3


def test_maybe_copy_when_internet_view_is_on_but_has_no_record():
    on = {"internet_view": {"ok": True, "detail": {"known": False, "ports": []}}}
    page = render_network_page(_one(public=["app.example.org"]), [], None, evidence(on))
    assert "Internet view has no record of your address yet" in page and "turn on" not in page


def test_posture_strip_counts_like_home_and_services(temp_db):
    store = PostureStore()
    store.set_status("internet_view", True, {"known": True, "ports": [{"port": 443, "expected": True}]}, NOW)
    store.save_routes(ROUTES + [{"name": "admin", "hosts": ["admin.example.org"], "entrypoints": ["web"],
                                 "protection": "public"}], NOW)
    posture = build_posture(store, NOW)
    strip = next(s for s in posture["strip"] if s["key"] == "exposure")
    assert (strip["value"], strip["detail"]) == ("2 public routes", "1 can't tell yet · 1 without a login in front")
    labels = {n["id"]: (n["label"], n["sub"]) for n in posture["nodes"]}
    assert labels["in:svc-public"] == ("Own login", "1 service") and "Authelia" not in str(labels)


def test_a_unifi_forward_list_is_complete_only_with_upnp_off():
    unifi = lambda upnp: {"ports": {"ok": True, "detail": {"forwards_source": "UniFi console", "upnp": upnp,
                                                           "forwards": {"open": []}}}}
    assert _lane(classify(_one(ports=[32400]), [], evidence(unifi(True)))) == "unknown"   # UPnP may have opened it
    assert _lane(classify(_one(ports=[32400]), [], evidence(unifi(None)))) == "unknown"
    assert _lane(classify(_one(ports=[32400]), [], evidence(unifi(False)))) == "home"
