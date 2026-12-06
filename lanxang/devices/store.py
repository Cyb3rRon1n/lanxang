"""
The device inventory: sightings from each source are upserted, linked to a
device by lanxang.devices.linking's certain-only rules, and turned into a
status plus queued alerts. Takes an explicit engine (tests pass a temp one);
defaults to this module's `engine`, which tests/conftest.py's temp_db also
patches.
"""

import json
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from lanxang.database import initialize_database
from lanxang.database.engine import engine
from lanxang.database.models import DeviceRecord, NotificationRecord, SightingRecord, SourceRunRecord
from lanxang.devices import KIND_NAMES  # noqa: F401 - the Devices pages read it from here
from lanxang.devices.linking import match
from lanxang.devices.status import device_status
from lanxang.devices.wiring import effective_connection
from lanxang.wiring import wiring_node
from lanxang.clock import utcnow


ROLLUP = timedelta(hours=24)

EDITABLE = {"name", "kind", "tags", "notes", "important", "state", "connection", "uplink_id"}

GUEST_KINDS = {"qemu": "vm", "lxc": "lxc"}

KINDS = ("server", "vm", "lxc", "container-host", "workstation", "phone", "tv", "iot", "network", "other")

STATES = ("new", "known", "ignored")

CONNECTIONS = ("unknown", "wired", "wireless")


def _validate(fields):
    """First problem with an edit, or None. Checked before anything is applied."""

    for key, value in fields.items():

        if key not in EDITABLE:
            return f"{key} can't be edited"

        if key == "name" and not (isinstance(value, str) and value.strip() and len(value.strip()) <= 64):
            return "name must be 1-64 characters"

        if key == "kind" and value not in KINDS:
            return f"kind must be one of: {', '.join(KINDS)}"

        if key == "state" and value not in STATES:
            return f"state must be one of: {', '.join(STATES)}"

        if key == "connection" and value not in CONNECTIONS:
            return f"connection must be one of: {', '.join(CONNECTIONS)}"

        # Existence/self-reference checks need the session - see set_fields. The range
        # check keeps an out-of-range int (e.g. 2**64) from reaching SQLite's integer
        # column and raising OverflowError instead of failing validation cleanly.
        if key == "uplink_id" and value is not None and not (
                isinstance(value, int) and not isinstance(value, bool) and 0 < value < 2 ** 63):
            return "uplink_id must be a device id or null"

        if key == "important" and not isinstance(value, bool):
            return "important must be true or false"

        if key == "notes" and not (isinstance(value, str) and len(value) <= 2000):
            return "notes must be text, at most 2000 characters"

        if key == "tags" and not (isinstance(value, list) and len(value) <= 20
                                  and all(isinstance(tag, str) and 0 < len(tag) <= 32 for tag in value)):
            return "tags must be a list of up to 20 tags, each 1-32 characters"

    return None


def _iso(value):

    return value.isoformat() if value else None


