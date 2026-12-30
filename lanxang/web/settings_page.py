"""
The Setup page (/settings): connect alerts, an AI model, switches, UniFi and Proxmox from the browser instead of
editing the config file.

Each card is one integration: Test checks the values as typed without saving them (alerts send a real test
message; the AI card only lists models, which costs nothing; switches, UniFi and Proxmox get one read-only request), Save stores them through lanxang.config.local,
Turn off removes them. A field the config file sets is shown read-only ("set in lanxang.yaml") and never written; a
secret the real environment (.env) sets is shown as "set in .env". Secret values are never put in the page.
"""

import json
import os
import re
import urllib.request
from collections import namedtuple

from pydantic import ValidationError

from lanxang.config.local import config_name
from lanxang.config import local
from lanxang.config.loader import build_config, load_config
from lanxang.updates import apply as update_apply
from lanxang.web import advisor_page
from lanxang.web.render import _esc, plural, render_page

Field = namedtuple("Field", "key label kind path secret hint options", defaults=(None, None, "", ()))
READ_ONLY = "no - read only"
ROLES = ("server", "proxmox", "workstation", "lanxang-host")   # updates.hosts[].apply.role

CARDS = {
    "signal": ("Signal", "Alerts as Signal messages, sent through a signal-cli-rest-api container linked to a phone "
               "number you own.", [
                   Field("url", "signal-cli-rest-api address", "text", ("notify", "signal", "url"),
                         hint="http://127.0.0.1:8080"),
                   Field("number", "Send from (the linked number)", "text", ("notify", "signal", "number"),
                         hint="+15550100"),
                   Field("recipients", "Send to (numbers or group ids, comma separated)", "list",
                         ("notify", "signal", "recipients"))]),
    "ntfy": ("ntfy — phone push", "The quickest way to get alerts on your phone: install the ntfy app, pick a "
             "hard-to-guess topic name and subscribe to it.", [
                 Field("url", "Server", "text", ("notify", "ntfy", "url"), hint="https://ntfy.sh, or your own"),
                 Field("topic", "Topic", "text", ("notify", "ntfy", "topic")),
                 Field("token", "Access token (only for a protected topic)", "secret", ("notify", "ntfy", "token"),
                       "LANXANG_NTFY_TOKEN")]),
    "webhooks": ("Discord, Slack or a webhook", "Paste a Discord or Slack webhook URL, or any URL that accepts "
                 "JSON. One per line.", [
                     Field("urls", "Webhook URLs", "lines", ("notify", "webhooks"), "LANXANG_WEBHOOK_")]),
    "email": ("Email", "Alerts by email through any SMTP server (your mail provider's, with an app password).", [
        Field("host", "SMTP server", "text", ("notify", "email", "host"), hint="smtp.example.org"),
        Field("port", "Port", "number", ("notify", "email", "port"), hint="587, or 465 for TLS"),
        Field("starttls", "Use STARTTLS (port 587)", "bool", ("notify", "email", "starttls")),
        Field("user", "Username", "text", ("notify", "email", "user")),
        Field("password", "Password", "secret", ("notify", "email", "password"), "LANXANG_SMTP_PASSWORD"),
        Field("sender", "From address (blank = username)", "text", ("notify", "email", "sender")),
        Field("to", "Send to (comma separated)", "list", ("notify", "email", "to"))]),
    "summary": ("Daily summary", "One message a day with what changed in the last 24 hours: new devices, alerts "
                "that started or cleared, public routes added or removed, devices gone quiet. Nothing changed, "
                "nothing sent. The time uses the alert time zone (set with quiet hours on the Alerts page; UTC "
                "until then).", [
                    Field("daily_summary", "Daily summary at (HH:MM, empty = off)", "text", ("notify", "daily_summary"),
                          hint="08:00 - uses the alert time zone")]),
    "ai": ("AI assistant", "Optional: powers Chat and the daily check-up. Ollama runs on your own hardware; "
           "Claude needs an Anthropic API key.", [
               Field("provider", "Provider", "select", ("intelligence", "provider"),
                     options=("none", "ollama", "anthropic")),
               Field("ollama_host", "Ollama address", "text", ("intelligence", "ollama_host"),
                     hint="http://192.168.1.10:11434"),
               Field("model", "Model", "text", ("intelligence", "model"), hint="qwen3:8b or claude-opus-5"),
               Field("analyst", "Security analyst: sum up each batch of alerts as one brief", "bool",
                     ("intelligence", "analyst")),
               Field("api_key", "Anthropic API key", "secret", None, "ANTHROPIC_API_KEY")]),
    "switches": ("Switches and routers (SNMP)", "Draws every port on the Cabling page. Works with managed switches "
                 "and with routers, firewalls and NAS boxes that speak SNMP (OPNsense, pfSense, OpenWrt, MikroTik, "
                 "Synology, QNAP...). Prefer SNMPv3 (a read-only user, SHA + AES); use v2c with a read-only "
                 "community only when the device offers nothing else — it travels unencrypted. Saving a name that "
                 "exists updates it.", [
                     Field("name", "Name", "text", hint="core-switch"),
                     Field("host", "Address", "text", hint="192.168.1.2"),
                     Field("version", "SNMP version", "select", options=("3", "2c")),
                     Field("community", "v2c read-only community", "secret", None, "LANXANG_SNMP_{}_COMMUNITY"),
                     Field("snmp_user", "SNMPv3 user", "text", hint="lanxang"),
                     Field("priv", "Privacy", "select", options=("aes", "des")),
                     Field("auth", "Auth passphrase (SHA)", "secret", None, "LANXANG_SNMP_{}_AUTH"),
                     Field("priv_pass", "Privacy passphrase", "secret", None, "LANXANG_SNMP_{}_PRIV")]),
    "unifi": ("UniFi console", "Optional: adds UniFi gateway, AP and switch ports, port forwards and wired "
              "clients. Use a local account with the View Only role.", [
                  Field("url", "Console address", "text", ("wiring", "unifi", "url"), hint="https://192.168.1.1"),
                  Field("site", "Site", "text", ("wiring", "unifi", "site"), hint="default"),
                  Field("verify_ssl", "Check the console's certificate (off for the self-signed one)", "bool",
                        ("wiring", "unifi", "verify_ssl")),
                  Field("user", "Username", "secret", None, "LANXANG_UNIFI_USER"),
                  Field("password", "Password", "secret", None, "LANXANG_UNIFI_PASS")]),
    "proxmox": ("Proxmox VE", "Lists your VMs and containers and draws them under their host. An API token "
                "with the PVEAuditor role is enough.", [
                    Field("host", "Host", "text", ("proxmox", "host"), hint="192.168.1.10"),
                    Field("user", "User", "text", ("proxmox", "user"), hint="lanxang@pve"),
                    Field("token_name", "Token ID", "text", ("proxmox", "token_name"), hint="lanxang"),
                    Field("token_value", "Token secret", "secret", ("proxmox", "token_value"), "LANXANG_PROXMOX_TOKEN"),
                    Field("verify_ssl", "Check the host's certificate", "bool", ("proxmox", "verify_ssl"))]),
    "ups": ("UPS (NUT)", "Alerts on a power cut, a low battery, and when power is back. Lanxang reads a NUT server "
            "(Network UPS Tools): nut-server on the computer the UPS is plugged into, or a Synology, QNAP, Unraid or "
            "TrueNAS with its network UPS server switched on (allow this machine's address). Read-only, no login.", [
                Field("host", "UPS server address", "text", ("ups", "host"), hint="192.168.1.20"),
                Field("port", "Port", "number", ("ups", "port"), hint="3493"),
                Field("name", "UPS name (blank = every UPS on that server)", "text", ("ups", "name"), hint="ups")]),
    "router": ("OpenWrt router", "Reads the names your router's DHCP server gave each device, and who is on which "
               "Wi-Fi, so Devices can tell you what an unknown address is. Uses the router's web interface (the one "
               "LuCI uses) with its login — a separate read-only user works too. Read-only.", [
                   Field("url", "Router address", "text", ("router", "url"), hint="http://192.168.1.1"),
                   Field("user", "User", "text", ("router", "user"), hint="root"),
                   Field("password", "Password", "secret", None, "LANXANG_ROUTER_PASSWORD"),
                   Field("verify_ssl", "Check its certificate (off for a self-signed one)", "bool",
                         ("router", "verify_ssl"))]),
    "homeassistant": ("Home Assistant", "Watches Home Assistant itself and the smart home it runs: devices that "
                      "dropped out (all their sensors, switches, locks... unavailable for hours — TVs and players "
                      "that are just off don't count), low batteries, and updates waiting. Make a long-lived access "
                      "token in Home Assistant (your profile > Security). Read-only.", [
                          Field("url", "Address", "text", ("homeassistant", "url"),
                                hint="http://homeassistant.local:8123"),
                          Field("token", "Long-lived access token", "secret", None, "LANXANG_HA_TOKEN"),
                          Field("verify_ssl", "Check its certificate (off for a self-signed one)", "bool",
                                ("homeassistant", "verify_ssl"))]),
    "nas": ("TrueNAS or Synology", "Shows each pool's health and how full it is, and each disk's health and "
            "temperature; alerts when a pool isn't healthy or a disk fails, runs hot or wears out. TrueNAS: an API "
            "key (top-right user menu > API Keys; give its user the read-only admin role) and the https address. "
            "Synology: DSM only lets administrators read storage — make an admin account for Lanxang, deny it every "
            "folder and app, and leave two-factor off for it. Read-only.", [
                Field("kind", "Which one", "select", ("nas", "kind"), options=("truenas", "synology")),
                Field("url", "Web address", "text", ("nas", "url"), hint="https://192.168.1.20 (Synology: ...:5001)"),
                Field("user", "Username (the API key's user, or the Synology account)", "text", ("nas", "user"),
                      hint="lanxang"),
                Field("password", "API key (TrueNAS) or password (Synology)", "secret", None, "LANXANG_NAS_PASSWORD"),
                Field("name", "Call it (optional)", "text", ("nas", "name"), hint="nas"),
                Field("verify_ssl", "Check its certificate (off for a self-signed one)", "bool", ("nas", "verify_ssl"))]),
    "dnsfilter": ("Pi-hole or AdGuard Home", "Shows whether ad blocking is on, how many DNS questions were asked "
                  "and blocked, and which devices ask the most; alerts when blocking stays off. Pi-hole 6: its "
                  "password, or an app password from Settings > Web interface / API. AdGuard Home: its username "
                  "and password. Read-only.", [
                      Field("kind", "Which one", "select", ("dns_filter", "kind"), options=("pihole", "adguard")),
                      Field("url", "Web address", "text", ("dns_filter", "url"), hint="http://192.168.1.53"),
                      Field("user", "Username (AdGuard Home only)", "text", ("dns_filter", "user"), hint="admin"),
                      Field("password", "Password or app password", "secret", None, "LANXANG_DNS_PASSWORD"),
                      Field("verify_ssl", "Check its certificate (off for a self-signed one)", "bool",
                            ("dns_filter", "verify_ssl"))]),
    "speedtest": ("Internet speed test", "Once a day at 04:00 (your alert time zone), measures download, upload and "
                  "ping against Cloudflare's public speed test and shows the result on Home. Uses about 260 MB each "
                  "time; nothing about you is sent. Test runs one now (a few seconds).", []),
    "updates": ("Updates (Linux machines)", "The easiest way to add a machine is Servers > Updates > Add a machine. "
                "Shows which machines have updates and security fixes waiting, need a "
                "restart, or don't update themselves (Servers > Updates), and alerts when that lasts. Lanxang "
                "connects over SSH with its own key, which the machine pins to one read-only script - it can run "
                "nothing else and needs no root. To let Lanxang install updates too (each time only after you "
                "approve), pick a role: the setup then adds a second key pinned to one root-owned script that can "
                "only install updates, restart and report. Set a machine up once with the command below, or with "
                "an admin password here (used for that one connection, never stored). Saving a name that exists "
                "updates it. Home Assistant's updates show too when its card is on.", [
                    Field("name", "Name", "text", hint="media-server"),
                    Field("host", "Address", "text", hint="192.0.2.10"),
                    Field("user", "SSH user", "text", hint="lanxang-updates"),
                    Field("port", "SSH port", "number", hint="22"),
                    Field("role", "Install updates too?", "select", options=(READ_ONLY, *ROLES)),
                    Field("admin_user", "Admin user (only for Set up with password)", "text", hint="a user who can sudo"),
                    Field("admin_password", "Admin password (used once, never stored)", "password")]),
    "internet": ("Internet view (Shodan)", "Once a day, asks Shodan's free InternetDB what it last saw on your "
                 "home's public IP: open ports and reported vulnerabilities. Alerts on a port you don't expect to be "
                 "open. Sends your home IP to Shodan once a day. Needs posture collection on (posture.enabled), "
                 "which reads that IP.", [
                     Field("expected_ports", "Ports you expect to be open (comma separated)", "list",
                           ("posture", "expected_ports"), hint="80, 443")]),
    "investigate": ("Investigate elsewhere", "Adds a button to every open alert and device page that opens your own tool "
                    "(a ticket system, a notes page, an assistant) with the facts filled in. Put {text} in the address "
                    "where they go. Your browser opens it; Lanxang itself sends nothing.", [
                        Field("url", "Address", "text", ("investigate", "url"),
                              hint="https://tickets.example.org/new?text={text}"),
                        Field("name", "Name on the button (optional)", "text", ("investigate", "name"), hint="Tickets")]),
}
# "What's on your network?" - each tick shows the Setup cards that gear uses. Alert and AI cards always show.
GEAR = [
    ("switch", "Managed switch", "Cisco, Netgear, TP-Link, Zyxel, MikroTik...", ("switches",)),
    ("router", "Router or firewall", "OPNsense, pfSense, OpenWrt, MikroTik — SNMP; OpenWrt also its DHCP names",
     ("switches", "router")),
    ("nas", "NAS", "Synology, QNAP, TrueNAS — ports over SNMP, disk health from TrueNAS or Synology",
     ("switches", "nas")),
    ("unifi", "UniFi", "gateway, switches or access points", ("unifi",)),
    ("proxmox", "Proxmox server", "VMs and containers", ("proxmox",)),
    ("ups", "UPS", "battery backup, read through NUT", ("ups",)),
    ("dns", "Pi-hole or AdGuard Home", "network-wide ad blocking", ("dnsfilter",)),
    ("homeassistant", "Home Assistant", "smart home: offline devices, batteries, updates", ("homeassistant",)),
    ("plain", "Only an internet-provider or store-bought router", "ASUS, Netgear, eero, Fritz!Box, Deco...", ()),
]
HARDWARE_CARDS = ("switches", "unifi", "proxmox", "ups", "dnsfilter", "nas", "homeassistant", "router")
SNMP_GEAR = {"Ubiquiti": "unifi", "Synology": "nas", "QNAP": "nas", "MikroTik": "router"}   # SNMPv3 discovery maker


