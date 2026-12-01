"""
Wired-map snapshots: insert-only rows pruned to the newest `keep`, plus a pure
diff between two snapshots ("nas moved: core-switch gi5 -> gi7"). Takes an
explicit engine (tests pass a temp one), like PostureStore.
"""

import json

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from lanxang.database import initialize_database
from lanxang.database.engine import engine
from lanxang.database.models import WiringSnapshotRecord


class WiringStore:

    def __init__(self, engine_=None):
        self.engine = engine_ or engine
        initialize_database(self.engine)

    def save(self, snapshot, raw, sources, taken_at, keep):

        with Session(self.engine) as session, session.begin():
            record = WiringSnapshotRecord(taken_at=taken_at, data=json.dumps({"snapshot": snapshot, "raw": raw}),
                                          errors=json.dumps(sources))
            session.add(record)
            session.flush()
            keep_ids = select(WiringSnapshotRecord.id).order_by(
                WiringSnapshotRecord.taken_at.desc(), WiringSnapshotRecord.id.desc()).limit(max(keep, 1))
            session.execute(delete(WiringSnapshotRecord).where(WiringSnapshotRecord.id.not_in(keep_ids)))
            return record.id

    def latest(self, n=2):

        with Session(self.engine) as session:
            rows = session.scalars(select(WiringSnapshotRecord).order_by(
                WiringSnapshotRecord.taken_at.desc(), WiringSnapshotRecord.id.desc()).limit(n)).all()
            result = []
            for row in rows:
                data = json.loads(row.data)
                result.append({"taken_at": row.taken_at, "snapshot": data["snapshot"], "raw": data["raw"],
                               "sources": json.loads(row.errors)})
            return result


def diff_snapshots(previous, current):

    if not previous:
        return []

    def attachments(snapshot):
        """(box, port) -> (its name, {(switch name, switch port), ...}): bond members share one box port."""
        names = {node["id"]: node["name"] for node in snapshot["nodes"]}
        hosts = {node["id"] for node in snapshot["nodes"] if node["kind"] in ("host", "unknown", "bridge", "server")}
        ends = {}
        for link in snapshot["links"]:
            if link["b"] in hosts:
                ends.setdefault((link["b"], link["b_port"]), (names.get(link["b"], link["b"]), {}))[1][
                    (names.get(link["a"], link["a"]), link["a_port"])] = True
        return ends, {link["id"]: link for link in snapshot["links"]}

    (old_at, old_links), (new_at, new_links) = attachments(previous), attachments(current)
    changes = []

    # A server first seen as one box used to be plain hosts (one per MAC): that switch-over is not news,
    # decided per server so the update script can be installed one machine at a time.
    server_macs = {node["id"]: set(node.get("macs") or []) for node in current["nodes"] if node["id"].startswith("srv:")}
    old_host_macs = {key[0][2:] for key in old_at if key[0].startswith("h:")}
    renamed = {node_id for node_id, macs in server_macs.items() if macs & old_host_macs}
    now_servers = set().union(*server_macs.values())

    def label(key, name):
        return f"{name} {key[1]}" if key[1] else name

    for key in [*new_at, *(key for key in old_at if key not in new_at)]:
        name, new_ends = new_at.get(key) or (old_at[key][0], {})
        old_ends = old_at.get(key, (name, {}))[1]
        appeared, gone = [end for end in new_ends if end not in old_ends], [end for end in old_ends if end not in new_ends]
        if len(appeared) == len(gone) == 1:
            changes.append({"type": "moved", "text": f"{label(key, name)} moved: {gone[0][0]} {gone[0][1]} → "
                                                     f"{appeared[0][0]} {appeared[0][1]}"})
            continue
        if key[0] not in renamed:
            changes += [{"type": "added", "text": f"{label(key, name)} appeared on {switch} {port}"}
                        for switch, port in appeared]
        if not (key[0].startswith("h:") and key[0][2:] in now_servers):
            changes += [{"type": "removed", "text": f"{label(key, name)} gone from {switch} {port}"}
                        for switch, port in gone]

    for link_id, link in new_links.items():
        old = old_links.get(link_id)
        if not old:
            continue
        if old["speed"] != link["speed"]:
            changes.append({"type": "speed", "text": f"{link['a_port']}: {old['speed']}M → {link['speed']}M"})
        if old["up"] != link["up"]:
            state = "up" if link["up"] else "down"
            changes.append({"type": state, "text": f"{link['a_port']} went {state}"})

    old_poe = {(p["device"], p["port"]): p["delivering"] for p in previous.get("poe") or []}
    for p in current.get("poe") or []:
        before = old_poe.get((p["device"], p["port"]))
        if before is not None and before != p["delivering"]:
            changes.append({"type": "poe", "text": f"{p['device']} {p['port']} "
                                                   f"{'started' if p['delivering'] else 'stopped'} delivering PoE"})

    return changes