class InventoryStore:

    def __init__(self, target_engine=None):

        self.engine = target_engine or engine
        initialize_database(self.engine)

    def import_manual_hosts(self, hosts, now=None):
        """map.hosts become known devices with a locked name - once per address."""

        now = now or utcnow()
        added = 0

        with Session(self.engine) as session:

            for host in hosts:

                exists = session.scalar(select(SightingRecord.id).where(
                    SightingRecord.source == "manual", SightingRecord.external_id == host.address))

                if exists:
                    continue

                device = DeviceRecord(name=host.name, state="known", notes=host.role,
                                      locked_fields=json.dumps(["name"]), created_at=now, updated_at=now)
                session.add(device)
                session.flush()
                session.add(SightingRecord(source="manual", external_id=host.address, ip=host.address,
                                           device_id=device.id, first_seen=now, last_seen=now))
                added += 1

            session.commit()

        return added

    def _known(self, session):

        rows = session.execute(
            select(SightingRecord, DeviceRecord.name).join(DeviceRecord, SightingRecord.device_id == DeviceRecord.id)
        ).all()

        return [{"device_id": row.device_id, "device_name": name, "source": row.source,
                 "ip": row.ip, "mac": row.mac, "hostname": row.hostname} for row, name in rows]

    def record_run(self, source, sightings, ok=True, error="", now=None):

        now = now or utcnow()
        result = {"new": [], "linked": 0, "suggested": 0, "seen": len(sightings) if ok else 0, "baseline": False}

        with Session(self.engine) as session:

            # A prior ok run only counts toward baseline if it actually saw something -
            # an empty first run (e.g. from a wrong subnet) shouldn't consume it, so the
            # first real run still gets treated as baseline instead of alerting on everything.
            result["baseline"] = ok and not session.scalar(select(SourceRunRecord.id).where(
                SourceRunRecord.source == source, SourceRunRecord.ok.is_(True),
                SourceRunRecord.seen_count > 0))

            session.add(SourceRunRecord(source=source, started_at=now, ok=ok, error=error, seen_count=result["seen"]))
            session.flush()

            # Keep 8 days of runs per source (Coverage's 7-day strips; ~770 rows at 15 minutes), and never fewer
            # than the newest 50, so the table can't grow forever and a rarely run source keeps its history.
            keep = session.scalars(select(SourceRunRecord.id).where(SourceRunRecord.source == source)
                                   .order_by(SourceRunRecord.started_at.desc()).limit(50)).all()
            session.execute(delete(SourceRunRecord).where(
                SourceRunRecord.source == source, SourceRunRecord.started_at < now - timedelta(days=8),
                SourceRunRecord.id.not_in(keep)))

            if not ok:
                session.commit()
                return result

            for new in sightings:

                row = session.scalar(select(SightingRecord).where(
                    SightingRecord.source == source, SightingRecord.external_id == new.external_id))

                if row is None:

                    # Limit: O(new x total) re-query per sighting; fine at /24 scale,
                    # cache per run if subnets grow.
                    verdict, device_id = match(new, self._known(session))

                    if verdict == "link":
                        result["linked"] += 1

                    else:
                        device = DeviceRecord(
                            name=(new.hostname or "").split(".")[0] or new.ip or new.external_id,
                            kind=GUEST_KINDS.get(new.detail.get("type"), "other"),
                            suggested_merge_id=device_id if verdict == "suggest" else None,
                            created_at=now, updated_at=now)
                        session.add(device)
                        session.flush()
                        device_id = device.id
                        result["new"].append(device.name)
                        result["suggested"] += verdict == "suggest"

                        if not result["baseline"]:
                            session.add(NotificationRecord(device_id=device.id, kind="new", created_at=now))

                    row = SightingRecord(source=source, external_id=new.external_id, first_seen=now, device_id=device_id)
                    session.add(row)

                row.ip, row.mac, row.hostname = new.ip, new.mac, new.hostname
                old = json.loads(row.detail or "{}")
                detail = dict(new.detail)
                if "announce" in old and "announce" not in detail:   # a device that slept through this scan's
                    detail["announce"] = old["announce"]              # mDNS/UPnP question keeps what it said before
                row.detail, row.last_seen = json.dumps(detail), now
                session.flush()

            session.commit()

        return result

    def set_fields(self, device_id, fields, now=None):
        """Operator edit: all-or-nothing validation, then applies and locks each field it sets."""

        error = _validate(fields)

        with Session(self.engine) as session:

            device = session.get(DeviceRecord, device_id)

            if device is None:
                return {"found": False}

            # uplink_id's existence/self-reference checks need the session,
            # so they happen here rather than in _validate - still before
            # any setattr below, same all-or-nothing contract as _validate.
            if error is None and "uplink_id" in fields and fields["uplink_id"] is not None:

                uplink_id = fields["uplink_id"]

                if uplink_id == device_id:
                    error = "a device can't be connected to itself"
                elif session.get(DeviceRecord, uplink_id) is None:
                    error = "uplink_id must be an existing device"

            if error:
                return {"found": True, "error": error}

            locked = set(json.loads(device.locked_fields))

            for key, value in fields.items():

                if key == "tags":
                    value = json.dumps(value)
                elif key == "name":
                    value = value.strip()

                setattr(device, key, value)
                locked.add(key)

            # Triaging a device (keep or ignore) answers its merge suggestion.
            if fields.get("state") in ("known", "ignored"):
                device.suggested_merge_id = None

            device.locked_fields = json.dumps(sorted(locked))
            device.updated_at = now or utcnow()
            session.commit()

        return {"found": True}

    def device(self, device_id):

        return next((device for device in self.devices() if device["id"] == device_id), None)

    def merge(self, device_id, into_id, now=None):
        """Operator merge: every sighting and queued alert moves to into_id, the empty device goes.
        Set-based updates, not select-then-loop: a sighting lanxang-scan commits between this
        method's SELECT and its delete would otherwise be orphaned instead of moved."""

        with Session(self.engine) as session:

            source, target = session.get(DeviceRecord, device_id), session.get(DeviceRecord, into_id)

            if source is None or target is None:
                return {"found": False}

            if device_id == into_id:
                return {"found": True, "error": "can't merge a device into itself"}

            session.execute(update(SightingRecord).where(SightingRecord.device_id == device_id)
                            .values(device_id=into_id))

            # Dedupe: if the target already has an unsent "new" alert queued, drop the
            # source's instead of moving a redundant second one.
            target_has_new = session.scalar(select(NotificationRecord.id).where(
                NotificationRecord.device_id == into_id, NotificationRecord.kind == "new",
                NotificationRecord.sent_at.is_(None)))

            if target_has_new:
                session.execute(delete(NotificationRecord).where(
                    NotificationRecord.device_id == device_id, NotificationRecord.kind == "new",
                    NotificationRecord.sent_at.is_(None)))

            session.execute(update(NotificationRecord).where(NotificationRecord.device_id == device_id)
                            .values(device_id=into_id))

            session.execute(update(DeviceRecord).where(DeviceRecord.suggested_merge_id == device_id,
                                                       DeviceRecord.id != into_id).values(suggested_merge_id=into_id))
            session.execute(update(DeviceRecord).where(DeviceRecord.suggested_merge_id == device_id,
                                                       DeviceRecord.id == into_id).values(suggested_merge_id=None))

            # Same repoint-then-detangle-self-reference shape as suggested_merge_id
            # just above: anything uplinked through the device that's going away
            # now uplinks through the survivor, unless that survivor is itself.
            session.execute(update(DeviceRecord).where(DeviceRecord.uplink_id == device_id,
                                                       DeviceRecord.id != into_id).values(uplink_id=into_id))
            session.execute(update(DeviceRecord).where(DeviceRecord.uplink_id == device_id,
                                                       DeviceRecord.id == into_id).values(uplink_id=None))

            target.updated_at = now or utcnow()
            session.delete(source)
            session.commit()

        return {"found": True, "device_id": into_id}

    def split(self, sighting_id, now=None):
        """Operator split: one sighting becomes its own new device (lands in Triage)."""

        now = now or utcnow()

        with Session(self.engine) as session:

            row = session.get(SightingRecord, sighting_id)

            if row is None:
                return {"found": False}

            siblings = session.scalar(select(func.count()).select_from(SightingRecord)
                                      .where(SightingRecord.device_id == row.device_id))

            if siblings < 2:
                return {"found": True, "error": "that's the device's only sighting"}

            device = DeviceRecord(name=(row.hostname or "").split(".")[0] or row.ip or row.external_id,
                                  kind=GUEST_KINDS.get(json.loads(row.detail or "{}").get("type"), "other"),
                                  created_at=now, updated_at=now)
            session.add(device)
            session.flush()
            row.device_id = device.id
            session.commit()

            return {"found": True, "device_id": device.id}

    def triage(self, devices=None):
        """devices: a devices() list the caller already has, to avoid reading it twice."""

        devices = self.devices() if devices is None else devices
        names = {device["id"]: device["name"] for device in devices}

        return {
            "new": [{**device, "suggested_merge_name": names.get(device["suggested_merge_id"])}
                    for device in devices if device["state"] == "new"],
            "quiet": [device for device in devices if device["state"] == "known" and device["status"] == "quiet"],
        }

    def coverage(self, now=None, snapshot=None):
        """
        Each source's latest run, quiet and invisible devices, plus Coverage's trust numbers: runs (each source's runs
        over 8 days, oldest first, enough for 7 display-zone days), counted (sources with an ok run in the last 7
        days: one failing all week proves nothing), multi / total (non-ignored devices seen by two or more counted
        sources, of all), single_source ([{id, name, source}] seen by exactly one), unknown_connection and off_map
        (non-wireless devices not in the wiring snapshot, matched as the device page does; None without a
        snapshot). `manual` is
        never a source.
        """

        now = now or utcnow()

        with Session(self.engine) as session:

            runs = {}
            for run in session.scalars(select(SourceRunRecord).where(SourceRunRecord.started_at >= now - timedelta(days=8))
                                       .order_by(SourceRunRecord.started_at, SourceRunRecord.id)):
                runs.setdefault(run.source, []).append({"source": run.source, "started_at": _iso(run.started_at),
                                                        "ok": run.ok, "error": run.error, "seen_count": run.seen_count})

            sources = []

            for source in sorted(session.scalars(select(SourceRunRecord.source).distinct())):

                latest = session.scalar(select(SourceRunRecord).where(SourceRunRecord.source == source)
                                        .order_by(SourceRunRecord.started_at.desc()).limit(1))
                last_ok = session.scalar(select(SourceRunRecord.started_at)
                                         .where(SourceRunRecord.source == source, SourceRunRecord.ok.is_(True))
                                         .order_by(SourceRunRecord.started_at.desc()).limit(1))

                sources.append({"source": source, "last_run": _iso(latest.started_at), "ok": latest.ok,
                                "error": latest.error, "seen_count": latest.seen_count, "last_ok": _iso(last_ok)})

        devices = [device for device in self.devices() if device["state"] != "ignored"]
        week = (now - timedelta(days=7)).isoformat()
        counted = sorted(source for source, items in runs.items()
                         if source != "manual" and any(run["ok"] and run["started_at"] >= week for run in items))
        seen_by = {device["id"]: sorted({s["source"] for s in device["sightings"]} & set(counted)) for device in devices}

        return {
            "sources": sources,
            "quiet": [device for device in devices if device["status"] == "quiet"],
            "invisible": [device for device in devices if device["status"] == "invisible"],
            "runs": runs,
            "counted": counted,
            "multi": sum(len(seen) >= 2 for seen in seen_by.values()),
            "total": len(devices),
            "single_source": [{"id": device["id"], "name": device["name"], "source": seen_by[device["id"]][0]}
                              for device in devices if len(seen_by[device["id"]]) == 1],
            "unknown_connection": sum(device["connection"] == "unknown" for device in devices),
            # the cabling map is wired: a wireless device is never on it, so it isn't counted as missing
            # nor is a Proxmox guest (virtual: it has no cable of its own)
            "off_map": None if not snapshot else sum(device["connection"] != "wireless"
                                                     and device["kind"] not in GUEST_KINDS.values()
                                                     and wiring_node(device, snapshot) is None for device in devices),
        }

    def _ok_runs(self, session):

        runs = {}

        for source in session.scalars(select(SourceRunRecord.source).distinct()):
            runs[source] = list(session.scalars(
                select(SourceRunRecord.started_at)
                .where(SourceRunRecord.source == source, SourceRunRecord.ok.is_(True))
                .order_by(SourceRunRecord.started_at.desc()).limit(2)))

        return runs

    def devices(self, now=None):

        with Session(self.engine) as session:

            ok_runs = self._ok_runs(session)
            sightings = {}

            for row in session.scalars(select(SightingRecord)):
                sightings.setdefault(row.device_id, []).append(row)

            output = []

            for device in session.scalars(select(DeviceRecord).order_by(DeviceRecord.name)):

                rows = sightings.get(device.id, [])
                observed = [row for row in rows if row.source != "manual"] or rows
                preferred = sorted(observed, key=lambda row: (row.source != "lan", row.ip is None))

                entry = {
                    "id": device.id, "name": device.name, "kind": device.kind,
                    "tags": json.loads(device.tags), "notes": device.notes, "important": device.important,
                    "state": device.state, "suggested_merge_id": device.suggested_merge_id,
                    "connection": device.connection, "uplink_id": device.uplink_id,
                    "status": device_status([{"source": row.source, "last_seen": row.last_seen} for row in rows], ok_runs),
                    "ip": next((row.ip for row in preferred if row.ip), None),
                    "last_seen": _iso(max((row.last_seen for row in observed), default=None)),
                    "sightings": [{"id": row.id, "source": row.source, "external_id": row.external_id,
                                   "ip": row.ip, "mac": row.mac, "hostname": row.hostname,
                                   "detail": json.loads(row.detail), "first_seen": _iso(row.first_seen),
                                   "last_seen": _iso(row.last_seen)} for row in rows],
                }

                # "connection" becomes the effective value (operator value, or a
                # guess from the sightings just built above); the raw stored
                # value stays recoverable - it's "unknown" whenever guessed.
                entry["connection"], entry["connection_guessed"] = effective_connection(entry)

                output.append(entry)

        return output

    def queue_offline(self, now=None):
        """One offline alert per episode: skipped if one was queued since it was last seen."""

        now = now or utcnow()
        queued = []

        candidates = [device for device in self.devices(now)
                      if device["important"] and device["status"] == "quiet" and device["state"] != "ignored"]

        with Session(self.engine) as session:

            for device in candidates:

                since = datetime.fromisoformat(device["last_seen"]) if device["last_seen"] else datetime.min
                already = session.scalar(select(NotificationRecord.id).where(
                    NotificationRecord.device_id == device["id"], NotificationRecord.kind == "offline",
                    NotificationRecord.created_at >= since))

                if not already:
                    session.add(NotificationRecord(device_id=device["id"], kind="offline", created_at=now))
                    queued.append(device["name"])

            session.commit()

        return queued

    def due_notifications(self, now=None):
        """Stale alerts are suppressed (sent_at set with nothing delivered), not just
        skipped: a device deleted, ignored, or no longer in the state the alert was
        about (a "new" device the operator already triaged; an "offline" device
        seen again) shouldn't surface once its cause is gone."""

        now = now or utcnow()
        devices = {device["id"]: device for device in self.devices(now)}
        due = {}

        with Session(self.engine) as session:

            last_new = session.scalar(select(NotificationRecord.sent_at).where(
                NotificationRecord.kind == "new", NotificationRecord.sent_at.is_not(None))
                .order_by(NotificationRecord.sent_at.desc()))

            for note in session.scalars(select(NotificationRecord).where(NotificationRecord.sent_at.is_(None))
                                        .order_by(NotificationRecord.created_at)):

                device = devices.get(note.device_id)

                if (device is None or device["state"] == "ignored"
                        or (note.kind == "new" and device["state"] != "new")
                        or (note.kind == "offline" and device["status"] != "quiet")):
                    note.sent_at = now
                    continue

                if note.kind == "new" and last_new and now - last_new < ROLLUP:
                    continue

                due.setdefault(note.kind, []).append({
                    "id": note.id, "device_id": note.device_id, "device": device.get("name", "?"),
                    "ip": device.get("ip"), "last_seen": device.get("last_seen")})

            session.commit()

        return due

    def mark_sent(self, ids, now=None):

        with Session(self.engine) as session:

            for note in session.scalars(select(NotificationRecord).where(NotificationRecord.id.in_(ids))):
                note.sent_at = now or utcnow()

            session.commit()

    def runs(self, since):
        """Every source's runs started at or after `since`, oldest first: [{source, started_at, ok, error, seen_count}]."""

        with Session(self.engine) as session:

            return [{"source": run.source, "started_at": _iso(run.started_at), "ok": run.ok,
                     "error": run.error, "seen_count": run.seen_count}
                    for run in session.scalars(select(SourceRunRecord).where(SourceRunRecord.started_at >= since)
                                               .order_by(SourceRunRecord.started_at, SourceRunRecord.id))]

    def source_runs(self, limit=20):

        with Session(self.engine) as session:

            return [{"source": run.source, "started_at": _iso(run.started_at), "ok": run.ok,
                     "error": run.error, "seen_count": run.seen_count}
                    for run in session.scalars(select(SourceRunRecord)
                                               .order_by(SourceRunRecord.started_at.desc()).limit(limit))]
