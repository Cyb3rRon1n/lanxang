import re


def discover_nodes(client):

    if not client:
        return []


    nodes = []

    result = (
        client.nodes.get()
    )


    for node in result:

        nodes.append(
            {
                "name": node["node"],
                "status": node["status"],
                # Usage numbers from the same /nodes list (absent on offline nodes).
                **{key: node[key] for key in ("cpu", "maxcpu", "mem", "maxmem", "disk", "maxdisk", "uptime")
                   if key in node}
            }
        )


    return nodes


def discover_resources(client):
    """
    Discover every VM and container across the cluster in one call.

    Uses /cluster/resources (type=vm), which covers both qemu (VMs)
    and lxc (containers) - distinguished by the "type" field on each
    entry - rather than enumerating nodes and querying each one.
    """

    if not client:
        return []


    guests = []

    result = (
        client.cluster.resources.get(
            type="vm"
        )
    )


    for resource in result:

        guests.append(
            {
                "vmid": resource["vmid"],
                "name": resource.get("name", ""),
                "node": resource.get("node", ""),
                "type": resource.get("type", ""),
                "status": resource.get("status", ""),
                "cpu": resource.get("cpu"),
                "maxcpu": resource.get("maxcpu"),
                "mem": resource.get("mem"),
                "maxmem": resource.get("maxmem"),
                "disk": resource.get("disk"),
                "maxdisk": resource.get("maxdisk"),
                "uptime": resource.get("uptime"),
                "template": bool(resource.get("template")),
                "onboot": _onboot(client, resource),
            }
        )


    return guests


def _onboot(client, resource):
    """Whether a stopped guest is set to start at boot (False = parked on purpose); None when running, a template,
    or its config can't be read - one extra call per stopped guest, never a failed scan."""

    if resource.get("status") == "running" or resource.get("template"):
        return None

    try:
        api = client.nodes(resource["node"])
        guest = (api.lxc if resource.get("type") == "lxc" else api.qemu)(resource["vmid"])
        return bool(int(guest.config.get().get("onboot", 0)))   # Proxmox leaves onboot out when it is off
    except Exception:
        return None


def discover_node_storage(client, node_name):
    """
    One node's storage usage and ZFS pool health, for the home page's storage
    card. Each lookup degrades to [] on its own (e.g. a token without
    Sys.Audit can still list nodes and guests).
    """

    result = {"storage": [], "zfs": [], "disks": []}

    try:
        result["storage"] = [
            {key: item.get(key) for key in ("storage", "type", "used", "total", "active")}
            for item in client.nodes(node_name).storage.get()
        ]
    except Exception:
        pass

    try:
        result["zfs"] = [
            {key: pool.get(key) for key in ("name", "health", "size", "alloc")}
            for pool in client.nodes(node_name).disks.zfs.get()
        ]
    except Exception:
        pass

    try:
        disks = client.nodes(node_name).disks.list.get()
    except Exception:
        disks = []
    for disk in disks:
        row = {"dev": disk.get("devpath"), "type": disk.get("type") or "", "size": disk.get("size"),
               "model": (disk.get("model") or "").replace("_", " "), "serial": disk.get("serial") or "",
               "health": (disk.get("health") or "").upper(), "used": disk.get("used") or "",
               "life": disk.get("wearout") if isinstance(disk.get("wearout"), int) else None}
        try:
            row.update(smart_numbers(client.nodes(node_name).disks.smart.get(disk=row["dev"])))
        except Exception:
            pass                                  # health and wear from the list are still worth showing
        result["disks"].append(row)

    for pool in result["zfs"]:
        try:
            pool.update(pool_members(client.nodes(node_name).disks.zfs(pool["name"]).get(), disks, result["disks"]))
        except Exception:
            pass                                  # the pool's health and size are still worth showing

    return result


LOST = ("FAULTED", "UNAVAIL", "OFFLINE", "REMOVED")

NOT_DATA = ("logs", "cache", "spares", "special", "dedup")       # groups beside the pool's own data drives


