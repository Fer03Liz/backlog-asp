"""Contactos de correo de cada tienda.

Cada contacto es un correo con su tienda (ship-to del backlog) y si va en Para o en CC. El correo diario suma estos
contactos a los que ya vienen del archivo de tiendas. Lo crean y editan administración, supervisión y atención al cliente.
"""
import re

from ..domain.errores import ErrorNegocio
from .auditoria import audit, now_iso

TIPOS = ("Para", "CC")
_CORREO = re.compile(r"^[^@\s;,<>]+@[^@\s;,<>]+\.[^@\s;,<>]+$")


def listar(conn) -> dict:
    contactos, tiendas = conn.select_many([
        ("SELECT id, ship_to, nombre, cargo, email, tipo, activo, creado_por, created_at FROM contactos ORDER BY ship_to, tipo, email", ()),
        ("""SELECT ship_to, MAX(list_name) nombre, SUM(CASE WHEN source_status='abierto' THEN 1 ELSE 0 END) abiertos
            FROM cases WHERE ship_to IS NOT NULL GROUP BY ship_to ORDER BY nombre""", ()),
    ])
    return {"contactos": [dict(r) for r in contactos], "tiendas": [dict(r) for r in tiendas], "tipos": list(TIPOS)}


def _limpiar(email, tipo, nombre, cargo) -> tuple:
    email = (email or "").strip().lower()
    if not _CORREO.match(email) or len(email) > 254:
        raise ErrorNegocio("Correo no válido.", 422)
    if tipo not in TIPOS:
        raise ErrorNegocio("Indique si el correo va en Para o en CC.", 422)
    return email, tipo, (nombre or "").strip()[:120] or None, (cargo or "").strip()[:120] or None


def crear(conn, user, ship_to: str, email, tipo, nombre, cargo) -> int:
    email, tipo, nombre, cargo = _limpiar(email, tipo, nombre, cargo)
    ship_to = (ship_to or "").strip()
    existe, repetido = conn.select_many([
        ("SELECT 1 x FROM cases WHERE ship_to=?", (ship_to,)), ("SELECT 1 x FROM contactos WHERE ship_to=? AND email=?", (ship_to, email))])
    if not existe:
        raise ErrorNegocio("Esa tienda no está en el backlog.", 422)
    if repetido:
        raise ErrorNegocio("Esa tienda ya tiene ese correo.", 409)
    ahora = now_iso()
    cur = conn.execute("""INSERT INTO contactos(ship_to, nombre, cargo, email, tipo, activo, creado_por, created_at, updated_at)
                          VALUES(?,?,?,?,?,1,?,?,?)""", (ship_to, nombre, cargo, email, tipo, user["username"], ahora, ahora))
    audit(conn, user, "contacto_crear", ship_to, {"email": email, "tipo": tipo})
    return cur.lastrowid


def actualizar(conn, user, cid: int, body: dict) -> None:
    row = conn.execute("SELECT * FROM contactos WHERE id=?", (cid,)).fetchone()
    if not row:
        raise ErrorNegocio("Contacto no encontrado.", 404)
    email, tipo, nombre, cargo = _limpiar(body.get("email", row["email"]), body.get("tipo", row["tipo"]),
                                          body.get("nombre", row["nombre"]), body.get("cargo", row["cargo"]))
    activo = int(bool(body.get("activo", row["activo"])))
    if email != row["email"] and conn.execute("SELECT 1 x FROM contactos WHERE ship_to=? AND email=?", (row["ship_to"], email)).fetchone():
        raise ErrorNegocio("Esa tienda ya tiene ese correo.", 409)
    conn.defer("UPDATE contactos SET nombre=?, cargo=?, email=?, tipo=?, activo=?, updated_at=? WHERE id=?",
               (nombre, cargo, email, tipo, activo, now_iso(), cid))
    audit(conn, user, "contacto_editar", row["ship_to"], {"id": cid, "email": {"antes": row["email"], "ahora": email},
                                                          "tipo": {"antes": row["tipo"], "ahora": tipo}, "activo": activo})


def eliminar(conn, user, cid: int) -> None:
    row = conn.execute("SELECT * FROM contactos WHERE id=?", (cid,)).fetchone()
    if not row:
        raise ErrorNegocio("Contacto no encontrado.", 404)
    conn.defer("DELETE FROM contactos WHERE id=?", (cid,))
    audit(conn, user, "contacto_eliminar", row["ship_to"], {"email": row["email"], "tipo": row["tipo"]})