def _detected(config):
    """Gear Lanxang has already seen or been given: configured cards, and makers answering SNMPv3 discovery."""

    found = {"switch"} if config.wiring.switches else set()
    found |= {"unifi"} if config.wiring.unifi.enabled else set()
    found |= {"proxmox"} if config.proxmox.enabled else set()
    found |= {"ups"} if config.ups.enabled else set()
    found |= {"dns"} if config.dns_filter.enabled else set()
    found |= {"nas"} if config.nas.enabled else set()
    found |= {"homeassistant"} if config.homeassistant.enabled else set()
    found |= {"router"} if config.router.enabled else set()
    try:
        from lanxang.posture.store import PostureStore
        snmp = ((PostureStore().statuses().get("ports") or {}).get("detail") or {}).get("snmp") or {}
    except Exception:
        snmp = {}
    for info in snmp.values():
        maker = info.get("vendor") or ""
        found.add(SNMP_GEAR.get(maker, "switch" if maker and maker not in ("net-snmp (Linux)", "VMware") else None))

    return found - {None}


def _gear_html(chosen, detected, picked=False):
    """picked: the owner already saved a choice, so the picker starts folded to a one-line list."""

    boxes = "".join(
        f'<label class="gear-item"><input type="checkbox" value="{key}" data-cards="{" ".join(cards)}"'
        f'{" checked" if key in chosen else ""}><span><b>{_esc(label)}</b>'
        f'{"<em>found</em>" if key in detected else ""}<small>{_esc(hint)}</small></span></label>'
        for key, label, hint, cards in GEAR)

    names = ", ".join(label for key, label, *_ in GEAR if key in chosen)
    return (f'<section class="card gear" id="gear"><details{"" if picked else " open"}><summary><h2>What\'s on your '
            f'network?</h2><span class="line muted">{_esc(names)}</span></summary><p class="muted">Lanxang finds '
            'every device by itself. Tick what you have and Setup shows the matching cards — each one adds detail, '
            'like switch ports or your VMs. Nothing here is required.</p>'
            f'<div class="gear-list">{boxes}</div><p class="muted gear-plain" hidden>Nothing more to connect: '
            'Lanxang maps your network from its own scan. Turn on alerts below, and add the services you care about '
            'under <a href="/uptime">Servers → Uptime</a>.</p></details></section>')


