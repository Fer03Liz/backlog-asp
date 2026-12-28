"""Pestaña «Enviados a Miami»: casos que resuelve Miami y cuya nota de venta hay que cancelar en SAP.

Un caso entra apenas pasa a solución Miami (por el backlog o por el equipo) y sigue en la lista hasta que alguien marque la nota
como cancelada, aunque el caso ya haya salido del backlog: si no se cancela, la pieza se puede despachar dos veces.
Si un caso con la nota cancelada deja de ser de Miami, se avisa: hay que volver a crearle la nota de venta.
"""
from ..domain.calendario import today
from ..domain.errores import GestionError
from ..domain.seguimiento import solucion_efectiva
from .auditoria import audit, now_iso
from .bloqueos import nombre_de

_SQL = """SELECT key_notif, notifctn, line_item, list_name, ship_to, assembly, description, option_jenny, propuesta, source_status,
          finalizado, miami_desde, nota_venta, venta_cancelada, venta_cancelada_por FROM cases WHERE miami_desde IS NOT NULL"""


def listar(conn) -> dict:
    out = {"por_cancelar": [], "canceladas": [], "volver_a_crear": []}
    for r in conn.execute(_SQL):
        c = dict(r)
        abierto = c["source_status"] == "abierto" and not c["finalizado"]
        es_miami = solucion_efectiva(c.pop("option_jenny"), c.pop("propuesta")) == "Miami"
        c.update(notificacion=f"{c['notifctn']}-{int(c['line_item'] or 0):02d}", tienda=c["list_name"] or c["ship_to"], abierto=abierto)
        if es_miami:
            out["canceladas" if c["venta_cancelada"] else "por_cancelar"].append(c)
        elif c["venta_cancelada"] and abierto:
            out["volver_a_crear"].append(c)
    out["por_cancelar"].sort(key=lambda c: (c["miami_desde"], c["key_notif"]))
    out["canceladas"].sort(key=lambda c: (c["venta_cancelada"], c["key_notif"]), reverse=True)
    out["canceladas"] = out["canceladas"][:200]
    return out


def guardar_nota(conn, user, key: str, nota) -> None:
    row = conn.execute("SELECT nota_venta FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not row:
        raise GestionError("Caso no encontrado.", 404)
    nota = (nota or "").strip()[:40] or None
    if nota != row["nota_venta"]:
        conn.defer("UPDATE cases SET nota_venta=?, updated_at=? WHERE key_notif=?", (nota, now_iso(), key))
        audit(conn, user, "nota_venta", key, {"antes": row["nota_venta"], "ahora": nota})


def cancelar(conn, user, keys: list, cancelada: bool = True) -> int:
    """Registra que la nota de venta ya se canceló en SAP (o corrige una marcada por error, o ya creada de nuevo)."""
    hechos = 0
    for key in dict.fromkeys(keys):
        row = conn.execute("SELECT miami_desde, nota_venta, venta_cancelada FROM cases WHERE key_notif=?", (key,)).fetchone()
        if not row or not row["miami_desde"] or bool(row["venta_cancelada"]) == cancelada:
            continue
        conn.defer("UPDATE cases SET venta_cancelada=?, venta_cancelada_por=?, updated_at=? WHERE key_notif=?",
                   (today().isoformat() if cancelada else None, nombre_de(user) if cancelada else None, now_iso(), key))
        audit(conn, user, "venta_cancelada" if cancelada else "venta_reactivada", key, {"nota": row["nota_venta"]})
        hechos += 1
    return hechos
