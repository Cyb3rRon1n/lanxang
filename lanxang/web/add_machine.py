"""
Servers > Updates > Add a machine: one form, then the fixed setup steps, each shown in a log on the page as it
happens - reach the machine, run the setup (with an admin password, once) or use the setup you pasted, read its
updates, check the install key, save it. Not a terminal: nothing typed in the form runs on a machine; the only thing
that runs there is tools/lanxang-updates-setup.sh, through lanxang.updates.apply.install_with_password. The password
lives in this one thread until that connection ends - never in the log, the state the page reads, or a file.
"""

import socket
import threading

from lanxang.clock import utcnow
from lanxang.web.settings_page import READ_ONLY, ROLES      # the Setup card's choices: one list

METHODS = ("password", "command")
MAX_LINES = 400


def _connect(host, port):
    """(ok, error): does anything accept a TCP connection there within 5 s?"""

    try:
        socket.create_connection((host, port), timeout=5).close()
    except OSError as error:
        return False, error.strerror or str(error)
    return True, None


def _install(host, port, admin_user, password, write, on_line, drives=False):

    from lanxang.updates import apply
    from lanxang.updates.collect import public_key

    read = public_key()
    if not read:
        return False, "ssh-keygen isn't installed on the Lanxang machine"
    return apply.install_with_password(host, port, admin_user, password, read, apply.apply_key() if write else None,
                                       on_line=on_line, drives=drives)


def _check(host):

    from lanxang.updates.collect import check_ssh

    return check_ssh(host)


def _pinned(host):

    from lanxang.updates.apply import check_pinned

    return check_pinned(host)


def _save(form):

    from lanxang.config import local
    from lanxang.web.settings_page import _update_host_changes

    settings, _ = _update_host_changes(form, False)
    local.save_settings(settings)


def _status_save(name, payload, now):

    from lanxang.updates import UpdateStore

    UpdateStore().save(name, "ssh", payload, None, now)


def _locked():

    from lanxang.config import local

    return local.locked(("updates", "hosts"))


