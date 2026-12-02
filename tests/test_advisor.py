import subprocess
from datetime import datetime

import pytest

from lanxang.config.models import UpdateHost
from lanxang.intelligence import advisor
from lanxang.posture.store import PostureStore
from lanxang.updates import UpdateStore

NOW = datetime(2026, 12, 1, 12, 0, 0)


class Settings:

    def __init__(self, ollama="http://localhost:11434", hosts=()):
        self.intelligence = type("I", (), {"ollama_host": ollama})()
        self.updates = type("U", (), {"hosts": list(hosts)})()


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    monkeypatch.setattr(advisor, "local_ips", lambda: {"192.0.2.9"})
    monkeypatch.setattr(advisor.socket, "gethostbyname", lambda name: name)


def test_target_localhost_and_docker_host_are_local():
    for url in ("http://localhost:11434", "http://127.0.0.1:11434", "http://[::1]:11434",
                "http://host.docker.internal:11434", "http://192.0.2.9:11434"):
        assert advisor.target(Settings(url)) == ("local", None)


def test_target_matches_update_host_by_name_case_insensitive():
    host = UpdateHost(name="gpu-box", host="GPU-Box.lan")
    kind, found = advisor.target(Settings("http://gpu-box.lan:11434", [host]))

    assert kind == "ssh" and found.name == "gpu-box"


def test_target_unknown_machine_says_why():
    kind, reason = advisor.target(Settings("http://192.0.2.50:11434"))

    assert kind == "none" and "isn't one Lanxang can read" in reason


def test_read_local_in_container_without_gpu_gives_reason_not_cpu_only(tmp_path):
    (tmp_path / ".dockerenv").write_text("")

    def run(*args, **kwargs):
        raise FileNotFoundError("nvidia-smi")

    assert advisor.read_local(run=run, root=str(tmp_path)) == (
        None, "no GPU visible from Lanxang's container - list this machine under Updates (Setup \u2192 Updates) or "
              "choose below")


def test_read_local_reads_gpu_ram_and_cpu_only_outside_container(tmp_path):
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc/meminfo").write_text("MemTotal:       16384000 kB\n")

    def smi(*args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout="RTX 4070, 12282, 300\nNo devices were found, x, y\n")

    hardware, _ = advisor.read_local(run=smi, root=str(tmp_path), now=NOW)

    assert hardware["gpus"] == [{"name": "RTX 4070", "memory_mb": 12282, "used_mb": 300}]
    assert hardware["ram_mb"] == 16000

    def none(*args, **kwargs):
        raise FileNotFoundError

    hardware, _ = advisor.read_local(run=none, root=str(tmp_path), now=NOW)

    assert hardware["gpus"] == [] and hardware["ram_mb"] == 16000


def _ssh_settings():
    return Settings("http://gpu-box:11434", [UpdateHost(name="gpu-box", host="gpu-box")])


def test_detect_ssh_uses_script_hardware_and_saves(temp_db):
    payload = {"hardware": {"gpus": [{"name": "RTX 3090", "memory_mb": 24576, "used_mb": 10}], "ram_mb": 32000,
                            "arch": "x86_64"}}
    hardware, reason = advisor.detect(_ssh_settings(), now=NOW, check=lambda host: (payload, None))

    assert reason is None and hardware["source"] == "ssh" and hardware["machine"] == "gpu-box"
    assert PostureStore().statuses()["ai_hardware"]["detail"]["gpus"][0]["name"] == "RTX 3090"
    assert UpdateStore().rows()["gpu-box"]["payload"] == payload


def test_detect_ssh_old_script_says_update_it(temp_db):
    hardware, reason = advisor.detect(_ssh_settings(), now=NOW, check=lambda host: ({"hardware": None}, None))

    assert hardware is None and "update lanxang-update-status on gpu-box" in reason
    assert "ai_hardware" not in PostureStore().statuses()


def test_detect_local_failure_saves_nothing(temp_db):
    assert advisor.detect(Settings(), now=NOW, local=lambda: (None, "nope")) == (None, "nope")
    assert advisor.saved() is None


