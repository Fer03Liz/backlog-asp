"""Versión del código y si cambió después de arrancar la app.

Sirve para un síntoma concreto: TI baja cambios (git pull) pero la app sigue corriendo con el código anterior. Los archivos
de la pantalla (app.js, styles.css) se leen del disco en cada petición y salen nuevos, pero el servidor de Python sigue
siendo el viejo: la pantalla pide funciones que ese servidor no tiene y fallan (404, campos que faltan, errores en la consola).
"""
from datetime import datetime
from pathlib import Path

from . import config

_EXTENSIONES = (".py", ".js", ".css", ".html")


def huella() -> str:
    """Resumen de los archivos del código (cantidad, último cambio y tamaño total). Cambia con cualquier actualización."""
    n, ultimo, total = 0, 0.0, 0
    for p in config.PACKAGE_DIR.rglob("*"):
        if p.suffix in _EXTENSIONES and "__pycache__" not in p.parts:
            st = p.stat()
            n, ultimo, total = n + 1, max(ultimo, st.st_mtime), total + st.st_size
    return f"{n}-{int(ultimo)}-{total}"


def commit() -> str | None:
    """Commit de Git del código en disco (sin ejecutar git): lee .git/HEAD y la referencia de la rama."""
    git = config.PROJECT_DIR / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head[:7]
        ref = head.split(" ", 1)[1].strip()
        archivo = git / ref
        if archivo.exists():
            return archivo.read_text(encoding="utf-8").strip()[:7]
        for linea in (git / "packed-refs").read_text(encoding="utf-8").splitlines():
            if linea.endswith(" " + ref):
                return linea.split(" ", 1)[0][:7]
    except OSError:
        return None
    return None


def rama() -> str | None:
    try:
        head = (config.PROJECT_DIR / ".git" / "HEAD").read_text(encoding="utf-8").strip()
        return head.rsplit("/", 1)[-1] if head.startswith("ref:") else None
    except OSError:
        return None


ARRANQUE = datetime.now().isoformat(timespec="seconds")
HUELLA_ARRANQUE = huella()
COMMIT_ARRANQUE = commit()


def estado() -> dict:
    """Lo que el servidor sabe de su versión. `reinicio_pendiente`: el código en disco cambió después de arrancar."""
    ahora = huella()
    return {"commit": COMMIT_ARRANQUE, "rama": rama(), "arranque": ARRANQUE, "commit_en_disco": commit(),
            "reinicio_pendiente": ahora != HUELLA_ARRANQUE, "estatico": ahora.rsplit("-", 2)[1]}


def ruta_log() -> Path:
    return config.LOG_DIR / "errores.log"
