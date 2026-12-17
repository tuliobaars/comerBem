"""Local HTTP server (stdlib only) around ``comerbem.app.ComerBemApp``.

``python3 -m comerbem serve`` uses it. Host programs that already run a web server should mount
``ComerBemApp.wsgi`` instead (see ``comerbem.integracao``).
"""

from __future__ import annotations

import pathlib
import ssl
import sys
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from comerbem.app import (  # noqa: F401  (re-exported for callers/tests)
    CAPABILITIES,
    COOKIE,
    CSP,
    MAX_BODY,
    ComerBemApp,
    Headers,
    Identity,
    Request,
)
from comerbem.storage import MemoryStore, SQLiteStore

__all__ = ["CAPABILITIES", "COOKIE", "CSP", "ComerBemApp", "ComerBemServer", "Identity", "Request", "create_server"]


class ComerBemServer(ThreadingHTTPServer):
    """ThreadingHTTPServer serving one ComerBemApp."""

    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, server_address: tuple[str, int], app: ComerBemApp, ssl_context: ssl.SSLContext | None = None) -> None:
        self.app = app
        super().__init__(server_address, ComerBemHandler)
        if ssl_context is not None:
            self.socket = ssl_context.wrap_socket(self.socket, server_side=True)
        self.secure = ssl_context is not None

    # convenience accessors (kept for callers and tests of earlier versions)
    @property
    def store(self) -> MemoryStore | SQLiteStore | None:
        return self.app.store

    @property
    def contas(self) -> Any:
        return self.app.contas

    @property
    def catalog(self) -> dict[str, Any]:
        return self.app.catalog

    @property
    def client_catalog(self) -> dict[str, Any]:
        return self.app.client_catalog

    @property
    def multiusuario(self) -> bool:
        return self.app.multiusuario

    def household(self, casa: dict[str, Any]) -> Any:
        return self.app.household(casa)

    def close_stores(self) -> None:
        self.app.close()

    def handle_error(self, request: Any, client_address: Any) -> None:
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError, ssl.SSLError)):
            return  # the browser went away mid-response (reload, closed tab): nothing to report
        super().handle_error(request, client_address)


class ComerBemHandler(BaseHTTPRequestHandler):
    server: ComerBemServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        return None

    def _run(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        req = Request(method, parsed.path or "/", urllib.parse.parse_qs(parsed.query), Headers(self.headers.items()),
                      b"", self.server.secure)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:  # refuse from the header, before reading the body
            resp = self.server.app.json(req, {"ok": False, "erro": "corpo grande demais"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            self.close_connection = True
        else:
            req.body = self.rfile.read(length) if length > 0 else b""
            resp = self.server.app.handle(req)
        self.send_response(resp.status)
        for name, value in resp.headers:
            self.send_header(name, value)
        self.end_headers()
        if resp.body:
            self.wfile.write(resp.body)

    def do_GET(self) -> None:
        self._run("GET")

    def do_HEAD(self) -> None:
        self._run("HEAD")

    def do_POST(self) -> None:
        self._run("POST")


def create_server(
    db_path: str | pathlib.Path = ":memory:",
    host: str = "127.0.0.1",
    port: int = 8080,
    web_dir: pathlib.Path | None = None,
    framework: str = "lumen",
    exemplo: bool = False,
    contas: Any | None = None,
    cookie_segura: bool = False,
    cert: str | pathlib.Path | None = None,
    chave: str | pathlib.Path | None = None,
    autenticar: Any | None = None,
    pasta_casas: str | pathlib.Path = "casas",
) -> ComerBemServer:
    """Create a configured ComerBemServer.

    Single-user (default): backed by the SQLiteStore at ``db_path``; ``exemplo=True`` pre-loads
    the example household on a fresh database (once; see comerbem.exemplo).
    Multi-user: pass ``contas`` (a comerbem.contas.AccountStore).
    HTTPS: ``cert`` + ``chave`` (PEM files) — phones only install the app / work offline over HTTPS.
    """
    if autenticar is not None:  # identity delegated to a host program / reverse proxy (comerbem.integracao)
        pasta = pathlib.Path(pasta_casas)
        app = ComerBemApp(store=None, web_dir=web_dir, framework=framework, autenticar=autenticar, cookie_segura=cookie_segura,
                          abrir_casa=lambda casa: SQLiteStore(pasta / f"{casa['id']}.db"))
    elif contas is not None:
        app = ComerBemApp(store=None, web_dir=web_dir, framework=framework, contas=contas, cookie_segura=cookie_segura)
    else:
        store = SQLiteStore(db_path)
        if exemplo:
            from comerbem.exemplo import ensure_example

            ensure_example(store)
        app = ComerBemApp(store=store, web_dir=web_dir, framework=framework, cookie_segura=cookie_segura)
    context = None
    if cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cert), str(chave) if chave else None)
    return ComerBemServer((host, port), app, context)
