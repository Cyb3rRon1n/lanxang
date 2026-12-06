from lanxang.config.loader import load_config
from lanxang.config.models import LanxangConfig, ProxmoxConfig
from lanxang.config.writer import write_config, write_setup_log


def test_write_config_round_trips_through_load_config(isolated_cwd):

    config = LanxangConfig(
        name="homelab",
        proxmox=ProxmoxConfig(
            enabled=True,
            host="192.168.1.10",
            user="lanxang@pve",
            token_name="lanxang-token",
            token_value="secret-value"
        )
    )

    write_config(config)

    loaded = load_config()

    assert loaded.name == "homelab"
    assert loaded.proxmox.enabled is True
    assert loaded.proxmox.host == "192.168.1.10"
    assert loaded.proxmox.token_value == "secret-value"


def test_write_setup_log_creates_directory_and_file(isolated_cwd):

    assert not (isolated_cwd / "logs").exists()

    log_path = write_setup_log(["line one", "line two"])

    assert log_path.parent.resolve() == isolated_cwd / "logs"
    assert log_path.name.startswith("lanxang-init-")
    assert log_path.name.endswith(".log")
    assert log_path.read_text() == "line one\nline two\n"