ENABLES = {"unifi": [("wiring", "unifi", "enabled")], "proxmox": [("proxmox", "enabled")], "ups": [("ups", "enabled")],
           "dnsfilter": [("dns_filter", "enabled")], "nas": [("nas", "enabled")],
           "homeassistant": [("homeassistant", "enabled")], "router": [("router", "enabled")],
           "internet": [("posture", "internet_view")], "speedtest": [("internet", "speed_test")]}
WIRING_CARDS = ("switches", "unifi")
OFF_LABELS = {"switches": "Remove this switch", "updates": "Remove this machine"}

ACTIONS = re.compile(r"^/api/settings/([a-z]+)/(test|save|off|dismiss|install|revoke)$")


def _get(data, path):

    for key in path:
        if not isinstance(data, dict) or key not in data:
            return None
        data = data[key]

    return data


def _put(settings, path, value):
    """Set settings[path] = value in place; None marks the setting for removal when saved."""

    node = settings
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = value


def _from_env(name):
    """A secret the real environment sets - .env wins over the Setup page, so the page can't change it."""

    applied = name in local._APPLIED

    return bool(name) and bool(os.environ.get(name)) and not applied


def _locked(field):

    return bool(field.path) and local.locked(field.path)


def _webhook_names():

    return sorted((n for n in local.secret_names() if n.startswith("LANXANG_WEBHOOK_")),
                  key=lambda n: int(n.rsplit("_", 1)[1]) if n.rsplit("_", 1)[1].isdigit() else 0)


def _saved(name):

    return name in local.secret_names() or _from_env(name)


def _switch_changes(body, off):
    """Add, update (same name) or remove one switch; the list is the Setup page's own, the config file's locks it."""

    from lanxang.wiring import env_key

    if local.locked(("wiring", "switches")):
        raise ValueError(f"The switches are set in {config_name()} — edit them there.")
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("Enter the switch name.")
    saved = _get(local.read_settings(), ("wiring", "switches")) or []
    others = [s for s in saved if s.get("name") != name]
    # A blank user keeps a saved switch's own; a new switch gets the name the hint suggests.
    user = next((s.get("snmp_user") for s in saved if s.get("name") == name and s.get("snmp_user")), "lanxang")
    every = {key: secret.format(env_key(name)) for key, secret in (("auth", "LANXANG_SNMP_{}_AUTH"),
                                                                    ("priv_pass", "LANXANG_SNMP_{}_PRIV"),
                                                                    ("community", "LANXANG_SNMP_{}_COMMUNITY"))}
    if off:
        return {"wiring": {"switches": others or None}}, {n: None for n in every.values() if not _from_env(n)}

    host = str(body.get("host") or "").strip()
    if not host:
        raise ValueError("Enter the switch address.")
    version = "2c" if str(body.get("version") or "3") == "2c" else "3"
    names = {key: n for key, n in every.items() if (key == "community") == (version == "2c")}
    secrets = {n: str(body[key]) for key, n in names.items() if body.get(key) and not _from_env(n)}
    if any(n not in secrets and not _saved(n) for n in names.values()):
        raise ValueError("Enter the read-only community." if version == "2c" else "Enter both passphrases.")
    secrets |= {n: None for key, n in every.items() if key not in names and _saved(n) and not _from_env(n)}
    switch = {"name": name, "host": host, "snmp_user": str(body.get("snmp_user") or "").strip() or user,
              "priv": body.get("priv") or "aes"} | ({"version": "2c"} if version == "2c" else {})

    return {"wiring": {"switches": others + [switch]}}, secrets


def _update_host_changes(body, off):
    """Add, update (same name) or remove one updates.hosts machine; update status is on while any is listed."""

    if local.locked(("updates", "hosts")):
        raise ValueError(f"The machines are set in {config_name()} — edit them there.")
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("Enter the machine's name.")
    saved = _get(local.read_settings(), ("updates", "hosts")) or []
    previous = next((h for h in saved if h.get("name") == name), {})
    others = [h for h in saved if h.get("name") != name]
    if not off:
        host = str(body.get("host") or "").strip()
        if not host:
            raise ValueError("Enter the machine's address.")
        port = str(body.get("port") or "").strip() or "22"
        if not port.isdigit() or not 0 < int(port) < 65536:
            raise ValueError("SSH port must be a number like 22.")
        role = str(body.get("role") or READ_ONLY)
        if role not in (READ_ONLY, *ROLES):
            raise ValueError(f"Role must be one of: {READ_ONLY}, {', '.join(ROLES)}.")
        entry = {"name": name, "host": host, "user": str(body.get("user") or "").strip() or "lanxang-updates",
                 "port": int(port)}
        if role != READ_ONLY:                   # a window or idle rules set by hand stay
            entry["apply"] = {**(previous.get("apply") or {}), "role": role}
        if previous.get("note"):                # written on Servers > Updates
            entry["note"] = previous["note"]
        others.append(entry)
    settings = {"updates": {"hosts": others or None}}
    if not local.locked(("updates", "enabled")):
        _put(settings, ("updates", "enabled"), True if others else None)
    if not local.locked(("updates", "apply", "enabled")):
        _put(settings, ("updates", "apply", "enabled"), True if any(h.get("apply") for h in others) else None)

    return settings, {}


def _changes(card, body, off=False):
    """(settings patch, secrets) a Save (or Turn off) of this card would write; locked fields are left alone."""

    if card == "updates":
        return _update_host_changes(body, off)
    settings, secrets = _switch_changes(body, off) if card == "switches" else _field_changes(card, body, off)
    for path in ENABLES.get(card, ()):
        if not local.locked(path):
            _put(settings, path, None if off else True)
    if card in WIRING_CARDS and not local.locked(("wiring", "enabled")):
        merged = local._merge(local.read_settings(), settings)       # the cabling scan runs while either is set
        wanted = _get(merged, ("wiring", "switches")) or _get(merged, ("wiring", "unifi", "enabled"))
        _put(settings, ("wiring", "enabled"), True if wanted else None)

    return settings, secrets


