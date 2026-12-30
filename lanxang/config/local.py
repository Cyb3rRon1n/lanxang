"""
Settings saved from the web Setup page, kept beside the database (inventory/, the Docker data volume).

The config file stays the user's file: it is never rewritten, and any value it sets wins over a web-saved one.
settings.yaml only fills in what the config file leaves out. Secrets live apart in secrets.json (mode 600), keyed
by the environment variable names Lanxang already reads (LANXANG_UNIFI_PASS, LANXANG_SNMP_<NAME>_AUTH, ...).
load_config() puts them into the environment unless the real environment (.env) already sets them, so
settings.yaml can reference them as ${NAME} and secret values never appear in a settings file or a page.
"""

import functools
import json
import logging
import os
import re
import threading
from pathlib import Path

import yaml


SETTINGS_FILE = Path("inventory/settings.yaml")
SECRETS_FILE = Path("inventory/secrets.json")
NEW_CONFIG = Path("lanxang.yaml")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")

log = logging.getLogger(__name__)
_SAVING = threading.RLock()     # the web server answers each request in a thread: two saves never overlap

_APPLIED = set()     # environment keys this process set from secrets.json (so a later change can replace them)


def config_file():

    return NEW_CONFIG


def config_name():
    """The config file's name, for messages."""

    return NEW_CONFIG.name


def config_problem():
    """Why the config file can't be read, or "": docker makes an empty folder when a mounted file is missing."""

    return "lanxang.yaml is a folder, not your config file" if NEW_CONFIG.exists() and not NEW_CONFIG.is_file() else ""


class Unreadable(ValueError):
    """A saved settings file that exists but can't be read. Saving over it would erase what it holds."""


def _unreadable(path, strict):

    message = f"{path} exists but can't be read, so nothing was saved. Repair the file, or move it away to start over."
    if strict:
        raise Unreadable(message)
    log.warning("%s can't be read: what it sets is ignored until it is repaired", path)
    return {}


def _read_yaml(path, strict=False):

    try:
        data = yaml.safe_load(path.read_text() if path.exists() else "") or {}
    except (OSError, ValueError, yaml.YAMLError):
        return _unreadable(path, strict)

    return data if isinstance(data, dict) else _unreadable(path, strict)


def _write(path, text, mode):
    """Atomic write: a crash mid-save never leaves half a file, and secrets are never briefly world-readable."""

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as file:
        file.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _merge(base, patch):
    """patch into base; None removes a key; dicts merge, anything else replaces."""

    out = dict(base)
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict):
            out[key] = _merge(out[key] if isinstance(out.get(key), dict) else {}, value)
        else:
            out[key] = value

    return {key: value for key, value in out.items() if value != {}}


def layered(user, web):
    """The effective settings: web values only where the user's config file has none."""

    out = dict(web)
    for key, value in user.items():
        out[key] = layered(value, web[key]) if isinstance(value, dict) and isinstance(web.get(key), dict) else value

    return out


def read_settings():

    return _read_yaml(SETTINGS_FILE)


def save_settings(patch):

    with _SAVING:
        write_settings(_merge(read_settings(), patch))


def write_settings(data):
    """Replace the whole settings file in one atomic write (no merge). Raises Unreadable when the file there now
    can't be read: data was built from an empty one then."""

    with _SAVING:
        _read_yaml(SETTINGS_FILE, strict=True)
        _write(SETTINGS_FILE, yaml.safe_dump(data, sort_keys=False), 0o644)


@functools.lru_cache(maxsize=2)
def _user_file(file, changed, size):
    """The config file, parsed once per version of it: the Setup page asks locked() about every field. Read only."""

    return _read_yaml(file)


def locked(path):
    """True when the config file sets this setting (a tuple of keys), so the Setup page shows it read-only."""

    file = config_file()
    try:
        stat = file.stat()
        node = _user_file(file, stat.st_mtime_ns, stat.st_size)
    except OSError:                          # no config file, or one that can't be read
        node = _read_yaml(file)
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return False
        node = node[key]

    return True


def _read_secrets(strict=False):

    try:
        data = json.loads(SECRETS_FILE.read_text()) if SECRETS_FILE.exists() else {}
    except (OSError, ValueError):
        data = None

    if not isinstance(data, dict):
        return _unreadable(SECRETS_FILE, strict)
    return {k: v for k, v in data.items() if isinstance(v, str)}


def secret_names():
    """Which secrets are saved - never their values."""

    return set(_read_secrets())


def save_secrets(values):
    """{ENV_NAME: value}; None or "" removes one."""

    for name in values:
        if not ENV_NAME.match(name):
            raise ValueError(f"not an environment variable name: {name!r}")
    with _SAVING:
        current = _read_secrets(strict=True)
        for name, value in values.items():
            if value:
                current[name] = value
            else:
                current.pop(name, None)
        _write(SECRETS_FILE, json.dumps(current, indent=1), 0o600)


def apply_secrets(environ=None):
    """Put saved secrets into the environment; a variable the real environment sets always wins."""

    environ = os.environ if environ is None else environ
    stored = _read_secrets()
    for name in list(_APPLIED):
        if name not in stored:
            environ.pop(name, None)
            _APPLIED.discard(name)
    for name, value in stored.items():
        if name in _APPLIED or not environ.get(name):      # an empty variable (compose's ${X:-}) counts as unset
            environ[name] = value
            _APPLIED.add(name)


SECRET_KEY = re.compile(r"password|token_value|^token$|api_key|webhooks|apprise")


def redacted(data):
    """A config dump fit to print: secret values (and webhook/Apprise URLs, which carry their tokens) as ***."""

    if isinstance(data, dict):
        return {key: ("***" if value and SECRET_KEY.search(str(key)) else redacted(value)) for key, value in data.items()}
    if isinstance(data, list):
        return [redacted(item) for item in data]
    return data