class AddMachine:
    """One machine at a time. state() is what the page polls: running, name, lines [{kind, text}], ok."""

    def __init__(self, thread_factory=threading.Thread, connect=_connect, install=_install, check=_check,
                 pinned=_pinned, save=_save, status_save=_status_save, locked=_locked):

        self.thread_factory, self.connect, self.install, self.check = thread_factory, connect, install, check
        self.pinned, self.save, self.status_save, self.locked = pinned, save, status_save, locked
        self.lock = threading.Lock()
        self.task = {"running": False, "name": "", "lines": [], "ok": None, "finished_at": None}

    def state(self):

        with self.lock:
            return {**self.task, "lines": list(self.task["lines"])}

    def start(self, body):
        """(ok, error). Checks the form, then runs the steps in the background."""

        body = body if isinstance(body, dict) else {}
        form = {key: str(body.get(key) or "").strip() for key in ("name", "host", "port", "role", "method", "admin_user")}
        password = str(body.get("admin_password") or "")
        drives = body.get("drives") in (True, "true", "on", "1")
        form["port"] = form["port"] or "22"
        form["role"] = form["role"] or READ_ONLY
        form["method"] = form["method"] or "password"
        if not form["name"]:
            return False, "Give the machine a name."
        if not form["host"]:
            return False, "Enter the machine's address."
        if any(c.isspace() for c in form["host"]) or form["host"].startswith("-"):
            return False, "The address looks wrong - an IP like 192.0.2.10 or a name like media.lan."
        if not form["port"].isdigit() or not 0 < int(form["port"]) < 65536:
            return False, "The SSH port is a number like 22."
        if form["role"] not in (READ_ONLY, *ROLES):
            return False, "Pick what Lanxang may do there."
        if form["method"] not in METHODS:
            return False, "Pick how Lanxang gets in."
        if form["method"] == "password" and not (form["admin_user"] and password):
            return False, "Enter the admin user and its password - or pick the command to paste instead."
        if self.locked():
            return False, ("Your machines are listed in the config file (updates.hosts in lanxang.yaml), so Lanxang "
                           "can't add one here. Add it there, or move the list out of the file to manage it here.")
        with self.lock:
            if self.task["running"]:
                return False, f"Already adding {self.task['name']} - wait for it to finish."
            self.task = {"running": True, "name": form["name"], "lines": [], "ok": None, "finished_at": None}
        try:
            self.thread_factory(target=self._run, args=(form, password, drives), daemon=True).start()
        except Exception as error:            # otherwise the slot would stay "running" forever
            self._end(False, f"Couldn't start: {error}")
            return False, "Couldn't start - try again."
        return True, None

    def _line(self, kind, text, secret=""):

        text = str(text)
        if secret:
            text = text.replace(secret, "•••")
        with self.lock:
            self.task["lines"] = (self.task["lines"] + [{"kind": kind, "text": text[:400]}])[-MAX_LINES:]

    def _end(self, ok, text):

        self._line("ok" if ok else "bad", text)
        with self.lock:
            self.task.update(running=False, ok=ok, finished_at=utcnow().isoformat())

    def _run(self, form, password, drives=False):

        try:
            self._steps(form, password, drives)
        except Exception as error:            # the page must always see an end
            text = f"Something went wrong: {type(error).__name__}: {error}"
            self._end(False, (text.replace(password, "•••") if password else text)[:300])

    def _steps(self, form, password, drives=False):

        from lanxang.config.models import ApplyHost, UpdateHost

        name, address, port, role = form["name"], form["host"], int(form["port"]), form["role"]
        installs = role != READ_ONLY

        def step(text):
            self._line("step", text)

        step(f"Is {address} answering on port {port}?")
        ok, error = self.connect(address, port)
        if not ok:
            return self._end(False, f"Nothing answered on {address}:{port} ({error}). Check the address, that the "
                                    "machine is on, and that SSH runs on that port.")
        self._line("ok", "It answers.")

        if form["method"] == "password":
            step(f"Signing in as {form['admin_user']} and running the setup - this can take a minute...")
            ok, message = self.install(address, port, form["admin_user"], password, installs,
                                       lambda line: self._line("out", line, password), **({"drives": True} if drives else {}))
            password = ""                    # done with it
            if not ok:
                hint = (" - check the admin user and password." if "Permission denied" in message
                        else " - check the password, and that the admin user may use sudo." if "sudo" in message else "")
                return self._end(False, f"The setup didn't finish: {message}{hint}")
            self._line("ok", "Setup done.")
        else:
            step("Using the setup command you ran on the machine.")

        host = UpdateHost(name=name, host=address, port=port, apply=ApplyHost(role=role) if installs else None)
        step("Reading its updates with the read-only key...")
        payload, error = self.check(host)
        if error:
            return self._end(False, f"Couldn't read it: {error}." + (
                " Did the setup command finish without errors on the machine? Run it again, then press Add machine."
                if form["method"] == "command" else ""))
        pending, security = payload.get("pending"), payload.get("security") or 0
        self._line("ok", f"{payload.get('os') or 'It'} answered: " + (
            "no package lists yet" if pending is None else "up to date" if not pending
            else f"{pending} update{'s' if pending != 1 else ''} waiting"
                 + (f", {security} security" if security else "")) + ".")

        if installs:
            step("Checking the install key can run its one script and nothing else...")
            ok, message = self.pinned(host)
            if not ok:
                return self._end(False, f"{message}. Nothing was saved - run the setup again with the role picked.")
            self._line("ok", message)

        step(f"Saving {name}...")
        try:
            self.save({**form, "user": "lanxang-updates"})
        except ValueError as error:
            return self._end(False, str(error))
        self.status_save(name, payload, utcnow())
        self._end(True, f"{name} is added" + (f" and can install updates ({role})." if installs else " (shows updates only).")
                  + " Its card is on this page.")


ADD = AddMachine()