def _field_changes(card, body, off):

    settings, secrets = {}, {}
    for field in CARDS[card][2]:
        if _locked(field) or (field.kind == "secret" and _from_env(field.secret)):
            continue
        value = None if off else body.get(field.key)
        if field.kind == "lines":
            old = _webhook_names()
            if off or (value is not None and str(value).strip()):
                urls = [] if off else [u.strip() for u in str(value).splitlines() if u.strip()]
                for url in urls:
                    if not re.match(r"^https?://", url):
                        raise ValueError(f"not a web address: {url[:40]}")
                names = [f"{field.secret}{i}" for i in range(1, len(urls) + 1)]
                secrets.update({name: None for name in old}, **dict(zip(names, urls)))
                _put(settings, field.path, ["${%s}" % n for n in names] or None)
            continue
        if field.kind == "secret":
            if off:
                secrets[field.secret] = None
                if field.path:
                    _put(settings, field.path, None)
            elif value:
                secrets[field.secret] = str(value)
                if field.path:
                    _put(settings, field.path, "${%s}" % field.secret)
            continue
        if value is None and not off:
            continue
        if off:
            value = None
        elif field.kind == "bool":
            value = bool(value)
        elif field.kind == "number":
            if str(value).strip() == "":
                value = None
            elif not str(value).strip().isdigit():
                raise ValueError(f"{field.label} must be a number")
            else:
                value = int(value)
        elif field.kind == "list":
            value = [part.strip() for part in str(value).split(",") if part.strip()] or None
        else:
            value = str(value).strip() or None
            if field.kind == "select" and value not in field.options:
                raise ValueError(f"{field.label} must be one of: {', '.join(field.options)}")
        _put(settings, field.path, value)      # None (an emptied field) removes it: the default applies

    return settings, secrets


def _candidate(card, body):
    """The config these unsaved values would give, with their secrets visible only to this check."""

    settings, secrets = _changes(card, body)
    environ = {**os.environ, **{name: value for name, value in secrets.items() if value}}
    for name, value in secrets.items():
        if value is None:
            environ.pop(name, None)

    return build_config(local._merge(local.read_settings(), settings), environ), environ


def _test_ai(config, environ):

    intelligence = config.intelligence
    if intelligence.provider == "none":
        return False, "No AI selected — choose ollama or anthropic first."
    if intelligence.provider == "ollama":
        url = intelligence.ollama_host.rstrip("/") + "/api/tags"
        with urllib.request.urlopen(url, timeout=8) as response:
            models = [m.get("name", "") for m in json.load(response).get("models", [])]
        if not models:
            return False, "Ollama answered but has no models — run: ollama pull qwen3:8b"
        if intelligence.model not in models and f"{intelligence.model}:latest" not in models:
            return False, f"Ollama is reachable, but {intelligence.model or 'no model'} isn't installed. " \
                          f"It has: {', '.join(models[:8])}"
        return True, f"Connected to Ollama: {intelligence.model} is installed ({plural(len(models), 'model')})."

    import anthropic

    key = environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        return False, "Enter an Anthropic API key."
    try:
        ids = [model.id for model in anthropic.Anthropic(api_key=key).models.list(limit=100, timeout=10).data]
    except anthropic.AuthenticationError:
        return False, "Anthropic refused the key — check it, or create a new one in the Anthropic Console."
    if intelligence.model and intelligence.model not in ids:
        return False, f"The key works, but model {intelligence.model} isn't available to it. " \
                      f"Available: {', '.join(ids[:6])}"
    return True, "The key works" + (f" and {intelligence.model} is available." if intelligence.model else ".")


def _test_network(card, body, config, environ):

    from lanxang.wiring import WiringError

    try:
        if card == "switches":
            from lanxang.wiring.snmp import probe_switch
            name = str(body.get("name") or "").strip()
            switch = next((s for s in config.wiring.switches if s.name == name), None)
            if switch is None:
                return False, f"No switch named {name or '(blank)'} — names: " \
                              f"{', '.join(s.name for s in config.wiring.switches) or 'none yet'}"
            sys_name, description = probe_switch(switch, environ, config.wiring.timeout)
            return True, f"Connected to {sys_name or switch.host}" + (f": {description[:90]}" if description else ".")
        if card == "unifi":
            from lanxang.wiring.unifi import _session
            if not config.wiring.unifi.url:
                return False, "Enter the console address."
            devices = _session(config.wiring.unifi, environ, config.wiring.timeout, None,
                               lambda get: get("stat/device"))
            return True, f"Signed in: the console reports {len(devices)} UniFi device{'s' * (len(devices) != 1)}."
    except WiringError as error:
        return False, str(error)

    from lanxang.proxmox.client import connect

    proxmox = config.proxmox
    if not (proxmox.host and proxmox.user and proxmox.token_name and proxmox.token_value):
        return False, "Enter the host, user, token ID and token secret."
    from proxmoxer.core import AuthenticationError, ResourceException
    from requests.exceptions import RequestException

    api = connect(proxmox.host, proxmox.user, token_name=proxmox.token_name, token_value=proxmox.token_value,
                  verify_ssl=proxmox.verify_ssl)
    if api is None:
        return False, "Couldn't set up the Proxmox connection — check the host."
    try:
        version = api.version.get().get("version", "?")
        nodes = api.nodes.get()
    except (AuthenticationError, ResourceException) as error:
        if getattr(error, "status_code", 401) in (401, 403):
            return False, "Proxmox refused the token — check the user, token ID and secret, and that the token " \
                          "has the PVEAuditor role."
        return False, f"Proxmox answered with an error: {error}"
    except RequestException as error:
        if "SSL" in type(error).__name__ or "certificate" in str(error).lower():
            return False, "Proxmox's certificate isn't trusted — untick the certificate check for its self-signed one."
        return False, f"No answer from Proxmox at {proxmox.host}:8006 — check the host and that it's on."
    return True, f"Connected: Proxmox VE {version}, {len(nodes)} node{'s' * (len(nodes) != 1)}."


def _destination(card, config, body):
    """Where this card's secrets get sent: the switch's address, or the card's host/URL field."""

    if card == "switches":
        name = str(body.get("name") or "").strip()
        return next((s.host for s in config.wiring.switches if s.name == name), None)
    field = next((f for f in CARDS[card][2] if f.key in ("host", "url") and f.path), None)

    return _get(config.model_dump(), field.path) if field else None


def _secrets_for_new_place(card, body, config):
    """Labels of saved secrets this Test would send to an address they weren't saved for - they must be typed again,
    or a changed host would receive the stored password (anyone signed in could aim it at a box they control)."""

    if card == "ai" or _destination(card, config, body) == _destination(card, load_config(), body):
        return []
    from lanxang.wiring import env_key
    fields = [f for f in CARDS[card][2] if f.kind == "secret"]
    name = env_key(str(body.get("name") or "").strip()) if card == "switches" else ""

    saved = local.secret_names()
    # ponytail: only Setup-page secrets; a .env one can't be retyped here, so it would block the Test for good
    return [f.label for f in fields if not body.get(f.key) and f.secret.format(name) in saved]


