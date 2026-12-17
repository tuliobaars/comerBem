"""comerBem web application core: one framework-agnostic request handler for the JSON API + web UI.

``ComerBemApp.handle(Request) -> Response`` is used by

* the stdlib server (``comerbem.server`` / ``python3 -m comerbem serve``), and
* ``ComerBemApp.wsgi`` — a standard WSGI callable, so a host program (e.g. the main "Zeal"
  application) can mount comerBem under a prefix (``/comerbem/``) with any WSGI server or
  framework, without running a second HTTP server. See ``comerbem.integracao``.

Modes:

* single user (default): one household store, no login;
* multi-user (``contas=AccountStore``): cookie sessions, every ``/api/*`` call is routed to the
  household of the session; operations record who applied them;
* delegated identity (``autenticar=callable(request) -> Identity | None``): the host program
  authenticates; comerBem trusts the identity it returns (no comerBem login screen).

Performance for phones: responses are gzip-compressed when the client accepts it, the catalog and
the store offers are served once as a compact, immutable, ETag-versioned payload
(``/api/catalogo?v=...``) that the service worker keeps offline, and ``/api/bootstrap?compacto=1``
carries only the household state.
"""

from __future__ import annotations

import gzip
import hashlib
import http.cookies
import json
import mimetypes
import pathlib
import threading
import urllib.parse
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, Callable

from comerbem.exporter import DEFAULT_WEB_DIR, client_catalog, client_offers, compact_payload
from comerbem.fixtures import synthetic_default_basket, synthetic_household_operations
from comerbem.meals import cost_recipe, load_catalog, plan_request, rank_recipes_by_stock_and_cost
from comerbem.models import BasketItem
from comerbem.normalize import today_br
from comerbem.receipts import import_receipt_text, preview_receipt, receipt_request_kwargs
from comerbem.storage import SQLiteStore, apply_op_once, apply_ops_once, dispatch_message, state_for_client
from comerbem.stores import compare_basket, compare_ingredient_prices, split_request

mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/manifest+json", ".webmanifest")

API_VERSION = "0.6"
COOKIE = "comerbem_sessao"
MAX_BODY = 6 * 1024 * 1024
GZIP_MIN = 1024
# No inline scripts and no third-party origins anywhere in web/ (checked by the test-suite).
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "font-src 'self' data:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
)
CAPABILITIES = {
    "servidor": True,
    "offline": True,
    "nfce": True,
    "visao": False,
    "visao_classica": True,
    "atlas": True,
    "milp": False,
    "sync": "local",
    "recibos": True,
    "otimizador": True,
    "divisao_lojas": True,
}


# ---------------------------------------------------------------------------
# request / response
# ---------------------------------------------------------------------------


class Headers(dict):
    """Case-insensitive header mapping."""

    def __init__(self, items: Any = ()) -> None:
        super().__init__()
        for k, v in (items.items() if hasattr(items, "items") else items):
            self[k] = v

    def __setitem__(self, key: str, value: str) -> None:
        super().__setitem__(key.lower(), value)

    def __getitem__(self, key: str) -> str:
        return super().__getitem__(key.lower())

    def get(self, key: str, default: Any = None) -> Any:  # type: ignore[override]
        return super().get(key.lower(), default)


@dataclass
class Request:
    method: str
    path: str  # relative to the mount point, always starting with "/"
    query: dict[str, list[str]] = field(default_factory=dict)
    headers: Headers = field(default_factory=Headers)
    body: bytes = b""
    secure: bool = False  # HTTPS (for cookie flags)

    def arg(self, name: str, default: Any = None) -> Any:
        return self.query.get(name, [default])[0]

    def json(self) -> dict[str, Any]:
        if not self.body:
            return {}
        data = json.loads(self.body.decode("utf-8"))
        return data if isinstance(data, dict) else {}


@dataclass
class Response:
    status: int = 200
    headers: list[tuple[str, str]] = field(default_factory=list)
    body: bytes = b""


@dataclass(frozen=True)
class Identity:
    """Who is calling. For delegated identity (host program), ``usuario``/``casa`` need ``id`` and ``nome``."""

    usuario: dict[str, Any]
    casa: dict[str, Any]
    papel: str = "membro"
    membros: tuple[dict[str, Any], ...] = ()


class _Unauthorized(Exception):
    pass


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


# ---------------------------------------------------------------------------
# the application
# ---------------------------------------------------------------------------


