"""Bloqueo de casos en uso.

Mientras alguien (quien gestiona casos) tiene un caso abierto en pantalla, los demás lo ven pero no lo cambian.
La pantalla renueva el bloqueo cada ~40 s; si deja de renovarlo (cerró la pestaña, se apagó el equipo) vence solo
a los LOCK_SEGUNDOS. Quien abre un caso queda como su responsable.
"""
from datetime import datetime, timedelta

from ..domain.catalogos import LOCK_SEGUNDOS
from ..domain.errores import GestionError
from .auditoria import audit, now_iso


def nombre_de(user) -> str:
    return ((user.get("full_name") or "").strip() or user["username"])[:80]


def _corte() -> str:
    return (datetime.now() - timedelta(seconds=LOCK_SEGUNDOS)).isoformat(timespec="seconds")


def activo(conn, key: str):
    r = conn.execute("SELECT * FROM case_locks WHERE key_notif=? AND heartbeat>=?", (key, _corte())).fetchone()
    return dict(r) if r else None


def de_otros(conn, user, keys: list) -> dict:
    """{caso: nombre} de los casos de la lista que otra persona tiene abiertos."""
    out, corte = {}, _corte()
    for i in range(0, len(keys), 500):
        parte = keys[i:i + 500]
        sql = f"SELECT key_notif, user_id, nombre FROM case_locks WHERE heartbeat>=? AND key_notif IN ({','.join('?' * len(parte))})"
        for r in conn.execute(sql, [corte, *parte]):
            if r["user_id"] != user["id"]:
                out[r["key_notif"]] = r["nombre"]
    return out


def exigir(conn, user, key: str) -> None:
    """Rechaza el cambio si otra persona tiene el caso abierto."""
    b = activo(conn, key)
    if b and b["user_id"] != user["id"]:
        raise GestionError(f"{b['nombre']} tiene este caso abierto desde las {b['since'][11:16]}. Espere a que lo cierre "
                           "(un supervisor puede liberarlo).", 423)


def abrir(conn, user, key: str) -> dict:
    """Toma (o renueva) el bloqueo. Al abrir un caso abierto, quien lo abre queda como responsable."""
    caso = conn.execute("SELECT responsable, source_status FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not caso:
        raise GestionError("Caso no encontrado.", 404)
    previo = activo(conn, key)
    if previo and previo["user_id"] != user["id"]:
        return {"bloqueado": True, "por": previo["nombre"], "desde": previo["since"]}
    nombre, ahora = nombre_de(user), now_iso()
    conn.execute("DELETE FROM case_locks WHERE heartbeat<?", (_corte(),))
    conn.upsert("case_locks", {"key_notif": key, "user_id": user["id"], "username": user["username"], "nombre": nombre,
                               "since": previo["since"] if previo else ahora, "heartbeat": ahora}, ("key_notif",))
    otro = activo(conn, key)                       # por si dos personas lo abrieron en el mismo instante
    if otro and otro["user_id"] != user["id"]:
        return {"bloqueado": True, "por": otro["nombre"], "desde": otro["since"]}
    if not previo and caso["source_status"] == "abierto" and caso["responsable"] != nombre:
        conn.defer("UPDATE cases SET responsable=?, updated_at=? WHERE key_notif=?", (nombre, ahora, key))
        audit(conn, user, "case_update", key, {"responsable": {"antes": caso["responsable"], "ahora": nombre},
                                               "origen": "apertura del caso"})
    return {"bloqueado": False, "responsable": nombre}


def liberar(conn, user, key: str, forzar: bool = False) -> None:
    if forzar:
        b = activo(conn, key)
        conn.execute("DELETE FROM case_locks WHERE key_notif=?", (key,))
        if b and b["user_id"] != user["id"]:
            audit(conn, user, "caso_liberado", key, {"estaba_con": b["nombre"]})
    else:
        conn.execute("DELETE FROM case_locks WHERE key_notif=? AND user_id=?", (key, user["id"]))


def vista(conn, user, key: str):
    b = activo(conn, key)
    return {"por": b["nombre"], "desde": b["since"], "mio": b["user_id"] == user["id"]} if b else None
