"""
/admin: the private panel (#198), its sign-in, its data routes and the course map upload.

The owner signs in with ADMIN_TOKEN, read on each request; unset or blank, every route here
answers 404. A good sign-in gets a cookie holding only its expiry time and an HMAC of it, keyed
from the token, so it cannot be altered and dies when the token changes. These routes ignore
DEMO_TOKEN and never read a token from the URL. Every answer carries the headers in HEADERS
(set by the app's middleware, so a 404 or a 422 carries them too).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ValidationError

from src import course_graph
from src.server import panel
from src.server.guards import RateLimiter, client_ip

PAGE = Path(__file__).with_name("admin.html")
COOKIE = "admin_session"
SESSION_S = 12 * 3600
LOGIN_MAX_BYTES = 1024
HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'",
}


class Login(BaseModel):
    token: str


def _token() -> str:
    return os.environ.get("ADMIN_TOKEN", "").strip()


def _bytes(text: str) -> bytes:
    return text.encode("utf-8", "surrogatepass")


def _signature(token: str, expires: str) -> str:
    key = hmac.new(_bytes(token), b"learnfaster admin session", hashlib.sha256).digest()
    return hmac.new(key, _bytes(expires), hashlib.sha256).hexdigest()


def _signed_in(request: Request, token: str) -> bool:
    expires, _, signature = request.cookies.get(COOKIE, "").partition(".")
    if not hmac.compare_digest(_bytes(signature), _bytes(_signature(token, expires))):
        return False
    return int(expires) > time.time()  # ours: the signature matched


def _configured() -> str:
    token = _token()
    if not token:
        raise HTTPException(status_code=404, detail="Not Found")
    return token


def _owner(request: Request, token: str = Depends(_configured)) -> None:
    if not _signed_in(request, token):
        raise HTTPException(status_code=401, detail="unauthorized")


def _page(status: int) -> HTMLResponse:
    """The one page, signed in or not: it holds no data. Only its own scripts may run."""
    html = PAGE.read_text(encoding="utf-8")
    scripts = " ".join(
        f"'sha256-{base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()}'"
        for s in re.findall(r"<script>(.*?)</script>", html, flags=re.S))
    policy = (f"default-src 'none'; script-src {scripts or repr('none')}; "
              "style-src 'unsafe-inline'; font-src 'self'; img-src 'self' data:; "
              "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
    return HTMLResponse(html, status_code=status, headers={"Content-Security-Policy": policy})


def make_router() -> APIRouter:
    """A router with its own limiters, so each app instance starts with a fresh count."""
    router = APIRouter(prefix="/admin", include_in_schema=False)
    per_client = RateLimiter(max_per_hour=5, window_s=60)  # 5 a minute from one client
    # All clients together: a made-up X-Forwarded-For gets past the one above.
    in_total = RateLimiter(max_per_hour=60)

    @router.get("")
    def page(request: Request, token: str = Depends(_configured)):
        return _page(200 if _signed_in(request, token) else 401)

    @router.post("/login", status_code=204)
    async def login(request: Request, token: str = Depends(_configured)):
        if not (per_client.check(client_ip(request)) and in_total.check("all")):
            return JSONResponse(status_code=429, content={"error": "too_many_attempts"})
        body = b""
        async for chunk in request.stream():  # stop reading once it is too big
            body += chunk
            if len(body) > LOGIN_MAX_BYTES:
                return Response(status_code=413)
        try:
            supplied = Login.model_validate_json(body).token
        except ValidationError:
            return Response(status_code=422)
        if not hmac.compare_digest(_bytes(supplied), _bytes(token)):
            return JSONResponse(status_code=401, content={"error": "unauthorized"})
        expires = str(int(time.time()) + SESSION_S)
        https = (request.url.scheme == "https" or request.headers.get(
            "x-forwarded-proto", "").split(",")[0].strip().lower() == "https")
        answer = Response(status_code=204)
        answer.set_cookie(COOKIE, f"{expires}.{_signature(token, expires)}", max_age=SESSION_S,
                          path="/admin", httponly=True, samesite="strict", secure=https)
        return answer

    @router.post("/logout", status_code=204, dependencies=[Depends(_configured)])
    def logout():
        answer = Response(status_code=204)
        answer.delete_cookie(COOKIE, path="/admin", httponly=True, samesite="strict")
        return answer

    @router.get("/api/overview", dependencies=[Depends(_owner)])
    def overview():
        return panel.overview()

    @router.get("/api/requests", dependencies=[Depends(_owner)])
    def requests(result: str | None = None, before: str | None = None, limit: int = 30):
        if result not in (None, "failed", "fallback"):
            raise HTTPException(status_code=422, detail="result must be failed or fallback")
        try:
            return panel.requests(result, before, max(1, min(limit, 100)))
        except ValueError:
            raise HTTPException(status_code=422, detail="bad before")

    @router.get("/api/requests/{trace_id}", dependencies=[Depends(_owner)])
    def one(trace_id: str):
        found = panel.request(trace_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Not Found")
        return found

    @router.get("/api/graphs", dependencies=[Depends(_owner)])
    def graphs():
        return {"graphs": course_graph.saved()}

    @router.post("/api/graphs", dependencies=[Depends(_owner)])
    async def add_graph(request: Request):
        """Keep a course map. The strict cookie means only this panel can send one; the answer is counts."""
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > course_graph.MAX_BYTES:
                return JSONResponse(status_code=413, content={"error": "The file is too big."})
        try:
            return course_graph.save(bytes(body))
        except ValueError as e:
            return JSONResponse(status_code=422, content={"error": str(e)})

    return router