def _test(card, body):

    from lanxang import notify
    from lanxang.alerts import remote_test

    if card == "switches" and local.locked(("wiring", "switches")):    # test the config file's switch by name
        config, environ = load_config(), dict(os.environ)
    else:
        config, environ = _candidate(card, body)
        retype = _secrets_for_new_place(card, body, config)
        if retype:
            return False, f"The address changed — type the {' and '.join(retype).lower()} again to test it there."
    if card in ("switches", "unifi", "proxmox"):
        return _test_network(card, body, config, environ)
    if card == "updates":
        from lanxang.updates.collect import check_ssh
        name = str(body.get("name") or "").strip()
        host = next((h for h in config.updates.hosts if h.name == name), None)
        if host is None:
            return False, f"No machine named {name or '(blank)'} — names: " \
                          f"{', '.join(h.name for h in config.updates.hosts) or 'none yet'}"
        payload, error = check_ssh(host)
        if error:
            return False, f"{host.name} ({host.user}@{host.host}): {error}"
        message = f"{host.name} answered: {json.dumps(payload)}"
        if host.apply is None:
            return True, message
        ok, pinned = update_apply.check_pinned(host)
        return ok, f"{message} — {pinned}"
    if card == "ups":
        from lanxang.monitoring.ups import STATES, fetch, summarize
        if not config.ups.host:
            return False, "Enter the UPS server address."
        try:
            upses = fetch(config.ups.host, config.ups.port, config.ups.timeout, config.ups.name)
        except OSError as error:
            return False, (f"No answer from {config.ups.host}:{config.ups.port} — check the address, that the "
                           f"network UPS server is on and allows this machine ({error}).")
        return True, "Connected: " + "; ".join(
            f"{name} {STATES[info['state']]}" + (f", {info['charge']:.0f}% charged" if info["charge"] is not None else "")
            for name, info in ((name, summarize(v)) for name, v in upses.items())) + "."
    if card == "dnsfilter":
        from lanxang.monitoring.dnsfilter import DnsFilterError, fetch
        try:
            info = fetch(config.dns_filter, environ)
        except DnsFilterError as error:
            return False, str(error)
        return True, (f"Connected: {info['kind']}, ad blocking {'on' if info['blocking'] else 'OFF'}, "
                      f"{info['queries'] or 0:,} DNS questions, {info['blocked'] or 0:,} blocked.")
    if card == "router":
        from lanxang.devices.router import RouterError, fetch
        try:
            clients = fetch(config.router, environ)
        except RouterError as error:
            return False, str(error)
        named = sum(bool(c["hostname"]) for c in clients)
        return True, (f"Connected: {len(clients)} DHCP lease(s), {named} with a name, "
                      f"{sum(bool(c['wifi']) for c in clients)} on Wi-Fi.")
    if card == "homeassistant":
        from lanxang.monitoring.homeassistant import HomeAssistantError, fetch
        try:
            info = fetch(config.homeassistant, environ)
        except HomeAssistantError as error:
            return False, str(error)
        return True, (f"Connected: Home Assistant {info['version']}, {plural(len(info['offline']), 'device')} offline, "
                      f"{plural(len(info['batteries']), 'low battery', 'low batteries')}, {plural(len(info['updates']), 'update')} waiting.")
    if card == "nas":
        from lanxang.monitoring.nas import NasError, fetch
        try:
            info = fetch(config.nas, environ)
        except NasError as error:
            return False, str(error)
        unhealthy = [p["name"] for p in info["pools"] if p["health"] not in ("ONLINE", "NORMAL")]
        return True, (f"Connected: {info['kind']}, {len(info['pools'])} pool(s), {len(info['disks'])} disk(s)"
                      + (f"; not healthy: {', '.join(unhealthy)}." if unhealthy else ", all pools healthy."))
    if card == "speedtest":
        from lanxang.monitoring.speedtest import measure
        try:
            result = measure()
        except (OSError, ValueError) as error:
            return False, f"Couldn't reach Cloudflare's speed test: {error}"
        return True, f"Download {result['down']} Mb/s, upload {result['up']} Mb/s, ping {result['ping']} ms."
    if card == "internet":
        from lanxang.posture.internet_view import lookup
        from lanxang.posture.store import PostureStore
        ip = ((PostureStore().statuses().get("public_ip") or {}).get("detail") or {}).get("ip")
        if not ip:
            return False, "Lanxang doesn't know your public IP yet — turn on posture collection (posture.enabled)."
        found = lookup(ip, config.posture.internet_view_url)
        if not found["ok"]:
            return False, f"Couldn't reach Shodan: {found['error']}"
        if not found["known"]:
            return True, f"Shodan knows nothing about {ip}."
        return True, f"Shodan sees {plural(len(found['ports']), 'open port')} on {ip}" + (
            f": {', '.join(map(str, found['ports']))}." if found["ports"] else ".")
    if card == "investigate":
        if not config.investigate.url:
            return False, "Enter the address."
        return True, "Looks right. Save it, then try the button on an alert or a device."
    alerts = config.notify

    def send(channel):
        return remote_test.send({channel: alerts.model_dump(mode="json")[channel]}, notify.test_text(config.display))

    if card == "summary":
        if not alerts.daily_summary:
            return False, "Enter a time like 08:00."
        return True, (f"Looks right: sent daily from {alerts.daily_summary} {alerts.timezone or 'UTC'}, when something "
                      "changed.")
    if card == "signal":
        if not (alerts.signal.url and alerts.signal.number and alerts.signal.recipients):
            return False, "Enter the address, the number it sends from and at least one recipient."
        ok, error = send("signal")
        if not ok:
            return False, (f"Couldn't send: {error}. Alerts are sent from this machine's own network, so a container's "
                           "name doesn't work here: publish its port and use an address like http://127.0.0.1:8080.")
        return True, f"Sent to {plural(len(alerts.signal.recipients), 'recipient')} — check Signal."
    if card == "ntfy":
        if not (alerts.ntfy.url and alerts.ntfy.topic):
            return False, "Enter the server and topic."
        ok, error = send("ntfy")
        if not ok:
            return False, f"Couldn't send: {error}"
        return True, f"Sent — it should appear on every device subscribed to {alerts.ntfy.topic}."
    if card == "webhooks":
        if not alerts.webhooks:
            return False, "Enter at least one webhook URL."
        ok, error = send("webhooks")
        if not ok:
            return False, f"Couldn't send: {error}"
        return True, f"Sent to {len(alerts.webhooks)} webhook{'s' * (len(alerts.webhooks) != 1)}."
    if card == "email":
        if not (alerts.email.host and alerts.email.to):
            return False, "Enter the SMTP server and at least one address to send to."
        ok, error = send("email")
        if not ok:
            return False, f"Couldn't send: {error}"
        return True, f"Sent to {', '.join(alerts.email.to)} — check the inbox (and spam)."

    return _test_ai(config, environ)


def handle_post(path, body):
    """(status, payload) for POST /api/settings/<card>/<test|save|off>, or None when the path isn't ours."""

    match = ACTIONS.match(path)
    if not match:
        return None
    card, action = match.groups()
    if card == "gear" and action == "save":
        gear = body.get("gear") if isinstance(body, dict) else None
        keys = {key for key, *_ in GEAR}
        if not isinstance(gear, list) or not set(gear) <= keys:
            return 400, {"error": "unknown gear"}
        local.save_settings({"setup": {"gear": sorted(set(gear))}})
        return 200, {"ok": True}
    if card == "display" and action == "save":
        return _save_display(body)
    if card not in CARDS:
        return 404, {"error": "no such setting"}
    body = body if isinstance(body, dict) else {}

    if action == "dismiss":
        return _dismiss(card, body)
    if action in ("install", "revoke"):
        return _update_rights(action, body) if card == "updates" else (404, {"error": "no such setting"})
    try:
        if action == "test":
            try:
                ok, message = _test(card, body)
            except ValueError:
                raise
            except Exception as error:      # couldn't reach it: say why, plainly
                ok, message = False, f"Couldn't connect: {getattr(error, 'reason', None) or error}"
            return (200 if ok else 400), ({"ok": True, "message": message} if ok else {"error": message})
        settings, secrets = _changes(card, body, off=action == "off")
        build_config(local._merge(local.read_settings(), settings),
                     {**os.environ, **{name: value for name, value in secrets.items() if value}})
    except ValidationError as error:
        problem = error.errors()[0]
        return 400, {"error": f"{'.'.join(map(str, problem['loc']))}: {problem['msg']}"}
    except ValueError as error:
        return 400, {"error": str(error)}

    if secrets:
        local.save_secrets(secrets)
    if settings:
        local.save_settings(settings)
    if card == "internet" and action == "off":       # resolve its alerts and drop the last answer right away
        from lanxang.clock import utcnow
        from lanxang.posture.internet_view import turn_off
        from lanxang.posture.store import PostureStore
        turn_off(PostureStore(), utcnow())
    elif card == "internet":                         # new expected ports apply to the last answer now, no lookup
        from lanxang.clock import utcnow
        from lanxang.posture.internet_view import reassess
        from lanxang.posture.store import PostureStore
        reassess(load_config(), PostureStore(), utcnow())

    return 200, {"ok": True, "message": "Turned off." if action == "off" else "Saved."}


