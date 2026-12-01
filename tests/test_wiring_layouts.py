from lanxang.config import local
from lanxang.wiring import layouts


def test_default_rows_group_by_pci_device():
    ports = [{"name": "usb0", "bus": None}, {"name": "enp3s0f1", "bus": "0000:03:00.1"},
             {"name": "enp3s0f0", "bus": "0000:03:00.0"}, {"name": "eno1", "bus": "0000:00:1f.6"}]
    assert layouts.default_rows(ports) == [["eno1", "-", "enp3s0f0", "enp3s0f1", "-", "usb0"]]


def test_validate_rejects_bad_shapes():
    ok = {"name": "Box", "rows": [["eno1"]], "extras": {}}
    assert layouts.validate("box:a", ok)[0] == ok
    for bad in [{**ok, "rows": "x"}, {**ok, "rows": [["eno1"]] * 9}, {**ok, "rows": [["bad name!"]]},
                {**ok, "rows": [["extra:zz"]]},
                {**ok, "rows": [["extra:a"]], "extras": {"a": {"label": "x" * 41, "device_id": ""}}}]:
        clean, error = layouts.validate("box:a", bad)
        assert clean is None and error


def test_save_load_delete_roundtrip(isolated_cwd):
    one = {"name": "Box", "rows": [["eno1", "extra:a"]], "extras": {"a": {"label": "Mgmt", "device_id": ""}}}
    layouts.save("box:a", one)
    layouts.save("box:a", {"name": "Box", "rows": [["eno1"]], "extras": {}})
    assert layouts.load() == {"box:a": {"name": "Box", "rows": [["eno1"]], "extras": {}}}
    layouts.delete("box:a")
    assert layouts.load() == {}


def test_new_box_id_slugs_and_dedupes():
    assert layouts.new_box_id("Attic NAS!", {}) == "box:attic-nas"
    assert layouts.new_box_id("Attic NAS!", {"box:attic-nas": 1}) == "box:attic-nas-2"


def test_load_ignores_malformed_settings(isolated_cwd):
    local.save_settings({"cabling": {"layouts": {"box:a": "junk", "bad id": {"name": "x", "rows": []}}}})
    assert layouts.load() == {}
    local.save_settings({"cabling": {"layouts": "nope"}})
    assert layouts.load() == {}
