from unittest.mock import MagicMock, patch

from lanxang.proxmox.client import connect
from lanxang.proxmox.discovery import discover_nodes, discover_resources


def test_connect_returns_client_on_success():

    fake_client = MagicMock()

    with patch(
        "lanxang.proxmox.client.ProxmoxAPI",
        return_value=fake_client
    ) as mock_api:

        client = connect(
            "proxmox.local",
            "root@pam",
            "hunter2"
        )

    assert client is fake_client
    mock_api.assert_called_once_with(
        "proxmox.local",
        user="root@pam",
        password="hunter2",
        verify_ssl=False
    )


def test_connect_returns_none_on_failure():

    with patch(
        "lanxang.proxmox.client.ProxmoxAPI",
        side_effect=RuntimeError("connection refused")
    ):

        client = connect(
            "proxmox.local",
            "root@pam",
            "hunter2"
        )

    assert client is None


def test_connect_prefers_token_auth_when_configured():

    fake_client = MagicMock()

    with patch(
        "lanxang.proxmox.client.ProxmoxAPI",
        return_value=fake_client
    ) as mock_api:

        client = connect(
            "proxmox.local",
            "lanxang@pve",
            password="unused",
            token_name="lanxang-token",
            token_value="secret-value"
        )

    assert client is fake_client
    mock_api.assert_called_once_with(
        "proxmox.local",
        user="lanxang@pve",
        token_name="lanxang-token",
        token_value="secret-value",
        verify_ssl=False
    )


def test_discover_nodes_returns_empty_list_when_no_client():

    assert discover_nodes(None) == []


def test_discover_nodes_maps_node_fields():

    fake_client = MagicMock()
    fake_client.nodes.get.return_value = [
        {"node": "pve1", "status": "online", "cpu": 0.12, "maxcpu": 8, "mem": 4, "maxmem": 16,
         "disk": 10, "maxdisk": 100, "uptime": 99, "level": ""},
        {"node": "pve2", "status": "offline"},
    ]

    nodes = discover_nodes(fake_client)

    assert nodes == [
        {"name": "pve1", "status": "online", "cpu": 0.12, "maxcpu": 8, "mem": 4, "maxmem": 16,
         "disk": 10, "maxdisk": 100, "uptime": 99},
        {"name": "pve2", "status": "offline"},
    ]


def test_discover_resources_returns_empty_list_when_no_client():

    assert discover_resources(None) == []


def test_discover_resources_maps_vm_and_container_fields():

    fake_client = MagicMock()
    fake_client.cluster.resources.get.return_value = [
        {
            "vmid": 100,
            "name": "plex-vm",
            "node": "pve1",
            "type": "qemu",
            "status": "running",
            "cpu": 0.05,
            "maxcpu": 4,
            "mem": 1073741824,
            "maxmem": 4294967296,
            "disk": 0,
            "maxdisk": 34359738368,
            "uptime": 12345,
        },
        {
            "vmid": 101,
            "name": "pihole-lxc",
            "node": "pve1",
            "type": "lxc",
            "status": "stopped",
        },
    ]

    guests = discover_resources(fake_client)

    assert guests[0] == {
        "vmid": 100,
        "name": "plex-vm",
        "node": "pve1",
        "type": "qemu",
        "status": "running",
        "cpu": 0.05,
        "maxcpu": 4,
        "mem": 1073741824,
        "maxmem": 4294967296,
        "disk": 0,
        "maxdisk": 34359738368,
        "uptime": 12345,
        "template": False,
        "onboot": None,
    }

    assert guests[1]["vmid"] == 101
    assert guests[1]["type"] == "lxc"
    assert guests[1]["status"] == "stopped"
    assert guests[1]["cpu"] is None

    fake_client.cluster.resources.get.assert_called_once_with(type="vm")


def test_discover_resources_reads_start_at_boot_for_stopped_guests_only():

    fake_client = MagicMock()
    fake_client.cluster.resources.get.return_value = [
        {"vmid": 100, "name": "web", "node": "pve1", "type": "qemu", "status": "running"},
        {"vmid": 101, "name": "parked", "node": "pve1", "type": "qemu", "status": "stopped"},
        {"vmid": 102, "name": "db", "node": "pve1", "type": "lxc", "status": "stopped"},
        {"vmid": 103, "name": "denied", "node": "pve1", "type": "qemu", "status": "stopped"},
        {"vmid": 9000, "name": "tpl", "node": "pve1", "type": "qemu", "status": "stopped", "template": 1},
    ]
    configs = {("qemu", 101): {"name": "parked"}, ("lxc", 102): {"onboot": 1}}

    def guest(kind):
        def by_vmid(vmid):
            if (kind, vmid) not in configs:
                raise PermissionError("403 Forbidden")
            api = MagicMock()
            api.config.get.return_value = configs[(kind, vmid)]
            return api
        return by_vmid

    fake_client.nodes.return_value.qemu.side_effect = guest("qemu")
    fake_client.nodes.return_value.lxc.side_effect = guest("lxc")

    onboot = {g["name"]: g["onboot"] for g in discover_resources(fake_client)}

    # Proxmox leaves onboot out when it is off; a config Lanxang can't read stays unknown.
    assert onboot == {"web": None, "parked": False, "db": True, "denied": None, "tpl": None}


def test_discover_node_storage_maps_fields_and_degrades_per_lookup():

    from lanxang.proxmox.discovery import discover_node_storage

    client = MagicMock()
    client.nodes.return_value.storage.get.return_value = [
        {"storage": "bulk", "type": "zfspool", "used": 7, "total": 10, "active": 1, "shared": 0}]
    client.nodes.return_value.disks.zfs.get.side_effect = RuntimeError("403 Permission check failed")

    assert discover_node_storage(client, "pve") == {
        "storage": [{"storage": "bulk", "type": "zfspool", "used": 7, "total": 10, "active": 1}], "zfs": [], "disks": []}
