from pathlib import Path

from lanxang.config import local


def test_a_docker_made_folder_is_named(isolated_cwd):
    assert local.config_problem() == ""
    Path("lanxang.yaml").mkdir()
    assert local.config_problem() == "lanxang.yaml is a folder, not your config file"


def test_only_the_lanxang_command():
    import tomllib
    scripts = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts == {"lanxang": "lanxang.cli:app"}
