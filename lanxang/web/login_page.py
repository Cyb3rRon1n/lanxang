"""Sign-in and first-run setup pages: plain HTML forms and the brand, no nav (the only script is the theme pick)."""

from lanxang.web.auth import MIN_PASSWORD
from lanxang.web.render import FAVICON, PAGE_STYLE, THEME_SCRIPT, _esc, logo


CARD_STYLE = """
.brand { display:flex; align-items:center; justify-content:center; gap:12px; margin:10vh auto 20px;
         font-size:1.5rem; font-weight:700; color:var(--text); }
.brand .name { display:flex; flex-direction:column; line-height:1.1; }
.brand small { font:500 .8125rem "Noto Sans Lao", sans-serif; color:var(--gold-text); letter-spacing:.02em; }
.brand .dk, :root[data-theme="dark"] .brand .lt { display:none; } :root[data-theme="dark"] .brand .dk { display:inline-flex; }
.auth { max-width:360px; margin:0 auto 32px; padding:28px 24px; background:var(--surface);
        border:1px solid var(--line); border-radius:12px; }
.auth h1 { margin:0 0 6px; font-size:1.3rem; }
.auth label { display:block; margin:14px 0 6px; color:var(--muted); font-size:.9rem; }
.auth input { width:100%; }
.auth button { margin-top:20px; width:100%; }
.auth .error { margin:12px 0 0; color:var(--red); }
.auth .hint { color:var(--muted); font-size:.85rem; margin:8px 0 0; }
"""


def _page(title, body):

    return ("<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>Lanxang — {_esc(title)}</title>{FAVICON}{THEME_SCRIPT}<style>{PAGE_STYLE}{CARD_STYLE}</style></head><body>"
            f"<div class=\"brand\"><span class=\"lt\">{logo(44, light=True)}</span><span class=\"dk\">{logo(44)}</span>"
            "<span class=\"name\">Lanxang<small lang=\"lo\">ລ້ານຊ້າງ</small></span></div>"
            f"<main class=\"auth\">{body}</main></body></html>")


def render_login_page(error="", next_path="/"):

    return _page("Sign in", (
        "<h1>Sign in to Lanxang</h1>"
        "<form method=\"post\" action=\"/login\">"
        f"<input type=\"hidden\" name=\"next\" value=\"{_esc(next_path)}\">"
        "<label for=\"password\">Password</label>"
        "<input id=\"password\" name=\"password\" type=\"password\" autocomplete=\"current-password\" required autofocus>"
        + (f"<p class=\"error\" role=\"alert\">{_esc(error)}</p>" if error else "") +
        "<button class=\"primary\" type=\"submit\">Sign in</button></form>"
        "<p class=\"hint\">Forgot it? On the host: <code>docker compose exec -it lanxang lanxang auth password</code></p>"))


def render_setup_page(error=""):

    return _page("Set up", (
        "<h1>Welcome to Lanxang</h1>"
        "<p class=\"hint\">Set the admin password. The setup code is in the Lanxang log "
        "(<code>docker compose logs lanxang</code>) or from <code>docker compose exec lanxang lanxang auth setup-code</code>.</p>"
        "<form method=\"post\" action=\"/setup\">"
        "<label for=\"code\">Setup code</label>"
        "<input id=\"code\" name=\"code\" autocomplete=\"off\" required autofocus>"
        "<label for=\"password\">New password</label>"
        f"<input id=\"password\" name=\"password\" type=\"password\" autocomplete=\"new-password\" minlength=\"{MIN_PASSWORD}\" required>"
        "<label for=\"confirm\">Confirm password</label>"
        f"<input id=\"confirm\" name=\"confirm\" type=\"password\" autocomplete=\"new-password\" minlength=\"{MIN_PASSWORD}\" required>"
        + (f"<p class=\"error\" role=\"alert\">{_esc(error)}</p>" if error else "") +
        "<button class=\"primary\" type=\"submit\">Save and sign in</button></form>"))
