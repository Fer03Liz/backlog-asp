"""Borradores a la ACM ya descargados. Descargar no los borra: quedan guardados (se pueden volver a bajar) hasta que
quien envía el correo pulse «Borrar»."""
import base64
import json

from ..domain.errores import GestionError
from .auditoria import audit, now_iso


def guardar(conn, user, tipo: str, grupo: dict, data: bytes) -> None:
    conn.defer("INSERT INTO correos_guardados(tipo, at, username, para, asunto, cuerpo, casos, archivo) VALUES(?,?,?,?,?,?,?,?)",
               (tipo, now_iso(), user["username"], grupo["para"], grupo["subject"], grupo["body"],
                json.dumps(grupo["casos"]), base64.b64encode(data).decode("ascii")))


def listar(conn) -> list:
    filas = conn.execute("SELECT id, tipo, at, username, para, asunto, cuerpo, casos FROM correos_guardados ORDER BY id DESC")
    return [{**dict(r), "casos": json.loads(r["casos"] or "[]")} for r in filas]


def archivo(conn, cid: int) -> tuple:
    r = conn.execute("SELECT tipo, archivo FROM correos_guardados WHERE id=?", (cid,)).fetchone()
    if not r:
        raise GestionError("Ese correo ya no está guardado.", 404)
    return r["tipo"], base64.b64decode(r["archivo"])


def borrar(conn, user, cid: int) -> None:
    tipo, _ = archivo(conn, cid)
    conn.defer("DELETE FROM correos_guardados WHERE id=?", (cid,))
    audit(conn, user, "correo_borrado", cid, {"tipo": tipo})
