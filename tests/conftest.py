import lanxang.alerts as alerts_module
import lanxang.alerts.outbox as outbox_module
import pytest
from sqlalchemy import create_engine

import lanxang.devices.store as devices_store_module
import lanxang.knowledge.queries as queries_module
import lanxang.knowledge.store as store_module
import lanxang.monitoring.uptime as uptime_module
import lanxang.posture.store as posture_store_module
import lanxang.updates as updates_module
import lanxang.updates.jobs as update_jobs_module
import lanxang.wiring.store as wiring_store_module
from lanxang.database.models import Base


@pytest.fixture
def isolated_cwd(tmp_path, monkeypatch):
    """
    Run a test from an empty temp directory so it never reads the
    developer's real lanxang.yaml or writes into the real repo.
    """

    monkeypatch.chdir(tmp_path)

    return tmp_path


@pytest.fixture
def temp_db(tmp_path, monkeypatch, own_db):
    """
    Point KnowledgeStore/KnowledgeQueries at a throwaway SQLite file
    instead of the committed inventory/lanxang.db.

    store.py and queries.py each did `from lanxang.database.engine import
    engine`, binding the name locally - patching
    lanxang.database.engine.engine would not affect those already-bound
    references, so the importing modules' attributes are patched
    directly instead.
    """

    engine = create_engine(
        f"sqlite:///{tmp_path / 'test-lanxang.db'}"
    )

    Base.metadata.create_all(engine)

    monkeypatch.setattr(store_module, "engine", engine)
    monkeypatch.setattr(queries_module, "engine", engine)
    monkeypatch.setattr(devices_store_module, "engine", engine)
    monkeypatch.setattr(posture_store_module, "engine", engine)
    monkeypatch.setattr(wiring_store_module, "engine", engine)
    monkeypatch.setattr(alerts_module, "engine", engine)
    monkeypatch.setattr(outbox_module, "engine", engine)
    monkeypatch.setattr(uptime_module, "engine", engine)
    monkeypatch.setattr(updates_module, "engine", engine)
    monkeypatch.setattr(update_jobs_module, "engine", engine)

    yield engine

    engine.dispose()


@pytest.fixture(autouse=True)
def own_db(tmp_path, monkeypatch):
    """What the code records on the side (an undelivered alert, how the AI model is doing) never lands in the
    developer's real database, in tests that don't ask for temp_db."""

    engine = create_engine(f"sqlite:///{tmp_path / 'side.db'}")
    for module in (outbox_module, posture_store_module, alerts_module):
        monkeypatch.setattr(module, "engine", engine)


@pytest.fixture(autouse=True)
def no_test_alert_thread(monkeypatch):
    """`posture watch` answers Setup's test alerts from a thread that never ends: it would outlive the test, on that
    test's fake clock."""

    from lanxang.alerts import remote_test
    monkeypatch.setattr(remote_test, "serve", lambda: None)


@pytest.fixture(autouse=True)
def chat_flag_reset(monkeypatch):
    """The web server sets lanxang.web.render.AI_ON per request; put it back so one test's server can't hide the
    chat from the next test's pages."""

    from lanxang.web import render
    monkeypatch.setattr(render, "AI_ON", True)
    monkeypatch.setattr(render, "DISPLAY", None)
    monkeypatch.setattr(render, "AI_PROVIDER", "none")
    monkeypatch.setattr(render, "AI_MODEL", "")


@pytest.fixture(autouse=True)
def no_network_lookups(monkeypatch):
    """Tests never ask the real LAN (mDNS / UPnP), never download the MAC maker list and never resolve a download
    server's name; the tests for those pieces call them with fakes."""

    from lanxang.devices import discover, identify
    from lanxang.posture.collectors import asn

    def offline(*args, **kwargs):
        raise OSError("tests are offline")

    monkeypatch.setattr(discover, "mdns", lambda timeout=2.5: {})
    monkeypatch.setattr(discover, "ssdp", lambda timeout=2.5, fetch=None: {})
    monkeypatch.setattr(identify, "GET", offline)
    monkeypatch.setattr(asn, "RESOLVE", offline)
    from lanxang.monitoring import internet
    monkeypatch.setattr(internet, "_connect", lambda host, port, timeout: (5.0, False))
    monkeypatch.setattr(internet, "_gateway", lambda: None)
    monkeypatch.setattr(internet, "_ask", lambda server, name, timeout: 5.0)
    monkeypatch.setattr(internet, "_system", lambda name, timeout: 5.0)