def test_choose_12gb(temp_db):
    hardware = advisor.choose("12", NOW)

    assert hardware["gpus"] == [{"name": "12 GB GPU", "memory_mb": 12288, "used_mb": None}]
    assert hardware["unified"] is False and hardware["source"] == "you" and advisor.saved() == hardware


def test_choose_unified(temp_db):
    hardware = advisor.choose("unified", NOW)

    assert hardware["ram_mb"] == 65536 and hardware["unified"] is True and hardware["gpus"] == []


def test_gb10_is_unified():
    assert advisor.is_unified([{"name": "NVIDIA GB10"}])
    assert advisor.is_unified([{"name": "AMD Radeon 8060S"}])
    assert not advisor.is_unified([{"name": "RTX 4070"}])


def _hw(gpu_mb=12282, ram_mb=32768, used=None, unified=False):

    gpus = [{"name": "GPU", "memory_mb": gpu_mb, "used_mb": used}] if gpu_mb else []
    return {"gpus": gpus, "ram_mb": ram_mb, "unified": unified}


def _entry(model, gb, overall, label, seconds=1.0):

    return {"model": model, "memory_gb": gb, "overall": overall, "label": label, "median_seconds": seconds}


def _suggested(hw, own=None, installed=None):

    from lanxang.intelligence import evals

    return advisor.advise(hw, evals.load_scorecard(), own or {}, installed)


def test_usable_one_gpu():
    assert advisor.usable_gb(_hw()) == pytest.approx(10.49, abs=0.01)


def test_usable_two_gpus_summed():
    hw = {"gpus": [{"memory_mb": 12282}, {"memory_mb": 8192}], "ram_mb": None, "unified": False}
    assert advisor.usable_gb(hw) == pytest.approx(18.49, abs=0.01)


def test_usable_unified():
    assert advisor.usable_gb(_hw(0, 131072, unified=True)) == 96.0


def test_usable_cpu_only():
    assert advisor.usable_gb(_hw(0, 8192)) == 0.0


def test_fit_labels():
    assert advisor.fit(6.0, _hw()) == "fits"
    assert advisor.fit(11.7, _hw()) == "slow"
    assert advisor.fit(40, _hw(ram_mb=8192)) is None
    assert advisor.fit(40, _hw(0, 65536, unified=True)) == "fits"
    assert advisor.fit(58, _hw(0, 65536, unified=True)) == "slow"


def test_suggest_on_4070_goes_by_analyst_and_chat():
    result = _suggested(_hw())                     # no model is Recommended at chat; best mean of the two ratings
    assert result["suggested"]["model"] == "qwen3:14b"
    assert result["why"] == "No Recommended model fits; this is the best that does (Usable)."


def test_own_result_beats_shipped():
    own = {"qwen3:8b": {"overall": 88, "label": "Recommended", "date": "2026-12-01"}}
    result = _suggested(_hw(), own)
    assert result["suggested"]["model"] == "qwen3:8b"
    assert result["suggested"]["own"]["overall"] == 88


def test_no_recommended_fits_falls_back_to_usable():
    result = _suggested(_hw(6144, None))
    assert result["suggested"]["model"] == "qwen3:4b"
    assert result["why"] == "No Recommended model fits; this is the best that does (Usable)."


def test_nothing_fits():
    result = _suggested(_hw(0, 4096))
    assert result["suggested"] is None
    assert "no rated model fits" in result["why"].lower()


def test_faster_runner_up():
    card = [_entry("a", 5, 90, "Recommended", 2.0), _entry("b", 5, 85, "Recommended", 1.0)]
    result = advisor.advise(_hw(), card, {}, None)
    assert result["suggested"]["model"] == "a"
    assert result["runner_up"]["model"] == "b"


def test_installed_unrated_listed():
    result = _suggested(_hw(), installed=["llama3.1:latest", "mymodel:7b"])
    rows = {row["model"]: row for row in result["rows"]}
    assert rows["llama3.1:8b"]["installed"] is False
    assert result["unrated"] == [{"name": "llama3.1:latest", "own": None, "own_chat": None},
                                {"name": "mymodel:7b", "own": None, "own_chat": None}]


