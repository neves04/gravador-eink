"""Login and request checks shared by the dashboard pages.

HTTP Basic auth (any user name, the dashboard password). Browsers also send Basic
credentials with cross-site requests, so every state-changing POST must come from this
same site (Origin or Referer header matching Host)."""
import base64
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse

from . import i18n


class Auth:
    def __init__(self, rt):
        self.rt = rt

    def ok(self, request: Request) -> bool:
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Basic "):
            return False
        try:
            _, _, pw = base64.b64decode(auth[6:]).decode().partition(":")
        except Exception:  # noqa: BLE001
            return False
        return self.rt.check_password(pw)

    def lang(self, request: Request) -> str:
        return self.rt.ui_lang(request.headers.get("accept-language"))

    def tr(self, request: Request) -> i18n.Translator:
        return i18n.translator(self.lang(request))

    def deny(self, request: Request):
        if not self.rt.has_password():  # fresh install: nothing to log in with yet
            return RedirectResponse("/setup", status_code=303)
        return HTMLResponse(self.tr(request)("Authentication required"), status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="gravador", charset="UTF-8"'})

    @staticmethod
    def same_site(request: Request) -> bool:
        src = request.headers.get("origin") or request.headers.get("referer")
        return bool(src) and urlparse(src).netloc == request.headers.get("host")

    def guard_page(self, request: Request):
        """For GET pages: None if allowed, else the response to return."""
        return None if self.ok(request) else self.deny(request)

    def guard_post(self, request: Request):
        """For POST actions: login plus same-site origin."""
        if not self.ok(request):
            return self.deny(request)
        if not self.same_site(request):
            return PlainTextResponse("cross-site request refused", status_code=403)
        return None
