import pytest

from lanxang.events import EventBus
from lanxang.plugins.base import LanxangPlugin
from lanxang.plugins.loader import discover_plugins
from lanxang.plugins.manager import PluginManager


def test_lanxang_plugin_cannot_be_instantiated_directly():

    with pytest.raises(TypeError):
        LanxangPlugin()


class FakeRuntime:

    def __init__(self):
        self.events = EventBus()


class FakePlugin(LanxangPlugin):

    name = "Fake"
    version = "0.0.1"

    def initialize(self, runtime):
        self.initialized_with = runtime

    def discover(self):
        return {"fake": True}


def test_plugin_manager_initialize_publishes_loaded_event():

    manager = PluginManager()
    manager.register(FakePlugin())

    runtime = FakeRuntime()
    received = []

    runtime.events.subscribe("lanxang.plugin.loaded", received.append)

    manager.initialize(runtime)

    assert len(received) == 1
    assert received[0].payload == {"plugin": "Fake"}
    assert manager.get_plugins()[0].initialized_with is runtime


def test_plugin_manager_discover_all_aggregates_results():

    manager = PluginManager()
    manager.register(FakePlugin())

    assert manager.discover_all() == {"Fake": {"fake": True}}


def test_discover_plugins_finds_docker_plugin():

    plugins = discover_plugins()

    names = [p.name for p in plugins]

    assert "Docker" in names


def test_discover_plugins_finds_libvirt_plugin():

    plugins = discover_plugins()

    by_name = {p.name: p for p in plugins}

    assert "Libvirt" in by_name
    assert by_name["Libvirt"].category == "virtualization"
    assert by_name["Docker"].category == "containers"


def test_plugin_category_defaults_to_unknown():
    """
    A plugin that forgets to set category shouldn't silently land in
    someone else's category - LanxangEnvironmentContext.update() only
    recognizes real category names, so "unknown" is a safe no-op.
    """

    assert FakePlugin().category == "unknown"