def test_unrated_model_carries_the_owners_own_test_result():
    own = {"mymodel:7b": {"overall": 71, "label": "Usable", "date": "2026-12-01"}}
    result = _suggested(_hw(), own=own, installed=["mymodel:7b"])

    assert result["unrated"] == [{"name": "mymodel:7b", "own": own["mymodel:7b"], "own_chat": None}]
    assert all(row["model"] != "mymodel:7b" for row in result["rows"])      # shown, never suggested


def test_quantised_tag_is_not_the_rated_model():
    row = _suggested(_hw(), installed=["qwen3:8b-q4_K_M"])["rows"]
    assert {r["model"]: r["installed"] for r in row}["qwen3:8b"] is False


def test_ollama_unreachable_still_rates():
    result = _suggested(_hw())
    assert result["rows"] and result["unrated"] == []
    assert {row["installed"] for row in result["rows"]} == {None}


def test_busy_warning():
    result = _suggested(_hw(used=7838))
    assert result["busy_warning"] == ("7.7 GB was in use by other programs at the last check; loading may fail "
                                      "while they run.")
    assert _suggested(_hw(used=0))["busy_warning"] is None


def test_own_results_from_statuses():
    statuses = {"analyst_test:qwen3:8b": {"ok": True, "detail": {"overall": 88, "label": "Recommended"}, "updated_at": NOW},
                "ai_hardware": {"ok": True, "detail": {}, "updated_at": NOW}}
    assert advisor.own_results(statuses) == {"qwen3:8b": {"overall": 88, "label": "Recommended", "date": "2026-12-01"}}


def test_own_results_from_real_store(temp_db):
    store = PostureStore()
    store.set_status("analyst_test:qwen3:8b", True, {"overall": 88, "label": "Recommended"}, NOW)
    store.set_status("analyst_test:broken", True, {"model": "broken"}, NOW)
    assert advisor.own_results(store.statuses()) == {"qwen3:8b": {"overall": 88, "label": "Recommended", "date": "2026-12-01"}}


# --- the container fallback: Ollama on localhost, Lanxang in Docker, the same machine listed under Updates


def _docker_settings(*hosts):
    return Settings("http://localhost:11434", list(hosts))


def test_container_without_gpu_reads_this_machine_over_ssh(temp_db, monkeypatch):
    monkeypatch.setattr(advisor.socket, "gethostname", lambda: "gpu-box")
    monkeypatch.setattr(advisor.socket, "getfqdn", lambda: "gpu-box.example.org")
    other = UpdateHost(name="nas", host="192.0.2.40")
    same = UpdateHost(name="this one", host="GPU-Box.example.org")
    payload = {"hardware": {"gpus": [{"name": "RTX 4070", "memory_mb": 12282, "used_mb": 0}], "ram_mb": 32000}}
    asked = []

    hardware, reason = advisor.detect(_docker_settings(other, same), now=NOW, local=lambda: (None, advisor.NO_GPU),
                                      check=lambda host: (asked.append(host.name), (payload, None))[1])

    assert reason is None and asked == ["this one"]
    assert hardware["source"] == "ssh" and hardware["machine"] == "this one"


def test_container_fallback_matches_one_of_lanxangs_own_ips(temp_db, monkeypatch):
    monkeypatch.setattr(advisor.socket, "gethostname", lambda: "lanxang")
    monkeypatch.setattr(advisor.socket, "getfqdn", lambda: "lanxang")

    assert advisor.this_machine_host(_docker_settings(UpdateHost(name="me", host="192.0.2.9"))).name == "me"
    assert advisor.this_machine_host(_docker_settings(UpdateHost(name="nas", host="192.0.2.40"))) is None


def test_container_without_matching_host_gives_the_actionable_reason(temp_db, monkeypatch):
    monkeypatch.setattr(advisor.socket, "gethostname", lambda: "lanxang")
    monkeypatch.setattr(advisor.socket, "getfqdn", lambda: "lanxang")

    def never(host):
        raise AssertionError("no SSH without a matching host")

    hardware, reason = advisor.detect(_docker_settings(UpdateHost(name="nas", host="192.0.2.40")), now=NOW,
                                      local=lambda: (None, advisor.NO_GPU), check=never)

    assert hardware is None and "list this machine under Updates (Setup \u2192 Updates) or choose below" in reason


# --- unified memory


