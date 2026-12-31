"""
Drives of the Linux machines in updates.hosts, for the drives picture and the disk alerts. Read every scan from the
machines that have the drives helper (tools/lanxang-drives, a root timer there that only reads); Lanxang fetches what it
last wrote over the same read-only key as the update status, so it gets no new rights. Proxmox servers read through the
Proxmox API don't need it.

parse() turns the helper's JSON (smartctl, lsblk, /sys, zpool) into the shape the Proxmox scan gives:
{"name", "at", "disks": [...], "zfs": [pools, md arrays too]}.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from lanxang.proxmox.discovery import BAD_SECTOR_IDS, pool_members

SOURCE = "machine-drives"
LIFE_IDS = (202, 231, 233, 177, 173)        # attributes whose normalised value is an SSD's life left, best first
OLD = timedelta(hours=2)                    # the helper writes every 15 minutes: older means it stopped
GONE_AFTER, FORGET_AFTER = timedelta(minutes=20), timedelta(days=7)    # a pool that isn't there any more
KEEP = ("serial", "model", "health", "life", "bad", "crc", "type")          # a sleeping drive keeps what it last said


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _text(value, size=80):
    return str(value).strip()[:size] if isinstance(value, (str, int)) else ""


def _disk(block, smart):

    table = {a.get("id"): a for a in _list(_dict(smart.get("ata_smart_attributes")).get("table"))}
    nvme = _dict(smart.get("nvme_smart_health_information_log"))

    def raw(number):                         # "0", or "35 (Min/Max 20/51)" packed into one large number
        match = re.match(r"\d+", str(_dict(_dict(table.get(number)).get("raw")).get("string") or ""))
        return int(match.group()) if match else None

    kind = "nvme" if str(block.get("name")).startswith("nvme") else "hdd" if block.get("rota") in (True, "1") else "ssd"
    if kind == "hdd" and smart.get("rotation_rate") == 0:       # a USB case often says its SSD turns
        kind = "ssd"
    used = _int(_dict(smart.get("endurance_used")).get("current_percent"))
    used = _int(nvme.get("percentage_used")) if used is None else used
    life = max(0, 100 - used) if used is not None else next(
        (value for i in LIFE_IDS if (value := _int(_dict(table.get(i)).get("value"))) is not None and value <= 100), None)
    counts = [n for i in BAD_SECTOR_IDS if (n := raw(int(i))) is not None]
    passed = _dict(smart.get("smart_status")).get("passed")

    return {"dev": _text(block.get("path") or f'/dev/{block.get("name")}'), "type": kind, "size": _int(block.get("size")),
            "model": _text(smart.get("model_name") or smart.get("scsi_model_name") or block.get("model")).replace("_", " "),
            "serial": _text(smart.get("serial_number") or block.get("serial")),
            "block_serial": _text(block.get("serial")),        # what lsblk calls it: a USB case may give its own number
            "health": {True: "PASSED", False: "FAILED"}.get(passed, ""), "life": None if kind == "hdd" else life,
            "temp": _int(_dict(smart.get("temperature")).get("current")),
            "bad": sum(counts) if counts else _int(nvme.get("media_errors")), "crc": raw(199),
            "asleep": _dict(smart.get("power_mode")).get("name") in ("STANDBY", "SLEEP"), "usb": block.get("tran") == "usb"}


def _below(block):
    """Everything stacked on a drive: partitions, arrays, encrypted and logical volumes."""

    return [item for child in _list(block.get("children")) for item in [child, *_below(child)]]


def _space(blocks):
    """(usable size, used) of the mounted filesystems among these, each counted once; as df counts, without what the
    filesystem keeps for root."""

    mounted = {b.get("path") or b.get("name"): (int(b["fsavail"]) + int(b["fsused"]), int(b["fsused"])) for b in blocks
               if str(b.get("fsavail")).isdigit() and str(b.get("fsused")).isdigit()}
    return sum(s for s, _ in mounted.values()), sum(u for _, u in mounted.values())


def _arrays(blocks, disks, details):
    """Linux software RAID arrays as pools."""

    pools = []
    for name, md in sorted(_dict(details).items()):
        md = _dict(md)
        if str(md.get("metadata")) in ("external:imsm", "external:ddf"):
            continue                              # motherboard RAID: only a holder for the real array, never active itself
        members = [i for i, block in enumerate(blocks) if any(b.get("name") == name for b in _below(block))]
        level, total = _text(md.get("level")), int(md["disks"]) if str(md.get("disks") or "").isdigit() else len(members)
        lost = int(md["degraded"]) if str(md.get("degraded") or "").isdigit() else 0
        spare = {"raid1": total - 1, "raid4": 1, "raid5": 1, "raid6": 2, "raid10": 1}.get(level, 0)
        rebuilding = md.get("sync") in ("recover", "reshape")
        broken = md.get("state") in ("broken", "inactive", "clear") or level in ("raid1", "raid4", "raid5", "raid6") and lost > spare
        size, used = _space([b for i in members for top in _below(blocks[i]) if top.get("name") == name
                             for b in [top, *_below(top)]])
        pools.append({"name": name, "health": "BROKEN" if broken else "DEGRADED" if lost else "ONLINE", "size": size or None,
                      "alloc": used if size else None, "drives": total, "lost": lost, "gone": [], "rebuilding": rebuilding,
                      "lose": None if rebuilding else max(0, spare - lost)})
        for i in members:
            disks[i]["pool"] = name
    return pools


def zpool_tree(lines):
    """`zpool status -P` -> {pool: the tree Proxmox's API gives for it}: indentation says what is inside what."""

    pools, stack, status, reading = {}, [], None, False
    for line in lines:
        text = str(line)
        head = re.match(r"\s*(pool|scan|config|errors):\s*(.*)", text)
        if head:
            word, rest = head.groups()
            reading = word == "config"
            if word == "pool":
                status = pools[rest] = {"name": rest, "children": []}
            elif word == "scan" and status:
                status["scan"] = rest
            continue
        fields = text.split()
        if not reading or not status or not fields or fields[0] == "NAME":
            continue
        depth = len(text) - len(text.lstrip())
        node = {"name": fields[0], "state": fields[1] if len(fields) > 1 else "ONLINE", "children": []}
        while stack and (stack[-1][0] >= depth or stack[-1][2] is not status):
            stack.pop()
        (stack[-1][1] if stack else status)["children"].append(node)
        stack.append((depth, node, status))
    return pools


def _zpools(data, blocks, disks):

    known = [{"devpath": d["dev"], "serial": d["serial"], "wwn": b.get("wwn")} for d, b in zip(disks, blocks)]
    trees = zpool_tree(data.get("zpool_status") if isinstance(data.get("zpool_status"), list) else [])
    pools = []
    for line in data.get("zpool_list") if isinstance(data.get("zpool_list"), list) else []:
        fields = str(line).split("\t")
        if len(fields) != 4 or not fields[1].isdigit() or not fields[2].isdigit():
            continue
        pool = {"name": fields[0][:80], "size": int(fields[1]), "alloc": int(fields[2]), "health": fields[3][:20]}
        if fields[0] in trees:
            pool.update(pool_members(trees[fields[0]], known, disks))
        pools.append(pool)
    return pools


def parse(name, data):
    """The helper's JSON -> a node, or None when it isn't that (no helper there, or it hasn't run yet)."""

    if not isinstance(data, dict) or _int(data.get("at")) is None or not isinstance(data.get("lsblk"), dict):
        return None
    smart = _dict(data.get("smart"))
    blocks = [b for b in _list(data["lsblk"].get("blockdevices")) if b.get("type") == "disk" and _int(b.get("size"))
              and re.match(r"(sd[a-z]+|nvme\d+n\d+)$", str(b.get("name")))][:96]
    paths = set()                                 # a multipath drive is listed once per path to it
    blocks = [b for b in blocks if not (mpath := {c.get("name") for c in _below(b) if c.get("type") == "mpath"}) & paths
              and not paths.update(mpath)]
    disks = [_disk(block, _dict(smart.get(block["name"]))) for block in blocks]
    pools = _arrays(blocks, disks, data.get("md")) + _zpools(data, blocks, disks)
    for block, disk in zip(blocks, disks):
        size, used = _space(_below(block) + [block])
        if not disk.get("pool") and size and size >= 0.8 * disk["size"]:       # one volume that fills the drive
            disk["full"] = round(used / size * 100)
    return {"name": name, "at": datetime.fromtimestamp(data["at"], timezone.utc).replace(tzinfo=None).isoformat(),
            "smart": data.get("smartctl") is True, "disks": disks, "zfs": pools}


def _remember(node, before, now):
    """A drive left asleep, or one that didn't answer, keeps the numbers it last gave (never its temperature). A pool
    that isn't there any more stays: MISSING after a while, forgotten after a week."""

    here = {pool["name"] for pool in node["zfs"]}
    for pool in _list(_dict(before).get("zfs")):
        since = datetime.fromisoformat(pool.get("missing_since") or now.isoformat())
        if pool["name"] not in here and now - since < FORGET_AFTER:
            node["zfs"].append({**pool, "missing_since": since.isoformat(),
                                "health": "MISSING" if now - since >= GONE_AFTER else pool["health"]})

    last = {d.get("block_serial") or d.get("serial"): d for d in _list(_dict(before).get("disks")) if d.get("serial")}
    for disk in node["disks"]:
        if not disk["health"]:
            old = last.get(disk["block_serial"]) or {}
            disk.update({key: old[key] for key in KEEP if old.get(key) not in (None, "")})
    return node


def run(settings, store, now, *, fetch=None, statuses=None, send=None):
    """Read every machine that has the helper, save it, then the pool and disk alerts. Returns {name: node}."""

    from lanxang import notify
    from lanxang.alerts import allowed, issue, report
    from lanxang.monitoring import disks
    from lanxang.updates import UpdateStore
    from lanxang.updates.collect import read_word

    previous = _dict(_dict((store.statuses().get(SOURCE) or {}).get("detail")).get("machines"))
    hosts = settings.updates.hosts if settings.updates.enabled else []
    if not hosts and not previous:
        return {}
    statuses = statuses if statuses is not None else UpdateStore().rows()
    # a Proxmox server's drives already come with the Proxmox scan
    asked = [h for h in hosts if _dict((statuses.get(h.name) or {}).get("payload")).get("drives")
             and not (settings.proxmox.enabled and h.host == settings.proxmox.host)]

    def one(host):
        try:
            return host.name, parse(host.name, json.loads((fetch(host) if fetch else read_word(host, "drives"))))
        except Exception:                         # not reachable now: what it last said stays
            return host.name, None

    with ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(one, asked))
    machines = {}
    for name, node in answers:
        node = _remember(node, previous.get(name), now) if node else previous.get(name)
        if node:
            machines[name] = node

    found, texts = [], []
    for name, node in machines.items():
        was = {p["name"]: p.get("health") for p in _list(_dict(previous.get(name)).get("zfs"))}
        for pool in node["zfs"]:
            key, ok = f"{name}:{pool['name']}", pool["health"] == "ONLINE"
            if not ok:
                found.append(issue("pool", key, f"{name} {pool['name']} is {pool['health']}",
                                   "a drive may have failed or dropped out", href="/overview"))
            if not ok and was.get(pool["name"]) != pool["health"]:        # a second time when it gets worse
                texts.append((key, f"**💽 {name}: {pool['name']} is {pool['health']}**\n• " + (
                    "the machine no longer lists it - check it, or ignore this if you removed it (forgotten in a week)"
                    if pool["health"] == "MISSING" else
                    "a drive may have failed or dropped out - check it and keep your backups current")))
            elif ok and was.get(pool["name"]) not in (None, "ONLINE"):
                texts.append((key, f"**✅ {name}: {pool['name']} is healthy again**"))
    report(SOURCE, found, now, store)
    for key, text in texts:
        message = disks.Text(text, f"{SOURCE}:pool:{key}")
        if allowed(store, message, now):
            if send:
                send(message)
            elif notify.configured(settings.notify):
                notify.send(settings.notify, message)
    disks.run(settings, store, now, list(machines.values()), source="machine-disks", hosts=[h.name for h in asked], send=send)
    store.set_status(SOURCE, not found, {"checked_at": now.isoformat(timespec="seconds"), "machines": machines}, now)
    return machines


def nodes(statuses, now):
    """The saved machines for the pages; "old" = hours since the helper last wrote, when it seems to have stopped."""

    out = []
    for node in _dict(_dict((statuses.get(SOURCE) or {}).get("detail")).get("machines")).values():
        age = now - datetime.fromisoformat(node["at"])
        out.append({**node, "old": int(age.total_seconds() // 3600)} if age > OLD else node)
    return out