def _save_display(body):
    """Preferences > Time & date: clock, time_zone, date_format into display: (the config file's values still win)."""

    from lanxang.config.models import DisplayConfig, zone_problem

    body = body if isinstance(body, dict) else {}
    fields = {key: body[key] for key in DisplayConfig.model_fields if key in body}
    if not fields or not all(isinstance(value, str) for value in fields.values()):
        return 400, {"error": "Send clock, time_zone and date_format."}
    if "time_zone" in fields and zone_problem(fields["time_zone"].strip()):
        return 400, {"error": zone_problem(fields["time_zone"].strip())}
    try:
        chosen = DisplayConfig(**fields)
    except ValidationError as error:
        return 400, {"error": str(error.errors()[0]["msg"]).removeprefix("Value error, ")}
    current = load_config().display
    pinned = [key for key in fields if local.locked(("display", key)) and getattr(chosen, key) != getattr(current, key)]
    if pinned:
        return 400, {"error": f"display.{pinned[0]} is set in {config_name()} — change it there."}
    local.save_settings({"display": {key: getattr(chosen, key) for key in fields}})

    return 200, {"ok": True, "message": "Saved.", "display": load_config().display.model_dump()}


def _dismiss(card, body):
    """'Don't ask': never suggest this address (or MAC) for a login again."""

    key = str(body.get("ip") or "").strip().lower()
    if card != "switches" or not re.fullmatch(r"[0-9a-f.:]{3,39}", key):
        return 400, {"error": "Nothing to dismiss."}
    if local.locked(("wiring", "not_managed")):
        return 400, {"error": f"wiring.not_managed is set in {config_name()} — add it there."}
    current = _get(local.read_settings(), ("wiring", "not_managed")) or []
    if key not in current:
        local.save_settings({"wiring": {"not_managed": current + [key]}})

    return 200, {"ok": True, "message": "Won't suggest it again."}


def _found_html(suggested):

    if not suggested:
        return ""
    rows = "".join(
        f'<li><b>{_esc(entry["name"])}</b> {_esc(entry["ip"])} <span class="muted">— {_esc("; ".join(entry["why"]))}'
        f'</span><br><button data-use="{_esc(entry["ip"])}" data-name="{_esc(entry["suggested_name"])}">Use</button> '
        f'<button data-dismiss="{_esc(entry["ip"])}">Don\'t ask</button></li>'
        for entry in suggested)

    return f'<div class="found"><p><b>Found on your network</b> — these could show their ports with a login:</p><ul>{rows}</ul></div>'


def _field_html(card, field, config):

    name = f"{card}-{field.key}"
    locked = _locked(field)
    note = f' <span class="lock">set in {config_name()}</span>' if locked else ""
    disabled = " disabled" if locked else ""
    value = _get(config.model_dump(), field.path) if field.path else None

    if field.kind == "secret" and "{}" in field.secret:     # per-switch: named by the switch
        return (f'<label for="{name}">{_esc(field.label)}</label><input id="{name}" name="{field.key}" '
                f'type="password" autocomplete="new-password" placeholder="blank keeps a saved switch\'s passphrase">')
    if field.kind == "secret":
        env = _from_env(field.secret)
        saved = field.secret in local.secret_names() or env or (locked and value)
        placeholder = "set in .env" if env else "saved — leave blank to keep it" if saved else "not set"
        return (f'<label for="{name}">{_esc(field.label)}{note}</label>'
                f'<input id="{name}" name="{field.key}" type="password" autocomplete="new-password" '
                f'placeholder="{_esc(placeholder)}"{" disabled" if env or locked else ""}>')
    if field.kind == "password":                              # used once by an action, never saved or shown
        return (f'<label for="{name}">{_esc(field.label)}</label><input id="{name}" name="{field.key}" '
                f'type="password" autocomplete="off">')
    if field.kind == "lines":
        count = len(value or [])
        placeholder = (f"{count} saved — paste new ones to replace them" if count else "https://discord.com/api/webhooks/...")
        return (f'<label for="{name}">{_esc(field.label)}{note}</label>'
                f'<textarea id="{name}" name="{field.key}" placeholder="{_esc(placeholder)}"{disabled}></textarea>')
    if field.kind == "bool":
        return (f'<label><input type="checkbox" name="{field.key}"{" checked" if value else ""}{disabled}> '
                f'{_esc(field.label)}{note}</label>')
    if field.kind == "select":
        options = "".join(f'<option{" selected" if option == value else ""}>{_esc(option)}</option>'
                          for option in field.options)
        return f'<label for="{name}">{_esc(field.label)}{note}</label><select id="{name}" name="{field.key}"{disabled}>{options}</select>'
    shown = ", ".join(map(str, value or [])) if field.kind == "list" else "" if value is None else value
    kind = "number" if field.kind == "number" else "text"

    return (f'<label for="{name}">{_esc(field.label)}{note}</label>'
            f'<input id="{name}" name="{field.key}" type="{kind}" value="{_esc(shown)}" '
            f'placeholder="{_esc(field.hint)}" size="40"{disabled}>')


def _on(card, config):

    alerts = config.notify
    return {"signal": bool(alerts.signal.url), "ntfy": bool(alerts.ntfy.url and alerts.ntfy.topic), "webhooks": bool(alerts.webhooks),
            "email": bool(alerts.email.host and alerts.email.to),
            "summary": bool(alerts.daily_summary),
            "ai": config.intelligence.provider != "none", "switches": bool(config.wiring.switches),
            "unifi": config.wiring.unifi.enabled, "proxmox": config.proxmox.enabled, "ups": config.ups.enabled,
            "dnsfilter": config.dns_filter.enabled, "nas": config.nas.enabled,
            "homeassistant": config.homeassistant.enabled, "router": config.router.enabled,
            "internet": config.posture.internet_view, "speedtest": config.internet.speed_test,
            "updates": config.updates.enabled, "investigate": bool(config.investigate.url)}[card]


def _host(url):

    return re.sub(r"^\w+://|/.*$", "", url or "")


def _status(card, config):
    """The short line beside a folded card's name: what it's connected to, or '' when off."""

    if not _on(card, config):
        return ""
    alerts = config.notify
    return {"signal": plural(len(alerts.signal.recipients), "recipient"), "ntfy": f"topic {alerts.ntfy.topic}", "webhooks": plural(len(alerts.webhooks), "webhook"),
            "email": alerts.email.host, "summary": f"daily at {alerts.daily_summary}",
            "ai": f"{config.intelligence.provider} {config.intelligence.model}".strip(),
            "switches": plural(len(config.wiring.switches), "switch", "switches"),
            "unifi": _host(config.wiring.unifi.url), "proxmox": config.proxmox.host, "ups": config.ups.host,
            "dnsfilter": _host(config.dns_filter.url), "nas": _host(config.nas.url),
            "homeassistant": _host(config.homeassistant.url), "router": _host(config.router.url),
            "internet": "checked daily", "speedtest": "daily at 04:00",
            "updates": plural(len(config.updates.hosts), "machine"),
            "investigate": config.investigate.name or _host(config.investigate.url)}[card]


GROUPS = (("Alerts", ("signal", "ntfy", "webhooks", "email", "summary")), ("Your network gear", HARDWARE_CARDS),
          ("Extras", ("ai", "speedtest", "updates", "internet", "investigate")))


