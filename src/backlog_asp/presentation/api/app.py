"""Aplicación FastAPI: cabeceras de seguridad, páginas, archivos estáticos, rutas y manejo de errores."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from ... import config
from ...domain.errores import ErrorNegocio
from ...application import calculado
from ...infrastructure import database, esquema
from .routers import abastecimiento, admin, auth, cargas, casos, contactos, correos, gestion, reportes, tiendas

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")


def preparar_base() -> None:
    conn = database.connect()
    try:
        esquema.init_db(conn)
    finally:
        conn.close()


@asynccontextmanager
async def _lifespan(app: FastAPI):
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
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            if request.method not in ("GET", "HEAD", "OPTIONS") and response.status_code < 400 \
                    and request.url.path not in ("/api/login", "/api/logout", "/api/password"):
                calculado.programar()      # un cambio: caso_calculado se actualiza en unos segundos
        return response

    @app.exception_handler(ErrorNegocio)
    async def error_negocio(request: Request, exc: ErrorNegocio):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": getattr(exc, "detail", "No encontrado.")}, status_code=404)
        return RedirectResponse("/")

    def pagina(nombre: str):
        if config.DB_ENGINE != "sqlite":
            return FileResponse(config.STATIC_DIR / nombre)
        # Modo pruebas: aviso fijo en pantalla para no confundirlo con el tablero real (solo CSS, cumple la CSP)
        from fastapi.responses import HTMLResponse
        html = (config.STATIC_DIR / nombre).read_text(encoding="utf-8")
        return HTMLResponse(html.replace("</head>", '  <link rel="stylesheet" href="/static/modo-pruebas.css">\n</head>', 1))

    @app.get("/", include_in_schema=False)
    def index():
        return pagina("index.html")

    @app.get("/login", include_in_schema=False)
    def login_page():
        return pagina("login.html")

    app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
    for r in (auth, casos, gestion, correos, contactos, abastecimiento, tiendas, cargas, reportes, admin):
        app.include_router(r.router)
    return app


app = create_app()