class ComerBemApp:
    def __init__(
        self,
        store: Any | None = None,
        contas: Any | None = None,
        web_dir: pathlib.Path | None = None,
        framework: str = "lumen",
        cookie_segura: bool = False,
        autenticar: Callable[[Request], Identity | None] | None = None,
        abrir_casa: Callable[[dict[str, Any]], Any] | None = None,
        ao_aplicar: Callable[[dict[str, Any], Identity | None], None] | None = None,
    ) -> None:
        """``store``: single-user household store. ``contas``: comerbem.contas.AccountStore (multi-user).
        ``autenticar``: delegated identity from a host program (takes precedence over ``contas``).
        ``abrir_casa``: how to open a household store for delegated identities (default: SQLite file
        ``casas/<casa id>.db`` next to the current directory). ``ao_aplicar``: called after each new
        operation (e.g. to forward XP events to the host program)."""
        self.store = store
        self.contas = contas
        self.autenticar = autenticar
        self.ao_aplicar = ao_aplicar
        self.cookie_segura = cookie_segura
        self.catalog = load_catalog()
        self.client_catalog = client_catalog(self.catalog)
        self.web_dir = (web_dir or DEFAULT_WEB_DIR).resolve()
        self.framework = framework
        self.lock = threading.RLock()
        self._abrir_casa = abrir_casa or (lambda casa: SQLiteStore(pathlib.Path("casas") / f"{casa['id']}.db"))
        self._casas: dict[str, tuple[Any, threading.RLock]] = {}
        self._casas_lock = threading.Lock()
        self._static_cache: dict[str, tuple[float, bytes, bytes, str]] = {}
        self._catalog_cache: dict[str, tuple[bytes, bytes]] = {}  # version -> (json, gzip)
        self._catalog_digest: str | None = None
        self._version_cache: tuple[Any, str] | None = None

    # ------------------------------------------------------------------ households

    @property
    def multiusuario(self) -> bool:
        return self.contas is not None or self.autenticar is not None

    def household(self, casa: dict[str, Any]) -> tuple[Any, threading.RLock]:
        """Open (once) the store of a household."""
        with self._casas_lock:
            hit = self._casas.get(casa["id"])
            if hit is None:
                store = SQLiteStore(casa["arquivo"]) if casa.get("arquivo") else self._abrir_casa(casa)
                hit = (store, threading.RLock())
                self._casas[casa["id"]] = hit
            return hit

    def close(self) -> None:
        """Close every store, waiting for requests that are still using them (they hold the locks)."""
        if self.store is not None:
            with self.lock:
                self.store.close()
        with self._casas_lock:
            for store, lock in self._casas.values():
                with lock:
                    store.close()
            self._casas.clear()
        if self.contas is not None:
            self.contas.close()

    # ------------------------------------------------------------------ catalog payload (cacheable)

    def catalog_version(self, store: Any) -> str:
        """Content hash of catalog + offers (changes whenever either changes -> clients re-download)."""
        offers = store.store_offers()
        hit = self._version_cache
        if hit is not None and hit[0] is offers:
            return hit[1]
        if self._catalog_digest is None:
            self._catalog_digest = hashlib.sha1(_json_bytes(self.client_catalog)).hexdigest()
        h = hashlib.sha1(f"{API_VERSION}:{self._catalog_digest}".encode())
        for o in offers:
            h.update(f"{o.id}|{o.loja}|{o.ingrediente_id}|{o.embalagem}|{o.quantidade}|{o.unidade}|{o.preco}\n".encode())
        version = h.hexdigest()[:16]
        self._version_cache = (offers, version)  # keeps the list alive, so `is` is a safe identity check
        return version

    def _catalog_bytes(self, store: Any) -> tuple[str, bytes, bytes]:
        version = self.catalog_version(store)
        hit = self._catalog_cache.get(version)
        if hit is None:
            raw = _json_bytes({"ok": True, "versao": version, **compact_payload(self.client_catalog, store.store_offers())})
            hit = (raw, gzip.compress(raw, 6))
            self._catalog_cache = {version: hit}  # keep only the current version
        return version, hit[0], hit[1]

    # ------------------------------------------------------------------ responses

    def _respond(self, req: Request, status: int, body: bytes, ctype: str, headers: list[tuple[str, str]] | None = None,
                 gz: bytes | None = None, cache: str = "no-store") -> Response:
        hdrs = [("Content-Type", ctype), ("Cache-Control", cache), ("X-Content-Type-Options", "nosniff"),
                ("Referrer-Policy", "no-referrer"), ("Vary", "Accept-Encoding")]
        if ctype.startswith("text/html"):
            hdrs += [("Content-Security-Policy", CSP), ("X-Frame-Options", "SAMEORIGIN")]
        hdrs += headers or []
        accepts_gzip = "gzip" in (req.headers.get("Accept-Encoding") or "")
        if accepts_gzip and (gz is not None or len(body) >= GZIP_MIN):
            body = gz if gz is not None else gzip.compress(body, 6)
            hdrs.append(("Content-Encoding", "gzip"))
        hdrs.append(("Content-Length", str(len(body))))
        return Response(status, hdrs, b"" if req.method == "HEAD" else body)

    def json(self, req: Request, payload: Any, status: int = 200, cookies: list[str] | None = None) -> Response:
        return self._respond(req, int(status), _json_bytes(payload), "application/json; charset=utf-8",
                             [("Set-Cookie", c) for c in cookies or []])

    def _static(self, req: Request, rel: str) -> Response:
        clean = urllib.parse.unquote(rel).lstrip("/") or "index.html"
        target = (self.web_dir / clean).resolve()
        if not target.is_relative_to(self.web_dir) or not target.is_file():
            return self.json(req, {"ok": False, "erro": "arquivo não encontrado"}, HTTPStatus.NOT_FOUND)
        mtime = target.stat().st_mtime
        hit = self._static_cache.get(clean)
        if hit is None or hit[0] != mtime:
            content = target.read_bytes()
            if clean == "sw.js":  # the worker changes whenever a shell file changes -> phones update
                content = (content.replace(b"__VERSAO__", self.shell_version().encode())
                           .replace(b"/*__ARQUIVOS__*/ []", json.dumps(self.shell_files()).encode()))
            hit = (mtime, content, gzip.compress(content, 6), hashlib.sha1(content).hexdigest()[:16])
            self._static_cache[clean] = hit
        _, content, gz, etag = hit
        if req.headers.get("If-None-Match") == f'"{etag}"':
            return Response(304, [("ETag", f'"{etag}"'), ("Cache-Control", "no-cache")])
        mime, _ = mimetypes.guess_type(str(target))
        ctype = mime or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/manifest+json"):
            ctype += "; charset=utf-8"
        compressible = not ctype.startswith(("font/", "image/png"))
        extra = [("ETag", f'"{etag}"')]
        if clean == "sw.js":
            extra.append(("Service-Worker-Allowed", "./"))
        return self._respond(req, 200, content, ctype, extra, gz=gz if compressible else None,
                             cache="no-cache" if compressible or clean.endswith(".html") else "public, max-age=86400")

    def shell_files(self) -> list[str]:
        """Files the service worker pre-caches (relative to the app's base URL)."""
        out = ["index.html"]
        for path in sorted(self.web_dir.rglob("*")):
            rel = path.relative_to(self.web_dir).as_posix()
            if path.is_file() and rel not in ("index.html", "sw.js") and path.suffix in (".js", ".css", ".woff2", ".png", ".webmanifest"):
                out.append(rel)
        return out

    def shell_version(self) -> str:
        """Hash of the app shell (index, js, css, fonts, icons) — the service-worker cache name."""
        h = hashlib.sha1(API_VERSION.encode())
        for path in sorted(self.web_dir.rglob("*")):
            if path.is_file() and path.name != "sw.js":
                st = path.stat()
                h.update(f"{path.relative_to(self.web_dir)}:{st.st_size}:{int(st.st_mtime)}".encode())
        return h.hexdigest()[:12]

    # ------------------------------------------------------------------ sessions

    def _token(self, req: Request) -> str | None:
        raw = req.headers.get("Cookie")
        if not raw:
            return None
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(raw)
        except http.cookies.CookieError:
            return None
        morsel = jar.get(COOKIE)
        return morsel.value if morsel else None

    def _cookie(self, req: Request, token: str, max_age: int = 30 * 86400) -> str:
        parts = [f"{COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={max_age}"]
        if self.cookie_segura or req.secure:
            parts.append("Secure")
        return "; ".join(parts)

    def _login_info(self) -> dict[str, Any]:
        return {"ok": False, "login": True, "erro": "faça login", "registro": self.contas.registro,
                "primeiro_usuario": self.contas.user_count() == 0}

    def _identity(self, req: Request) -> Identity | None:
        if self.autenticar is not None:
            return self.autenticar(req)
        if self.contas is not None:
            sess = self.contas.session(self._token(req))
            if sess is None:
                return None
            return Identity(usuario=sess.usuario, casa=sess.casa, papel=sess.papel)
        return None

    def _context(self, req: Request) -> tuple[Any, Any, Identity | None]:
        if not self.multiusuario:
            return self.store, self.lock, None
        ident = self._identity(req)
        if ident is None:
            raise _Unauthorized
        store, lock = self.household(ident.casa)
        return store, lock, ident

    def _members(self, ident: Identity) -> list[dict[str, Any]]:
        if self.contas is not None and self.autenticar is None:
            return self.contas.members(ident.casa["id"])
        return [dict(m) for m in ident.membros] or [dict(ident.usuario, papel=ident.papel)]

    def _me(self, ident: Identity) -> dict[str, Any]:
        delegated = self.autenticar is not None
        casas = (self.contas.households_of(ident.usuario["id"]) if self.contas is not None and not delegated
                 else [{"id": ident.casa["id"], "nome": ident.casa.get("nome", ""), "papel": ident.papel}])
        return {
            "ok": True,
            "multiusuario": True,
            "delegado": delegated,
            "usuario": {k: ident.usuario.get(k) for k in ("id", "nome", "email", "cor", "criado_em") if k in ident.usuario},
            "casa": {"id": ident.casa["id"], "nome": ident.casa.get("nome", "")},
            "papel": ident.papel,
            "casas": casas,
            "membros": [{k: m.get(k) for k in ("id", "nome", "cor", "papel")} for m in self._members(ident)],
        }

    def _check_post(self, req: Request) -> Response | None:
        """Multi-user CSRF guard: JSON body only, and a same-origin Origin when the browser sends one."""
        if not self.multiusuario:
            return None
        ctype = (req.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return self.json(req, {"ok": False, "erro": "use Content-Type: application/json"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
        origin = req.headers.get("Origin")
        if origin and origin != "null" and urllib.parse.urlsplit(origin).netloc != (req.headers.get("Host") or ""):
            return self.json(req, {"ok": False, "erro": "origem não permitida"}, HTTPStatus.FORBIDDEN)
        return None

    # ------------------------------------------------------------------ entry points

    def handle(self, req: Request) -> Response:
        try:
            if req.method in ("GET", "HEAD"):
                return self._get(req)
            if req.method == "POST":
                return self._post(req)
            return self.json(req, {"ok": False, "erro": "método não permitido"}, HTTPStatus.METHOD_NOT_ALLOWED)
        except (KeyError, ValueError) as exc:
            status = HTTPStatus.FORBIDDEN if type(exc).__name__ == "AuthError" else HTTPStatus.BAD_REQUEST
            return self.json(req, {"ok": False, "erro": str(exc.args[0]) if exc.args else str(exc)}, status)

    def __call__(self, environ: dict[str, Any], start_response: Callable[..., Any]) -> list[bytes]:
        return self.wsgi(environ, start_response)

    def wsgi(self, environ: dict[str, Any], start_response: Callable[..., Any]) -> list[bytes]:
        """WSGI entry point (PEP 3333). Mount it under any prefix: PATH_INFO is relative to SCRIPT_NAME."""
        if not environ.get("PATH_INFO") and environ.get("SCRIPT_NAME"):  # "/comerbem" -> "/comerbem/" (relative URLs)
            start_response("308 Permanent Redirect", [("Location", environ["SCRIPT_NAME"] + "/"), ("Content-Length", "0")])
            return [b""]
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        headers = Headers({k[5:].replace("_", "-"): v for k, v in environ.items() if k.startswith("HTTP_")})
        if environ.get("CONTENT_TYPE"):
            headers["Content-Type"] = environ["CONTENT_TYPE"]
        req = Request(environ.get("REQUEST_METHOD", "GET").upper(), environ.get("PATH_INFO") or "/",
                      urllib.parse.parse_qs(environ.get("QUERY_STRING", "")), headers, b"",
                      environ.get("wsgi.url_scheme") == "https")
        if length > MAX_BODY:
            resp = self.json(req, {"ok": False, "erro": "corpo grande demais"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        else:
            req.body = environ["wsgi.input"].read(length) if length > 0 else b""
            resp = self.handle(req)
        phrase = HTTPStatus(resp.status).phrase
        start_response(f"{resp.status} {phrase}", resp.headers)
        return [resp.body]

    # ------------------------------------------------------------------ GET

    def _get(self, req: Request) -> Response:
        path = req.path
        if path == "/api/health":
            return self.json(req, {"ok": True, "offline": True, "framework": self.framework,
                                   "multiusuario": self.multiusuario, "versao_api": API_VERSION})
        if path == "/api/manifest":
            return self.json(req, manifest(self))
        if not path.startswith("/api/"):
            return self._static(req, path)
        if path == "/api/auth/eu" and self.multiusuario:
            ident = self._identity(req)
            if ident is None:  # 200, not 401: the web app asks this first to choose between login and app
                info = self._login_info() if self.contas is not None else {"login": False, "erro": "identidade ausente"}
                return self.json(req, {**info, "ok": True, "multiusuario": True, "autenticado": False})
            return self.json(req, {**self._me(ident), "autenticado": True})
        try:
            store, lock, ident = self._context(req)
        except _Unauthorized:
            info = self._login_info() if self.contas is not None else {"ok": False, "erro": "identidade ausente"}
            return self.json(req, info, HTTPStatus.UNAUTHORIZED)

        if path == "/api/auth/eu":
            return self.json(req, {"ok": True, "multiusuario": False})

        if path == "/api/catalogo":
            with lock:
                version, raw, gz = self._catalog_bytes(store)
            etag = f'"{version}"'
            if req.headers.get("If-None-Match") == etag:
                return Response(304, [("ETag", etag), ("Cache-Control", "public, max-age=31536000, immutable")])
            cache = "public, max-age=31536000, immutable" if req.arg("v") == version else "no-cache"
            return self._respond(req, 200, raw, "application/json; charset=utf-8", [("ETag", etag)], gz=gz, cache=cache)

        if path == "/api/bootstrap":
            with lock:
                state = state_for_client(store)
                version = self.catalog_version(store)
            payload: dict[str, Any] = {
                "ok": True,
                "estado": state,
                "cesta_padrao": [b.to_dict() for b in synthetic_default_basket()],
                "aparencia": {"framework": self.framework},
                "capacidades": {**CAPABILITIES, "contas": self.multiusuario},
                "catalogo_versao": version,
            }
            if req.arg("compacto") != "1":  # v1 format: catalog and offers inline
                payload["catalogo"] = self.client_catalog
                with lock:
                    payload["ofertas"] = client_offers(store.store_offers())
            if ident is not None:
                payload["sessao"] = self._me(ident)
            return self.json(req, payload)

        if path == "/api/state":
            with lock:
                return self.json(req, {"ok": True, "estado": state_for_client(store)})

        if path == "/api/progresso":
            from comerbem.conquistas import household_progress

            hoje = req.arg("hoje") or today_br().isoformat()
            membros = self._members(ident) if ident else None
            with lock:
                result = household_progress(store, hoje, membros=membros, usuario=ident.usuario["id"] if ident else None)
            return self.json(req, {"ok": True, **result})

        if path == "/api/stores/offers":
            ing_filter = req.arg("ingrediente_id")
            with lock:
                offers = store.store_offers()
            if ing_filter:
                ranked = compare_ingredient_prices(ing_filter, offers, catalog=self.catalog)
                return self.json(req, {"ok": True, "ranking": [r.to_dict() for r in ranked]})
            return self.json(req, {"ok": True, "ofertas": [o.to_dict() for o in offers]})

        if path == "/api/meals/rank":
            servings = int(req.arg("porcoes", "2"))
            with lock:
                ranked = rank_recipes_by_stock_and_cost(store=store, offers=store.store_offers(), servings=servings,
                                                        catalog=self.catalog)
            return self.json(req, {"ok": True, "receitas": ranked})

        if path == "/api/meals/cost":
            recipe_id = req.arg("receita_id")
            if not recipe_id:
                return self.json(req, {"ok": False, "erro": "informe receita_id"}, HTTPStatus.BAD_REQUEST)
            servings = int(req.arg("porcoes")) if req.arg("porcoes") else None
            with lock:
                breakdown = cost_recipe(recipe_id, servings=servings, offers=store.store_offers(), store=store,
                                        catalog=self.catalog)
            return self.json(req, {"ok": True, "custo": breakdown.to_dict()})

        if path == "/api/vision/samples":
            from comerbem.vision_fixtures import get_synthetic_sample, list_synthetic_samples

            sample_id = req.arg("id")
            if sample_id:
                try:
                    sample = get_synthetic_sample(sample_id)
                except KeyError as exc:
                    return self.json(req, {"ok": False, "erro": str(exc.args[0])}, HTTPStatus.NOT_FOUND)
                clean = {k: v for k, v in sample.items() if k != "bytes"}
                return self.json(req, {"ok": True, "sample": clean})
            return self.json(req, {"ok": True, "samples": list_synthetic_samples()})

        if path == "/api/atlas/bootstrap":
            from comerbem.atlas import client_atlas_payload

            return self.json(req, {"ok": True, "atlas": client_atlas_payload()})

        if path == "/api/atlas/tune":
            from comerbem.atlas import nearest_pins

            lat = float(req.arg("lat", "-15.5"))
            lon = float(req.arg("lon", "-48.0"))
            epoch_id = req.arg("epoch_id") or None
            region_group = req.arg("region_group") or None
            focus_latam = req.arg("focus_latam") in ("1", "true", "sim")
            limit = int(req.arg("limit", "5"))
            pins = nearest_pins(lat, lon, epoch_id=epoch_id, region_group=region_group,
                                focus_latam=focus_latam, limit=limit)
            return self.json(req, {"ok": True, "pins": pins})

        if path == "/api/atlas/rescue":
            from comerbem.atlas import match_pantry_to_atlas

            hoje = req.arg("hoje") or req.arg("today") or today_br().isoformat()
            epoch_id = req.arg("epoch_id") or None
            region_group = req.arg("region_group") or None
            lineage = req.arg("lineage") or None
            focus_latam = req.arg("focus_latam") in ("1", "true", "sim")
            limit = int(req.arg("limit", "12"))
            with lock:
                lots = store.state()["lotes"]
            matches = match_pantry_to_atlas(
                lots, catalog=self.catalog, today=hoje, epoch_id=epoch_id,
                region_group=region_group, lineage=lineage, focus_latam=focus_latam, limit=limit,
            )
            return self.json(req, {"ok": True, "matches": matches})

        if path == "/api/atlas/compare":
            from comerbem.atlas import compare_pins

            pin_a = req.arg("pin_a")
            pin_b = req.arg("pin_b")
            if not pin_a or not pin_b:
                return self.json(req, {"ok": False, "erro": "informe pin_a e pin_b"}, HTTPStatus.BAD_REQUEST)
            return self.json(req, {"ok": True, "comparacao": compare_pins(pin_a, pin_b)})

        return self.json(req, {"ok": False, "erro": f"endpoint desconhecido: {path}"}, HTTPStatus.NOT_FOUND)

    # ------------------------------------------------------------------ POST

    def _post(self, req: Request) -> Response:
        blocked = self._check_post(req)
        if blocked is not None:
            return blocked
        try:
            body = req.json()
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            return self.json(req, {"ok": False, "erro": f"JSON inválido: {exc}"}, HTTPStatus.BAD_REQUEST)
        path = req.path
        if path.startswith("/api/auth/") and path != "/api/auth/senha":
            return self._auth(req, path, body)
        try:
            store, lock, ident = self._context(req)
        except _Unauthorized:
            info = self._login_info() if self.contas is not None else {"ok": False, "erro": "identidade ausente"}
            return self.json(req, info, HTTPStatus.UNAUTHORIZED)
        return self._post_api(req, path, body, store, lock, ident)

    def _auth(self, req: Request, path: str, body: dict[str, Any]) -> Response:
        from comerbem.contas import AuthError, TooManyAttempts

        contas = self.contas
        if contas is None or self.autenticar is not None:
            return self.json(req, {"ok": False, "erro": "login próprio desativado neste servidor"}, HTTPStatus.NOT_FOUND)
        try:
            if path == "/api/auth/registrar":
                user, casa, _ = contas.register(body.get("nome", ""), body.get("email", ""), body.get("senha", ""),
                                                convite=(body.get("convite") or None), casa_nome=body.get("casa") or None)
                token = contas.create_session(user["id"], casa["id"])
                return self.json(req, self._me(self._identity_from_token(token)), cookies=[self._cookie(req, token)])
            if path == "/api/auth/entrar":
                user = contas.authenticate(body.get("email", ""), body.get("senha", ""))
                token = contas.create_session(user["id"])
                return self.json(req, self._me(self._identity_from_token(token)), cookies=[self._cookie(req, token)])
            if path == "/api/auth/sair":
                contas.end_session(self._token(req))
                return self.json(req, {"ok": True}, cookies=[self._cookie(req, "", max_age=0)])
        except TooManyAttempts as exc:
            return self.json(req, {"ok": False, "erro": str(exc)}, HTTPStatus.TOO_MANY_REQUESTS)
        except AuthError as exc:
            status = HTTPStatus.UNAUTHORIZED if path == "/api/auth/entrar" else HTTPStatus.BAD_REQUEST
            return self.json(req, {"ok": False, "erro": str(exc)}, status)
        return self.json(req, {"ok": False, "erro": f"endpoint desconhecido: {path}"}, HTTPStatus.NOT_FOUND)

    def _identity_from_token(self, token: str) -> Identity:
        sess = self.contas.session(token)
        return Identity(usuario=sess.usuario, casa=sess.casa, papel=sess.papel)

    def _applied(self, op: dict[str, Any], ident: Identity | None) -> None:
        if self.ao_aplicar is not None:
            try:
                self.ao_aplicar(op, ident)
            except Exception:  # noqa: BLE001 - a host hook must never break the household write
                pass

    def _post_api(self, req: Request, path: str, body: dict[str, Any], store: Any, lock: Any,
                  ident: Identity | None) -> Response:
        user_id = ident.usuario["id"] if ident else None
        contas = self.contas if self.autenticar is None else None

        if path.startswith("/api/casa/") or path == "/api/auth/senha":
            if ident is None or contas is None:
                return self.json(req, {"ok": False, "erro": "contas próprias desativadas neste servidor"}, HTTPStatus.NOT_FOUND)
            token = self._token(req)
            if path == "/api/auth/senha":
                contas.change_password(user_id, body.get("atual", ""), body.get("nova", ""))
                new_token = contas.create_session(user_id, ident.casa["id"])  # old sessions were ended
                return self.json(req, {"ok": True}, cookies=[self._cookie(req, new_token)])
            if path == "/api/casa/convite":
                invite = contas.create_invite(ident.casa["id"], user_id, days=int(body.get("dias") or 7),
                                              usos=int(body.get("usos") or 1))
                return self.json(req, {"ok": True, **invite})
            if path == "/api/casa/entrar":
                casa = contas.join_with_invite(user_id, body.get("convite", ""))
                contas.switch_household(token, casa["id"])
                return self.json(req, self._me(self._identity_from_token(token)))
            if path == "/api/casa/trocar":
                contas.switch_household(token, str(body.get("casa_id") or ""))
                return self.json(req, self._me(self._identity_from_token(token)))
            if path == "/api/casa/remover":
                contas.remove_member(ident.casa["id"], str(body.get("usuario_id") or ""), user_id)
                return self.json(req, {"ok": True, "membros": contas.members(ident.casa["id"])})
            return self.json(req, {"ok": False, "erro": f"endpoint desconhecido: {path}"}, HTTPStatus.NOT_FOUND)

        if path == "/api/op":
            with lock:
                applied = apply_op_once(store, body, usuario_id=user_id)
                state = state_for_client(store)
            if applied:
                self._applied(body, ident)
            return self.json(req, {"ok": True, "aplicada": applied, "estado": state})

        if path == "/api/dispatch":
            with lock:
                resp = dispatch_message(store, body, catalog=self.catalog, usuario_id=user_id)
            if body.get("tipo") == "op" and (resp.get("resultado") or {}).get("aplicada"):
                self._applied(body, ident)
            return self.json(req, {"id": body.get("id"), **resp})

        if path == "/api/stores/compare":
            raw_items = body.get("itens")
            basket = ([BasketItem(ingrediente_id=it["ingrediente_id"], quantidade=float(it["quantidade"]), unidade=it["unidade"])
                       for it in raw_items] if raw_items else synthetic_default_basket())
            with lock:
                offers = store.store_offers()
            return self.json(req, {"ok": True, "comparacao": compare_basket(basket, offers, self.catalog).to_dict()})

        if path == "/api/stores/split":
            # {"itens": [...]} or the saved shopping list; "max_stores"/"max_lojas", "trip_cost_brl"/"custo_viagem"
            with lock:
                result = split_request(store, body, catalog=self.catalog)
            return self.json(req, {"ok": True, "divisao": result})

        if path == "/api/meals/cost":
            recipe_id = body.get("receita_id")
            if not recipe_id:
                raise ValueError("informe receita_id")
            servings = int(body["porcoes"]) if body.get("porcoes") else None
            with lock:
                breakdown = cost_recipe(recipe_id, servings=servings, offers=store.store_offers(), store=store,
                                        catalog=self.catalog)
            return self.json(req, {"ok": True, "custo": breakdown.to_dict()})

        if path == "/api/plan/weekly":
            # {"pessoas", "slots"} -> greedy v1; + {"restricoes": {...}} or "metodo": "otimizado"
            # -> constrained optimizer (an infeasible answer is still 200 with status "inviavel").
            with lock:
                plan = plan_request(store, body, catalog=self.catalog)
            return self.json(req, {"ok": True, "plano": plan})

        if path == "/api/receipts/parse":
            kwargs = receipt_request_kwargs(body)
            with lock:
                preview = preview_receipt(store, catalog=self.catalog, **kwargs)
            return self.json(req, {"ok": True, **preview})

        if path == "/api/receipts/import":
            kwargs = receipt_request_kwargs(body, importing=True)
            with lock:
                result = import_receipt_text(store, catalog=self.catalog, usuario_id=user_id, **kwargs)
                state = state_for_client(store)
            return self.json(req, {"ok": True, **result, "estado": state})

        if path == "/api/fixtures/load":
            from comerbem.exemplo import META_KEY, showcase_operations

            hoje = body.get("hoje") or today_br().isoformat()
            # {"basico": true}: only the demo household's stock (no goals, plan or shopping list)
            ops = synthetic_household_operations(today_iso=hoje) if body.get("basico") else showcase_operations(hoje)
            with lock:
                store.set_meta(META_KEY, "carregado manualmente")
                applied_count = apply_ops_once(store, ops)
                state = state_for_client(store)
            return self.json(req, {"ok": True, "aplicadas": applied_count, "estado": state})

        if path == "/api/vision/scan":
            import base64
            import binascii

            from comerbem.vision import read_label_image

            raw_b64 = body.get("imagem_base64") or body.get("imagem") or ""
            if not isinstance(raw_b64, str) or not raw_b64.strip():
                raise ValueError("informe imagem_base64")
            if "," in raw_b64 and raw_b64.lstrip().startswith("data:"):
                raw_b64 = raw_b64.split(",", 1)[1]
            try:
                image_bytes = base64.b64decode(raw_b64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError(f"imagem_base64 inválida: {exc}") from exc
            roi_raw = body.get("roi")
            roi = None
            if roi_raw is not None:
                if not isinstance(roi_raw, (list, tuple)) or len(roi_raw) != 4:
                    raise ValueError("roi deve ter 4 números [x, y, w, h]")
                roi = (float(roi_raw[0]), float(roi_raw[1]), float(roi_raw[2]), float(roi_raw[3]))
            today = body.get("today") or body.get("hoje")
            with lock:
                res = read_label_image(image_bytes, today=today, roi=roi, store=store, catalog=self.catalog)
            return self.json(req, {"ok": True, "resultado": res, **res})

        if path == "/api/atlas/substitute":
            from comerbem.atlas import find_substitutions, generate_recipe_plan

            req_diet = tuple(body.get("required_dietary") or ())
            excl_allg = tuple(body.get("exclude_allergens") or ())
            if body.get("dish_id"):
                plan = generate_recipe_plan(
                    str(body["dish_id"]),
                    required_dietary=req_diet,
                    exclude_allergens=excl_allg,
                    prefer_modern=bool(body.get("prefer_modern", True)),
                    max_hops=int(body.get("max_hops") or 4),
                )
                return self.json(req, {"ok": True, "plano": plan})
            source_key = body.get("source_key") or body.get("ingredient_id")
            if not source_key:
                raise ValueError("informe source_key ou dish_id")
            paths = find_substitutions(
                str(source_key),
                target_key=body.get("target_key") or None,
                required_dietary=req_diet,
                exclude_allergens=excl_allg,
                modern_only=bool(body.get("modern_only", False)),
                max_hops=int(body.get("max_hops") or 4),
                limit=int(body.get("limit") or 10),
                mode=str(body.get("mode") or "dijkstra"),
            )
            return self.json(req, {"ok": True, "paths": paths})

        if path == "/api/atlas/scale":
            from comerbem.atlas import scale_dish

            dish_id = body.get("dish_id")
            if not dish_id:
                raise ValueError("informe dish_id")
            target_servings = float(body["target_servings"]) if body.get("target_servings") is not None else None
            multiplier = float(body["multiplier"]) if body.get("multiplier") is not None else None
            scaled = scale_dish(str(dish_id), target_servings=target_servings, multiplier=multiplier)
            return self.json(req, {"ok": True, "scaled": scaled})

        return self.json(req, {"ok": False, "erro": f"endpoint desconhecido: {path}"}, HTTPStatus.NOT_FOUND)


def manifest(app: ComerBemApp) -> dict[str, Any]:
    """Machine-readable description of this instance, for host programs (integration)."""
    return {
        "ok": True,
        "nome": "comerBem",
        "versao_api": API_VERSION,
        "multiusuario": app.multiusuario,
        "identidade": "delegada" if app.autenticar else "contas" if app.contas else "nenhuma",
        "ui": {"entrada": "./", "pwa": "manifest.webmanifest", "service_worker": "sw.js"},
        "endpoints": {
            "GET": ["/api/health", "/api/manifest", "/api/bootstrap", "/api/catalogo", "/api/state", "/api/progresso",
                    "/api/stores/offers", "/api/meals/rank", "/api/meals/cost", "/api/auth/eu",
                    "/api/vision/samples", "/api/atlas/bootstrap", "/api/atlas/tune", "/api/atlas/rescue",
                    "/api/atlas/compare"],
            "POST": ["/api/op", "/api/dispatch", "/api/receipts/parse", "/api/receipts/import", "/api/plan/weekly",
                     "/api/stores/compare", "/api/stores/split", "/api/meals/cost", "/api/fixtures/load",
                     "/api/vision/scan", "/api/atlas/substitute", "/api/atlas/scale"],
        },
        "operacoes": ["lote.salvar", "lote.baixar", "lote.abrir", "lote.mover", "lote.excluir", "compras.salvar",
                      "compras.marcar", "compras.excluir", "plano.salvar", "refeicao.marcar", "sobra.salvar",
                      "sobra.baixar", "config.salvar", "produto.salvar", "sinonimo.aprender", "tudo.apagar"],
        "consultas": ["recibo.analisar", "recibo.importar", "plano.otimizar", "lojas.dividir", "lojas.comparar",
                      "refeicao.custo", "estado.carregar"],
    }