def test_gb10_with_no_vram_figure_is_kept_and_unified(tmp_path):
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc/meminfo").write_text("MemTotal:       131072000 kB\n")

    def smi(*args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout="NVIDIA GB10, [N/A], [N/A]\nRTX 4070, [N/A], [N/A]\n")

    hardware, _ = advisor.read_local(run=smi, root=str(tmp_path), now=NOW)

    assert hardware["gpus"] == [{"name": "NVIDIA GB10", "memory_mb": None, "used_mb": None}]
    assert hardware["unified"] is True
    assert advisor.usable_gb(hardware) == pytest.approx(0.75 * 128000 / 1024)
    assert advisor.free_gb(hardware) is None


def test_small_amd_vram_with_lots_of_ram_is_a_likely_apu(tmp_path):
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc/meminfo").write_text("MemTotal:       65536000 kB\n")
    card = tmp_path / "sys/class/drm/card0/device"
    card.mkdir(parents=True)
    (card / "mem_info_vram_total").write_text(str(512 * 1048576))

    def none(*args, **kwargs):
        raise FileNotFoundError

    hardware, _ = advisor.read_local(run=none, root=str(tmp_path), now=NOW)

    assert hardware["unified"] is True and advisor.usable_gb(hardware) == pytest.approx(0.75 * 64000 / 1024)

    amd = [{"name": "AMD GPU", "memory_mb": 512, "used_mb": None}]
    assert not advisor.likely_apu(amd, 16 * 1024)                                       # too little RAM to say
    assert not advisor.likely_apu([{"name": "AMD GPU", "memory_mb": 16368, "used_mb": None}], 65536)   # a real card


def _with_chat(entry, overall, label):
    return {**entry, "chat": {"overall": overall, "label": label, "scores": {}}}


def test_weak_chat_score_moves_the_suggestion():
    card = [_with_chat(_entry("a", 5, 90, "Recommended"), 50, "Not suited"),
            _with_chat(_entry("b", 5, 82, "Recommended"), 85, "Recommended")]
    result = advisor.advise(_hw(), card, {}, None)
    assert result["suggested"]["model"] == "b"
    rows = {row["model"]: row for row in result["rows"]}
    assert rows["a"]["chat"] == {"overall": 50, "label": "Not suited", "own": False, "date": None}


def test_chat_not_measured_goes_by_the_analyst_alone():
    card = [_entry("a", 5, 90, "Recommended"), _with_chat(_entry("b", 5, 85, "Recommended"), 80, "Recommended")]
    result = advisor.advise(_hw(), card, {}, None)
    assert result["suggested"]["model"] == "a"
    assert {row["model"]: row["chat"] for row in result["rows"]}["a"] is None


def test_testing_one_model_for_chat_does_not_favour_an_untested_one():
    card = [_entry("a", 5, 90, "Recommended"), _entry("b", 5, 85, "Recommended")]
    own_chat = {"a": {"overall": 70, "label": "Usable", "date": "2026-12-01"}}
    result = advisor.advise(_hw(), card, {}, None, own_chat)
    assert result["suggested"]["model"] == "a"
    assert result["suggested"]["chat"] == {"overall": 70, "label": "Usable", "own": True, "date": "2026-12-01"}


def test_own_chat_result_beats_shipped_chat():
    card = [_with_chat(_entry("a", 5, 90, "Recommended"), 85, "Recommended")]
    own_chat = {"a": {"overall": 40, "label": "Not suited", "date": "2026-12-01"}}
    result = advisor.advise(_hw(), card, {}, ["a", "x:1"], own_chat)
    assert result["rows"][0]["chat"] == {"overall": 40, "label": "Not suited", "own": True, "date": "2026-12-01"}
    assert result["suggested"] is None
    assert result["why"] == "No model that fits rates Usable or better."


def test_own_results_reads_chat_prefix_separately():
    statuses = {"analyst_test:m": {"ok": True, "detail": {"overall": 80, "label": "Recommended"}, "updated_at": NOW},
                "chat_test:m": {"ok": True, "detail": {"overall": 60, "label": "Usable"}, "updated_at": NOW}}
    assert advisor.own_results(statuses)["m"]["overall"] == 80
    assert advisor.own_results(statuses, "chat_test")["m"]["overall"] == 60
