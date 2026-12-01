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

    assert advisor.read_local(run=run, root=str(tmp_path)) == (None, "no GPU visible from where Lanxang runs (normal in Docker)")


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
