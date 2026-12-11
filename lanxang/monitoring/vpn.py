"""
Torrent VPN watch (lanxang vpn check). Each qBittorrent runs inside gluetun
(network_mode: service:gluetun), so its Web API answers only while the tunnel
container is up, and it reports whether peers can reach it. A client is a
problem when it is unreachable, disconnected, or firewalled while torrents are
active (the VPN port forward was lost - torrents stall at "downloading
metadata"). Two bad checks in a row -> one Signal message; another on recovery.
Firewalled only counts once it has lasted FIREWALLED_GRACE: gluetun's port forward
can renew onto a new port, and qBittorrent is firewalled until the new port reaches it.
"""

import json
from datetime import datetime, timedelta

import requests
from lanxang.clock import utcnow

FAILS_TO_ALERT = 2
FIREWALLED = "firewalled"
FIREWALLED_GRACE = timedelta(minutes=30)
STATE_KEY = "vpn_watch"


def probe(client, session=None):
    """'' when healthy, otherwise a short reason."""

    s = session or requests.Session()
    base = client.url.rstrip("/")

    try:
        if client.username:
            login = s.post(base + "/api/v2/auth/login", timeout=15,
                           data={"username": client.username, "password": client.password})
            if login.text.strip() != "Ok.":
                return "qBittorrent login failed"

        info = s.get(base + "/api/v2/transfer/info", timeout=15)
        info.raise_for_status()
        status = info.json().get("connection_status")

        if status == "disconnected":
            return "qBittorrent has no connection - the VPN tunnel looks down"

        if status == "firewalled":
            active = s.get(base + "/api/v2/torrents/info", params={"filter": "active"}, timeout=15).json()
            if active:
                return f"{FIREWALLED} with {len(active)} active torrent(s) - the VPN port forward looks lost"

        return ""

    except (requests.RequestException, ValueError) as error:
        return f"unreachable ({type(error).__name__}) - gluetun or qBittorrent is down"


def check(clients, store, send=None, session=None, now=None):
    """Probe every client, alert on new outages and recoveries. Returns {name: problem or ''}."""

    now = now or utcnow()
    state = json.loads(store.get_state(STATE_KEY, "{}") or "{}")
    results, down, back, listed = {}, [], [], {}

    for client in clients:
        problem = results[client.name] = probe(client, session)
        st = state.setdefault(client.name, {"fails": 0, "down": False})
        since = st.setdefault("since", now.isoformat()) if problem else st.pop("since", None)

        if problem.startswith(FIREWALLED) and now - datetime.fromisoformat(since) < FIREWALLED_GRACE:
            continue             # a renewing port forward: neither listed nor counted yet
        if problem:
            listed[client.name] = problem
            st["fails"] += 1
            if st["fails"] >= FAILS_TO_ALERT and not st["down"]:
                down.append((client.name, problem))
        else:
            st["fails"] = 0
            if st["down"]:
                back.append(client.name)

    from lanxang.alerts import Text, allowed
    down = [(name, problem) for name, problem in down if allowed(store, Text("", f"vpn:vpn:{name}"))]
    held = [name for name in back if not allowed(store, Text("", f"vpn:vpn:{name}"))]
    for name in held:            # muted recovery: it's over now, not news for whenever the mute ends
        state[name]["down"] = False
    back = [name for name in back if name not in held]

    if down or back:
        lines = []
        if down:
            lines += ["**🔴 Torrent VPN problem**"] + [f"• {name}: {problem}" for name, problem in down]
        if back:
            lines += ([""] if down else []) + ["**🟢 Torrent VPN working again**"] + [f"• {name}" for name in back]

        ok = send("\n".join(lines))[0] if send else True
        if ok:   # unsent alerts retry next run
            for name, _ in down:
                state[name]["down"] = True
            for name in back:
                state[name]["down"] = False

    store.set_state(STATE_KEY, json.dumps(state))
    from lanxang.alerts import issue, report
    report("vpn", [issue("vpn", name, f"Torrent client {name} isn't behind its VPN", problem,
                         "problem" if state[name]["fails"] >= FAILS_TO_ALERT else "watch", "/posture")
                   for name, problem in listed.items()], now, store)

    return results