SCRIPT = """
<script>
const fill = (ip, name) => {
  const form = document.querySelector('form[data-card="switches"]');
  if (!form) return;
  form.closest("section").hidden = false;
  form.closest("details").open = true;
  form.elements.host.value = ip;
  if (name && !form.elements.name.value) form.elements.name.value = name;
  form.elements.name.focus();
  form.scrollIntoView({block: "center"});
};
// Show only the login fields the chosen SNMP version uses (v2c: a community; v3: user + passphrases).
const snmpVersion = document.getElementById("switches-version");
const showVersion = () => {
  const v2 = snmpVersion && snmpVersion.value === "2c";
  for (const key of ["community", "snmp_user", "priv", "auth", "priv_pass"]) {
    const input = document.getElementById("switches-" + key);
    const label = input && document.querySelector('label[for="switches-' + key + '"]');
    const hide = (key === "community") !== v2;
    if (input) { input.hidden = hide; input.disabled = hide; }
    if (label) label.hidden = hide;
  }
};
if (snmpVersion) { snmpVersion.addEventListener("change", showVersion); showVersion(); }
// "What's on your network?": show the hardware cards for what's ticked, save the ticks.
const gearBoxes = [...document.querySelectorAll("#gear input[type=checkbox]")];
const hardware = ["switches", "unifi", "proxmox", "ups", "dnsfilter", "nas", "homeassistant", "router"];
const showGear = () => {
  const want = new Set(gearBoxes.filter((box) => box.checked).flatMap((box) => box.dataset.cards.split(" ")));
  for (const card of hardware) {
    const section = document.getElementById(card);
    if (section && !section.querySelector(".badge.on")) section.hidden = !want.has(card);
  }
  const plain = document.querySelector(".gear-plain");
  if (plain) plain.hidden = !(gearBoxes.some((b) => b.checked) && want.size === 0);
};
for (const box of gearBoxes) box.addEventListener("change", () => {
  showGear();
  fetch("/api/settings/gear/save", {method: "POST", credentials: "same-origin",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({gear: gearBoxes.filter((b) => b.checked).map((b) => b.value)})});
});
showGear();
const linked = location.hash.length > 1 && document.getElementById(location.hash.slice(1));   // /settings#proxmox: open that card
if (linked && linked.matches("section")) {
  linked.hidden = false;
  const fold = linked.querySelector("details");
  if (fold) fold.open = true;
  linked.scrollIntoView();
}
document.getElementById("show-all")?.addEventListener("click", (event) => {
  event.preventDefault();
  for (const card of hardware) { const section = document.getElementById(card); if (section) section.hidden = false; }
});
const wanted = new URLSearchParams(location.search);
if (wanted.get("add")) fill(wanted.get("add"), wanted.get("name"));
document.addEventListener("click", async (event) => {
  const use = event.target.closest("[data-use]"), skip = event.target.closest("[data-dismiss]");
  if (use) { event.preventDefault(); fill(use.dataset.use, use.dataset.name); return; }
  if (skip) {
    event.preventDefault();
    const response = await fetch("/api/settings/switches/dismiss", {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify({ip: skip.dataset.dismiss})});
    if (response.ok) skip.closest("li").remove();
    return;
  }
  const button = event.target.closest("[data-act]");
  if (!button) return;
  event.preventDefault();
  const form = button.closest("form"), status = form.querySelector(".status");
  const body = {};
  for (const el of form.elements) {
    if (!el.name || el.disabled) continue;
    body[el.name] = el.type === "checkbox" ? el.checked : el.value;
  }
  status.className = "status muted";
  status.textContent = {test: "Testing...", install: "Setting the machine up (up to a few minutes)...",
                        revoke: "Revoking..."}[button.dataset.act] || "Saving...";
  try {
    const response = await fetch("/api/settings/" + form.dataset.card + "/" + button.dataset.act, {method: "POST",
      credentials: "same-origin", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    const data = await response.json().catch(() => ({}));
    status.className = "status " + (response.ok ? "ok" : "bad");
    status.textContent = response.ok ? data.message : (data.error || ("Failed: " + response.status +
      (response.status === 401 || response.status === 403 ? " (session expired? reload the page)" : "")));
    if (response.ok && button.dataset.act !== "test") setTimeout(() => location.reload(), 900);
  } catch (error) { status.className = "status bad"; status.textContent = "Request failed: " + error; }
});
</script>
"""

STYLE = """<style>
.setup { display:flex; flex-direction:column; gap:.5rem; margin-bottom:1.2rem; }
h2.group { font-size:.8rem; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin:1.4rem 0 .5rem; }
h2.group:has(+ .setup:not(:has(> .card:not([hidden])))) { display:none; }
.setup > .card, .gear { padding:0; margin:0; }
.setup summary, .gear summary { display:flex; align-items:baseline; gap:.8rem; flex-wrap:wrap; cursor:pointer;
  padding:.75rem 1rem; list-style:none; }
.setup summary::-webkit-details-marker, .gear summary::-webkit-details-marker { display:none; }
.setup summary::before, .gear summary::before { content:"\\25B8"; color:var(--muted); transition:transform .15s; }
details[open] > summary::before { transform:rotate(90deg); }
.setup summary h2, .gear summary h2 { margin:0; padding:0; border:0; font-size:1rem; }
.setup summary .line, .gear summary .line { font-size:.85rem; overflow:hidden; text-overflow:ellipsis; }
.setup summary:hover, .gear summary:hover { background:color-mix(in srgb, var(--accent) 6%, transparent); }
.setup details > .body, .gear details > :not(summary) { margin-left:1rem; margin-right:1rem; }
.setup details > .body { max-width:720px; padding-bottom:1rem; }
.gear details > .gear-plain:last-child, .gear details > .gear-list { margin-bottom:1rem; }
.setup form input[type=text], .setup form input[type=number], .setup form input[type=password],
.setup form select, .setup form textarea { width:100%; box-sizing:border-box; }
.setup .badge { font-size:.75rem; border-radius:999px; padding:1px 8px; margin-left:.4rem; vertical-align:middle;
  border:1px solid var(--line2); color:var(--muted); }
.setup .badge.on { border-color:var(--ok-line); color:var(--green); }
.setup .status { min-height:1.5em; margin:.6rem 0 .2rem; }
.setup .status.ok { color:var(--green); } .setup .status.bad { color:var(--red); }
.setup .lock { font-size:.75rem; border:1px solid var(--line2); border-radius:999px; padding:0 6px; margin-left:.3rem; }
.setup input:disabled, .setup select:disabled, .setup textarea:disabled { opacity:.55; cursor:not-allowed; }
.setup .told { font-size:.85em; color:var(--muted); margin-top:1rem; }
.setup .told summary { cursor:pointer; }
.setup .told pre { white-space:pre-wrap; margin:.4rem 0; }
.setup .told ul { padding-left:1.1rem; }
.setup .buttons { display:flex; gap:8px; flex-wrap:wrap; justify-content:flex-end; }
.setup .buttons .off { margin-right:auto; }
.setup > .card[hidden] { display:none; }
.setup .found { border:1px dashed var(--line2); border-radius:8px; padding:.4rem .8rem; margin-bottom:.6rem; }
.gear-list { display:grid; grid-template-columns:repeat(auto-fit, minmax(240px, 1fr)); gap:.5rem; margin:.6rem 0; }
.gear-item { display:flex; gap:.6rem; align-items:flex-start; border:1px solid var(--line2); border-radius:8px;
  padding:.55rem .7rem; cursor:pointer; }
.gear-item:has(input:checked) { border-color:var(--accent); background:color-mix(in srgb, var(--accent) 10%, transparent); }
.gear-item input { margin-top:.25rem; } .gear-item small { display:block; color:var(--muted); }
.gear-item em { font-style:normal; font-size:.7rem; color:var(--green); border:1px solid var(--ok-line); border-radius:999px;
  padding:0 6px; margin-left:.4rem; }
.gear { margin-bottom:.4rem; }
.setup pre { white-space:pre-wrap; word-break:break-all; font-size:.75rem; margin:.3rem 0 .6rem; }
.setup .found ul { margin:.3rem 0; padding-left:1rem; } .setup .found li { margin:.3rem 0; }
""" + advisor_page.STYLE + "</style>"


