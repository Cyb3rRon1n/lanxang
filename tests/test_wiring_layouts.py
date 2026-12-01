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


def test_validate_is_strict_about_newlines_and_duplicates():
    base = {"name": "Box", "extras": {}}
    for rows in [[["eno1\n"]], [["eno1"], ["eno1"]], [["eno1", "-", "eno1"]]]:
        assert layouts.validate("box:a", {**base, "rows": rows})[0] is None
    assert layouts.validate("box:a\n", {**base, "rows": []})[0] is None
    extras = {"a": {"label": "M", "device_id": ""}}
    assert layouts.validate("box:a", {"name": "B", "rows": [["extra:a", "extra:a"]], "extras": extras})[0] is None
    assert layouts.validate("box:a", {**base, "rows": [["eno1", "sfp:eno1"]]})[0] is not None


def test_save_is_one_write_and_keeps_other_layouts(isolated_cwd, monkeypatch):
    layouts.save("box:a", {"name": "A", "rows": [["eno1"]], "extras": {}})
    writes = []
    real = local._write
    monkeypatch.setattr(local, "_write", lambda *args: (writes.append(1), real(*args))[1])
    layouts.save("box:b", {"name": "B", "rows": [["eno2"]], "extras": {}})
    assert len(writes) == 1 and set(layouts.load()) == {"box:a", "box:b"}


def test_hand_port_labels_are_unique_and_never_a_reported_port():
    extras = {"a": {"label": "IPMI", "device_id": ""}, "b": {"label": "IPMI ", "device_id": ""}}
    rows = [["extra:a", "extra:b"]]
    assert "two hand-added ports" in layouts.validate("box:a", {"name": "B", "rows": rows, "extras": extras})[1]
    one = {"name": "B", "rows": [["eno1", "extra:a"]], "extras": {"a": {"label": "eno1", "device_id": ""}}}
    assert layouts.validate("upd:pve1", one)[0] is not None
    assert "already a port" in layouts.validate("upd:pve1", one, reported=["eno1"])[1]


def test_validate_drops_extras_no_row_places():
    extras = {"a": {"label": "IPMI", "device_id": ""}, "b": {"label": "eth9", "device_id": "7"}}
    clean, _ = layouts.validate("box:a", {"name": "B", "rows": [["extra:a"]], "extras": extras})
    assert list(clean["extras"]) == ["a"]


def test_save_can_replace_an_old_layout_in_the_same_write(isolated_cwd):
    layouts.save("upd:old", {"name": "old", "rows": [["eno1"]], "extras": {}})
    layouts.save("upd:new", {"name": "new", "rows": [["eno1"]], "extras": {}}, replaces="upd:old")
    assert set(layouts.load()) == {"upd:new"}
