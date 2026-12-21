"""Aplicación FastAPI: cabeceras de seguridad, páginas, archivos estáticos, rutas y manejo de errores.

Errores inesperados: quedan en data/logs/errores.log con una referencia corta que la pantalla le muestra al usuario, para
que TI encuentre la traza exacta (antes solo salía «Internal Server Error» y la traza se perdía con la ventana).
"""
import logging
import re
import traceback
import uuid
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from ... import config, version
from ...domain.errores import ErrorNegocio
from ...application import calculado, reemplazos
from ...infrastructure import database, esquema
from .routers import abastecimiento, admin, auth, cargas, casos, contactos, correos, gestion, reportes, soldto, tiendas

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")


log = logging.getLogger("backlog_asp.errores")


def configurar_log() -> None:
    """Errores del servidor en data/logs/errores.log (5 archivos de 2 MB). Si la carpeta no se puede crear, solo consola."""
    if log.handlers:
        return
    log.setLevel(logging.INFO)
    try:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(version.ruta_log(), maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    except OSError:
        h = logging.StreamHandler()
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)


def preparar_base() -> None:
    conn = database.connect()
    try:
        esquema.init_db(conn)
        reemplazos.sincronizar_reservas(conn, None)     # los casos que ya estaban en WUR, Upgrade o FG quedan por aprobar
        conn.commit()
    except Exception as exc:               # p. ej. el usuario de SQL Server no tiene permiso para crear tablas o columnas
        log.error("No se pudo preparar la base al arrancar (esquema %s, commit %s):\n%s", config.DB_SCHEMA,
                  version.COMMIT_ARRANQUE, "".join(traceback.format_exception(exc)))
        raise
    finally:
        conn.close()


@asynccontextmanager
async def _lifespan(app: FastAPI):
    configurar_log()
    log.info("Arranque: commit %s, rama %s, motor %s, esquema %s", version.COMMIT_ARRANQUE, version.rama(),
             config.DB_ENGINE, config.DB_SCHEMA)
    preparar_base()
    calculado.programar()                  # deja caso_calculado al día al arrancar
    yield


def create_app(init_db: bool = True) -> FastAPI:
    app = FastAPI(title="Backlog ASP", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=_lifespan if init_db else None)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        if request.url.path.startswith("/static/"):
            # El navegador revisa cada vez si el archivo cambió (responde 304 si no): tras una actualización nadie se
            # queda con un app.js viejo que pide cosas que el servidor ya no tiene, o al revés.
            response.headers["Cache-Control"] = "no-cache"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            if request.method not in ("GET", "HEAD", "OPTIONS") and response.status_code < 400 \
                    and request.url.path not in ("/api/login", "/api/logout", "/api/password"):
                calculado.programar()      # un cambio: caso_calculado se actualiza en unos segundos
        return response

    @app.exception_handler(ErrorNegocio)
    async def error_negocio(request: Request, exc: ErrorNegocio):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.exception_handler(Exception)
    async def error_inesperado(request: Request, exc: Exception):
        configurar_log()
        ref = uuid.uuid4().hex[:8]
        log.error("ref=%s %s %s (commit %s)\n%s", ref, request.method, request.url.path, version.COMMIT_ARRANQUE,
                  "".join(traceback.format_exception(exc)))
        return JSONResponse({"detail": f"Error interno del servidor (referencia {ref}). Quedó registrado en "
                                       "data/logs/errores.log del servidor: envíe la referencia a TI.", "ref": ref},
                            status_code=500)

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": getattr(exc, "detail", "No encontrado.")}, status_code=404)
        return RedirectResponse("/")

    def pagina(nombre: str):
        html = (config.STATIC_DIR / nombre).read_text(encoding="utf-8")
        # ?v=<último cambio del código>: después de una actualización el navegador pide los archivos nuevos
        v = version.estado()["estatico"]
        html = re.sub(r'(/static/[\w.-]+\.(?:js|css))"', rf'\1?v={v}"', html)
        if config.DB_ENGINE == "sqlite":
            # Modo pruebas: aviso fijo en pantalla para no confundirlo con el tablero real (solo CSS, cumple la CSP)
            html = html.replace("</head>", '  <link rel="stylesheet" href="/static/modo-pruebas.css">\n</head>', 1)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/api/version", include_in_schema=False)
    def version_servidor():
        """Sin sesión, para el diagnóstico de TI: con qué código arrancó el servidor y si el código cambió después."""
        return version.estado()

    @app.get("/", include_in_schema=False)
    def index():
        return pagina("index.html")

    @app.get("/login", include_in_schema=False)
    def login_page():
        return pagina("login.html")

    app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
    for r in (auth, casos, gestion, correos, contactos, abastecimiento, tiendas, cargas, reportes, soldto, admin):
        app.include_router(r.router)
    return app


app = create_app()