def _updates_html(config):
    """The machines listed, and how to set one up: one command to paste (read-only, or install updates too), the
    password route below, or by hand."""

    from lanxang.updates.collect import INSTALL, authorized_keys_line, public_key

    where = f" (from {config_name()})" if local.locked(("updates", "hosts")) else ""
    listed = "".join(f"<li><b>{_esc(h.name)}</b> {_esc(h.user)}@{_esc(h.host)}"
                     + (f":{h.port}" if h.port != 22 else "")
                     + (f" — installs updates ({_esc(h.apply.role)})" if h.apply else " — read only")
                     + f"{where}</li>" for h in config.updates.hosts)
    read = public_key()
    keys = {public_key(h) for h in config.updates.hosts if h.identity_file} or {read}
    lines = "".join(f"<pre><code>{_esc(authorized_keys_line(key))}</code></pre>" for key in sorted(keys, key=str))
    commands = ""
    if read:
        write = update_apply.apply_key()
        commands = ("<p><b>Read only</b> — paste on the machine, as a user who can sudo:</p>"
                    f"<pre><code>{_esc(update_apply.setup_command(read))}</code></pre>"
                    + (f"<p><b>Install updates too</b> (pick a role below):</p><pre><code>"
                       f"{_esc(update_apply.setup_command(read, write))}</code></pre>" if write else ""))

    return ((f'<ul class="saved">{listed}</ul>' if listed else "") + commands
            + "<p>Or fill in the admin user and password below and press <b>Set up with password</b>. Then Save the "
              "machine and Test.</p>"
            "<details><summary class=\"muted\">Read-only access by hand</summary>"
            "<p><b>1.</b> Install the script on the machine:</p>"
            f"<pre><code>{_esc(INSTALL)}</code></pre>"
            "<p><b>2.</b> Add this line to <code>~/.ssh/authorized_keys</code> of the user Lanxang signs in as:</p>"
            + lines + "</details>")


def _updates_buttons(config):

    revoke = ('<button class="danger off" data-act="revoke">Revoke install rights</button>'
              if any(h.apply for h in config.updates.hosts) else "")
    return revoke + '<button data-act="install">Set up with password</button>'


def _update_rights(action, body):
    """Set up with password (then save the machine) or revoke a machine's install rights. (status, payload)."""

    from lanxang.updates.collect import public_key

    name = str(body.get("name") or "").strip()
    if action == "revoke":
        host = next((h for h in load_config().updates.hosts if h.name == name), None)
        if host is None or host.apply is None:
            return 400, {"error": f"{name or '(blank)'} isn't a machine Lanxang installs updates on."}
        _, error = update_apply.call(host, "revoke")
        if error:
            return 400, {"error": f"{name}: {error}. On the machine, run: curl -fsSL {update_apply.SETUP_URL} "
                                  "| sudo sh -s -- --remove-apply"}
        if local.locked(("updates", "hosts")):
            return 200, {"ok": True, "message": f"Install rights removed on {name}. Remove its apply: block in "
                                                f"{config_name()} too."}
        settings, _ = _update_host_changes({"name": name, "host": host.host, "user": host.user, "port": host.port,
                                            "role": READ_ONLY}, False)
        local.save_settings(settings)
        return 200, {"ok": True, "message": f"Install rights removed on {name}; it stays on the read-only list."}

    locked = local.locked(("updates", "hosts"))
    try:
        settings = None if locked else _update_host_changes(body, False)[0]
        port = int(str(body.get("port") or "").strip() or "22")
    except ValueError as error:
        return 400, {"error": str(error)}
    read = public_key()
    if not read:
        return 400, {"error": "ssh-keygen isn't installed on this machine"}
    write = update_apply.apply_key() if str(body.get("role") or READ_ONLY) != READ_ONLY else None
    ok, message = update_apply.install_with_password(str(body.get("host") or "").strip(), port,
                                                     str(body.get("admin_user") or ""),
                                                     str(body.get("admin_password") or ""), read, write)
    if not ok:
        return 400, {"error": message}
    if locked:
        return 200, {"ok": True, "message": f"{message} The machines are set in {config_name()} — add it there."}
    local.save_settings(settings)
    return 200, {"ok": True, "message": f"{message} Saved."}


def _ai_failing_html(config):

    from lanxang.intelligence import health

    failing = health.failing() if config.intelligence.provider != "none" else None
    if not failing:
        return ""
    return (f'<p role="status" style="color:var(--warn-text)"><b>The model isn\'t giving usable answers</b> - {failing[0]} tries in a row '
            f'failed. Alerts still arrive, without a summary. Last problem: {_esc(failing[1])}</p>')


def _ai_told_html(config):
    """
    Read-only "What the AI is told": the exact instructions and tool list the models get, so
    nothing about them is hidden. Read from the same constants and build_tools() the chat uses,
    so this can't drift from what is really sent.
    """

    from lanxang.intelligence import analyst
    from lanxang.intelligence.providers.base import CHAT_SYSTEM_PROMPT
    from lanxang.intelligence.tools import build_tools

    try:
        tools = "<ul>" + "".join(
            f"<li><b>{_esc(tool.name.replace('_', ' '))}</b> - {_esc(tool.description)}</li>"
            for tool in build_tools(config).values()) + "</ul>"
    except Exception as error:
        tools = f"<p>Could not list tools: {_esc(error)}</p>"

    return (
        '<details class="told"><summary>What the AI is told</summary>'
        "<p><b>Chat instructions</b></p>"
        f"<pre>{_esc(CHAT_SYSTEM_PROMPT)}</pre>"
        "<p>When notes are set up, your pinned notes and the note sections that match a question are "
        "added to that question.</p>"
        "<p><b>Lookups the chat can make</b> (every tool only reads; nothing is changed without your Approve)</p>"
        + tools
        + "<p><b>Security analyst</b> uses no tools. It gets only the alert facts and these instructions:</p>"
        f"<pre>{_esc(analyst.PROMPT)}</pre></details>")


def render_settings_page():

    from lanxang.wiring import suggest

    config = load_config()
    suggested = suggest.current()
    detected = _detected(config)
    saved_gear = (local.read_settings().get("setup") or {}).get("gear")
    chosen = set(saved_gear) if isinstance(saved_gear, list) else detected
    wanted = {card for key, *_, cards in GEAR if key in chosen for card in cards}
    cards = {}
    for card, (title, intro, fields) in CARDS.items():
        on = _on(card, config)
        hidden = card in HARDWARE_CARDS and card not in wanted and not on
        saved = _found_html(suggested) if card == "switches" else _updates_html(config) if card == "updates" else ""
        if card == "switches" and config.wiring.switches:
            where = f" (from {config_name()})" if local.locked(("wiring", "switches")) else ""
            saved += '<ul class="saved">' + "".join(
                f"<li><b>{_esc(s.name)}</b> {_esc(s.host)} — "
                + (f"SNMPv2c (community){where}</li>" if s.version == "2c" else f"user {_esc(s.snmp_user)}, {s.priv}{where}</li>")
                for s in config.wiring.switches) + "</ul>"
        status = _status(card, config)
        cards[card] = (
            f'<section class="card" id="{card}"{" hidden" if hidden else ""}><details><summary><h2>{_esc(title)}'
            f'<span class="badge{" on" if on else ""}">{"on" if on else "off"}</span></h2>'
            + (f'<span class="line muted">{_esc(status)}</span>' if status else "") + '</summary>'
            f'<div class="body"><p class="muted">{_esc(intro)}</p>{saved}<form data-card="{card}">'
            + "".join(_field_html(card, field, config) for field in fields) +
            '<p class="status muted" role="status"></p><div class="buttons">'
            + (f'<button class="danger off" data-act="off">{OFF_LABELS.get(card, "Turn off")}</button>'
               if on else "")
            + (_updates_buttons(config) if card == "updates" else "")
            + f'<button data-act="test">{"Send test" if card in ("signal", "ntfy", "webhooks", "email") else "Test"}</button>'
            '<button class="primary" data-act="save">Save</button></div></form>'
            + (_ai_failing_html(config) + advisor_page.panel_html(config) + _ai_told_html(config) if card == "ai" else "") + '</div></details></section>')
    groups = "".join(f'<h2 class="group">{_esc(name)}</h2><div class="setup">' + "".join(cards[c] for c in members) + "</div>"
                     for name, members in GROUPS)

    body = (STYLE + '<p class="muted">Changes here take effect within a minute, no restart. Anything set in '
            f'{config_name()} or .env stays read-only here — edit it there. Passwords and keys are stored privately '
            'on this machine and never shown again.</p>' + _gear_html(chosen, detected, isinstance(saved_gear, list)) + groups +
            '<p class="muted"><a href="#" id="show-all">Show every integration</a></p>' + SCRIPT
            + "<script>" + advisor_page.SCRIPT + "</script>")

    return render_page("Setup", body, active="settings")