def _same_disk(leaf, disk):
    """Whether a pool member's name (/dev/sda1, or /dev/disk/by-id/ata-<model>_<serial>-part1) is this disk."""

    dev = disk.get("devpath") or ""
    if dev and leaf.startswith(dev) and re.fullmatch(r"(p\d+)?" if dev[-1].isdigit() else r"\d*", leaf[len(dev):]):
        return True
    name = re.sub(r"-part\d+$", "", leaf)
    if name == disk.get("by_id_link"):
        return True
    serial, wwn = disk.get("serial") or "", str(disk.get("wwn") or "")
    return bool(serial and name.endswith("_" + serial)) or bool(wwn.startswith("0x") and name.endswith("wwn-" + wwn))


def pool_members(status, disks, rows):
    """
    Proxmox's /disks/zfs/{pool} tree -> {"drives", "lost", "gone", "lose", "rebuilding"}, and each disk's row gets its
    "pool" and "state". lose = how many more drives can fail without losing data: the weakest group's number, None
    while it can't be told. gone = the names of members the server doesn't list as a disk any more.
    """

    found = {"drives": 0, "lost": 0, "gone": [], "rebuilding": "in progress" in str(status.get("scan") or "")
             and "resilver" in str(status.get("scan"))}
    spare = []

    def leaves(node):
        return [leaf for child in node["children"] for leaf in leaves(child)] if node.get("children") else [node]

    def note(leaf, data):
        lost = leaf.get("state") in LOST
        at = next((i for i, disk in enumerate(disks) if _same_disk(str(leaf.get("name") or ""), disk)), None)
        if at is not None:
            rows[at].update(pool=status.get("name"), state=leaf.get("state") if data else "ONLINE")
        elif lost and data:
            found["gone"].append(re.sub(r"-part\d+$", "", str(leaf.get("name") or "")).rsplit("/", 1)[-1])
        if data:
            found["drives"] += 1
            found["lost"] += lost

    for top in status.get("children") or []:
        data = top.get("name") == status.get("name") or top.get("name") not in NOT_DATA     # a pool may be named "cache"
        for leaf in leaves(top):
            note(leaf, data)
        for group in (top.get("children") or [] if data else []):
            members = group.get("children") or []
            # a member being replaced (replacing-0, spare-0) still counts while one of its drives works
            lost = sum(all(leaf.get("state") in LOST for leaf in leaves(member)) for member in members)
            parity = re.match(r"(?:raidz|draid)(\d)", str(group.get("name")))
            spare.append((int(parity.group(1)) if parity else len(members) - 1 if members else 0) - lost)

    found["lose"] = max(0, min(spare)) if spare and not found["rebuilding"] else None
    return found


# SMART attribute ids: temperature, and the counters that only go up as a disk goes bad.
TEMPERATURE_IDS = ("194", "190")
BAD_SECTOR_IDS = ("5", "197", "198")       # reallocated, pending, offline uncorrectable


def _first_int(value):

    match = re.match(r"\s*(\d+)", str(value or ""))
    return int(match.group(1)) if match else None


def smart_numbers(smart):
    """{"temp": C or None, "bad": sectors or None} from Proxmox's /disks/smart answer (ATA attributes, or the
    smartctl text an NVMe drive gives)."""

    attributes = {str(a.get("id", "")).strip(): a.get("raw") for a in smart.get("attributes") or []}
    temp = next((_first_int(attributes[i]) for i in TEMPERATURE_IDS if i in attributes), None)
    counts = [_first_int(attributes[i]) for i in BAD_SECTOR_IDS if i in attributes]
    bad = sum(c for c in counts if c is not None) if counts else None
    text = smart.get("text") or ""
    if temp is None:
        match = re.search(r"^Temperature:\s+(\d+) Celsius", text, re.M)
        temp = int(match.group(1)) if match else None
    if bad is None:
        match = re.search(r"^Media and Data Integrity Errors:\s+([\d,]+)", text, re.M)
        bad = int(match.group(1).replace(",", "")) if match else None
    return {"temp": temp, "bad": bad}
