"""
Disk health from Proxmox (read by `lanxang proxmox scan`, every 15 minutes in lanxang-scan): each disk's SMART result,
how much life an SSD has left, its temperature and its bad-sector count.

  failed     SMART says the disk is failing
  hot        over health.disk_hot_hdd_c / disk_hot_ssd_c at two scans in a row (not one busy moment)
  worn       an SSD with health.disk_life_percent or less life left
  cable      the count of errors on the way to the disk (CRC) went up; said once a day at most
  bad sectors  the count went up since the last scan - a disk that already had a few and stays steady is fine

One alert when a problem starts and one when it's gone; growing bad sectors are one message each time.
"""

from datetime import datetime, timedelta

from lanxang.alerts import Text


MANY_BAD = 50               # this many bad sectors is worth a look even when the count stands still


def _key(node, disk):
    return f"{node}:{disk.get('serial') or disk.get('dev')}"


def _label(host, disk):
    return f"{host} {disk.get('dev') or '?'}" + (f" ({disk['model']})" if disk.get("model") else "")


def problems(disk, health, was_hot=False):
    """{kind: (title, detail)} for one disk. was_hot: it was already over the limit at the last scan."""

    found = {}
    if disk.get("health") not in ("", "PASSED", "OK", "UNKNOWN", None):
        found["failed"] = ("is failing its SMART check", f"SMART says {disk['health']} - copy what's on it and "
                           "replace it" + (f" (serial {disk['serial']})" if disk.get("serial") else ""))
    limit = health.disk_hot_hdd_c if disk.get("type") == "hdd" else health.disk_hot_ssd_c
    if disk.get("temp") is not None and disk["temp"] >= limit and was_hot:
        found["hot"] = ("is running hot", f"{disk['temp']}°C (limit {limit}°C) - check the fans and airflow")
    if disk.get("life") is not None and disk.get("type") != "hdd" and disk["life"] <= health.disk_life_percent:
        found["worn"] = ("is nearly worn out", f"{disk['life']}% of its life left - plan a replacement")
    elif disk.get("worn"):                                     # the NAS's own "life below its limit" flag
        found["worn"] = ("is nearly worn out", "the NAS says its life left is below the limit - plan a replacement")
    if (disk.get("bad") or 0) >= MANY_BAD:
        found["sectors"] = ("has many bad sectors", f"{disk['bad']} so far - copy what matters off it and plan a replacement")
    return found


def run(settings, store, now, nodes, host_names=None, *, source="disks", hosts=None, send=None):
    """Check every disk on every node. Status source 'disks' in the posture store; returns the saved detail. hosts: every
    node there should be, when that is known - the disks of any other are forgotten, not kept as "not read"."""

    from lanxang import notify
    from lanxang.alerts import allowed, issue, report

    health = settings.health
    previous = ((store.statuses().get(source) or {}).get("detail")) or {}
    old = previous.get("disks") or {}
    seen, found, texts = {}, [], []

    for node in nodes:
        host = (host_names or {}).get(node.get("name")) or node.get("name")
        for disk in node.get("disks") or []:
            key = _key(node.get("name"), disk)
            before = old.get(key) or {}
            hot_limit = health.disk_hot_hdd_c if disk.get("type") == "hdd" else health.disk_hot_ssd_c
            now_problems = problems(disk, health, was_hot=(before.get("temp") or 0) >= hot_limit)
            label = _label(host, disk)
            # a reading that didn't come back this time keeps what the last one said, instead of clearing and re-alerting
            unread = {"hot": disk.get("temp") is None, "failed": disk.get("health") in ("", "UNKNOWN", None),
                      "worn": disk.get("life") is None and not disk.get("worn"), "sectors": disk.get("bad") is None}
            now_problems |= {kind: (_TITLE[kind], NOT_READ) for kind in before.get("problems") or []
                             if kind not in now_problems and unread.get(kind)}
            for kind, (title, detail) in now_problems.items():
                found.append(issue(kind, key, f"Disk {label} {title}", detail, href="/?home"))
                if kind not in (before.get("problems") or []):
                    texts.append(Text(f"**💽 Disk {label} {title}**\n• {detail}", f"disks:{kind}:{key}"))
            for kind in set(before.get("problems") or []) - set(now_problems):
                texts.append(Text(f"**✅ Disk {label}: no longer {_PAST[kind]}**", f"disks:{kind}:{key}"))
            if disk.get("bad") is not None and before.get("bad") is not None and disk["bad"] > before["bad"]:
                texts.append(Text(f"**💽 Disk {label}: bad sectors went from {before['bad']} to {disk['bad']}**\n"
                                  "• a disk that keeps adding them is wearing out - check the pool and keep backups "
                                  "current", f"disks:bad:{key}"))
            crc, crc_before, told = disk.get("crc"), before.get("crc"), before.get("crc_told")
            if crc is not None and crc_before is not None and crc > crc_before:
                if told and now - datetime.fromisoformat(told) < timedelta(days=1):
                    crc = crc_before                       # said today: the next message counts from the last one
                else:
                    told = now.isoformat(timespec="seconds")
                    texts.append(Text(f"**💽 Disk {label}: connection errors went from {crc_before} to {crc}**\n"
                                      "• usually the cable or the slot, not the disk - reseat it when you can",
                                      f"disks:crc:{key}"))
            temp = disk.get("temp") if disk.get("temp") is not None else before.get("temp")
            seen[key] = {"temp": temp, "bad": disk.get("bad") if disk.get("bad") is not None else before.get("bad"),
                         "problems": sorted(now_problems), "label": label}
            if crc is not None or crc_before is not None:
                seen[key] |= {"crc": crc if crc is not None else crc_before, "crc_told": told}

    # a node whose disk list didn't come back (API blip, node down): keep its disks as they were, problems still open
    read = {node.get("name") for node in nodes if node.get("disks")}
    for key, before in old.items():
        if key in seen or key.partition(":")[0] in read or hosts is not None and key.partition(":")[0] not in hosts:
            continue
        seen[key] = before
        for kind in before.get("problems") or []:
            found.append(issue(kind, key, f"Disk {before.get('label') or key} {_TITLE[kind]}", NOT_READ, href="/?home"))

    report(source, found, now, store)
    for text in texts:
        if allowed(store, text, now):
            if send:
                send(text)
            elif notify.configured(settings.notify):
                notify.send(settings.notify, text)

    detail = {"checked_at": now.isoformat(timespec="seconds"), "disks": seen}
    store.set_status(source, not found, detail, now)
    return detail


_PAST = {"failed": "failing SMART", "hot": "running hot", "worn": "worn out", "sectors": "over the bad sector limit"}
_TITLE = {"failed": "is failing its SMART check", "hot": "is running hot", "worn": "is nearly worn out",
          "sectors": "has many bad sectors"}
NOT_READ = "not read at the last scan - still shown as it was last seen"
