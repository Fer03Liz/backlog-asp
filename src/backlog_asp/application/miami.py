"""Compras de la pieza registradas a mano en cada caso: en Miami o a CEVA Colombia.

Mientras el Open Orders no traiga el campo de Miami, el equipo registra aquí cada compra (fecha, cantidad, PO).
Con eso el tablero usa la llegada de la compra como fecha del caso y, en Miami, avisa cuando Apple trae la parte antes,
para evaluar cancelar la compra. Cuando llegue el campo en el Open Orders, se enlaza con oo_sales_ord/oo_item.

CEVA Colombia vende lo que tiene en su ONHAND (application/ceva.py) y no requiere aprobación de Apple. Su llegada por
defecto es la compra + `ceva_lead_days` días hábiles de Colombia. Un caso tiene a lo sumo una compra activa.
La tabla se sigue llamando miami_purchases; la columna `proveedor` vacía son las compras en Miami anteriores.
"""
from datetime import date, timedelta

from ..domain.calendario import Calendar, holidays_us, today
from ..domain.catalogos import PROVEEDORES
from ..domain.casos import enrich
from ..domain.errores import MiamiError
from ..domain.gestion import recepcion
from ..domain.partes import norm_part, solucion_con_aprobacion
from . import bloqueos
from .auditoria import audit, get_settings, now_iso


def _fecha(valor, campo, obligatoria=False):
    if valor in (None, ""):
        if obligatoria:
            raise MiamiError(f"Indique {campo}.", 422)
        return None
    try:
        return date.fromisoformat(valor).isoformat()
    except ValueError:
        raise MiamiError(f"Fecha no válida en {campo}.", 422)


def proveedor_de(compra: dict) -> str:
    return compra.get("proveedor") or "Miami"


def listar_caso(conn, key) -> list:
    out = [dict(r) for r in conn.execute("SELECT * FROM miami_purchases WHERE key_notif=? ORDER BY id DESC", (key,))]
    for c in out:
        c["proveedor"] = proveedor_de(c)
    return out


def registrar(conn, key, body: dict, user) -> dict:
    proveedor = body.get("proveedor") or "Miami"
    if proveedor not in PROVEEDORES:
        raise MiamiError("Proveedor no válido.", 422)
    case, activa, festivos = conn.select_many([
        ("SELECT * FROM cases WHERE key_notif=?", (key,)),
        ("SELECT proveedor FROM miami_purchases WHERE key_notif=? AND estado='Comprada'", (key,)),
        ("SELECT day FROM holidays_extra", ()),
    ])
    if not case:
        raise MiamiError("Caso no encontrado.", 404)
    case = case[0]
    bloqueos.exigir(conn, user, key)
    if activa:
        raise MiamiError(f"Este caso ya tiene una compra activa ({proveedor_de(dict(activa[0]))}). "
                         "Márquela recibida o cancélela primero.", 409)
    fecha = _fecha(body.get("fecha_compra"), "la fecha de compra", obligatoria=True)
    eta = _fecha(body.get("eta"), "la llegada esperada")
    if not eta and proveedor != "Miami":
        # CEVA Colombia está aquí: cuentan los días hábiles de Colombia (festivos y cierres propios de la bodega)
        lead = int(get_settings(conn).get("ceva_lead_days", "2"))
        eta = Calendar(r["day"] for r in festivos).add_business_days(date.fromisoformat(fecha), lead).isoformat()
    if not eta:
        lead = int(get_settings(conn).get("miami_lead_days", "7"))
        # El proveedor está en EE. UU.: los festivos federales no cuentan como día de movimiento
        base = date.fromisoformat(fecha)
        eta = (base + timedelta(days=lead)).isoformat()
        extra = sum(1 for k in range(lead + 1) if (base + timedelta(days=k)) in holidays_us((base + timedelta(days=k)).year))
        eta = (date.fromisoformat(eta) + timedelta(days=extra)).isoformat()
    if eta < fecha:
        raise MiamiError("La llegada esperada no puede ser anterior a la compra.", 422)
    try:
        cantidad = float(body.get("cantidad") or 1)
    except (TypeError, ValueError):
        raise MiamiError("Cantidad no válida.", 422)
    if not 0 < cantidad <= 999:
        raise MiamiError("La cantidad debe estar entre 1 y 999.", 422)
    part = (body.get("part") or case["assembly"] or "").strip().upper()[:40]
    po = (body.get("po") or "").strip()[:60] or None
    notas = (body.get("notas") or "").strip()[:500] or None
    now = now_iso()
    cur = conn.execute(
        """INSERT INTO miami_purchases(key_notif, part, part_norm, cantidad, fecha_compra, eta, po, notas, estado,
           user_id, username, created_at, updated_at, proveedor) VALUES(?,?,?,?,?,?,?,?, 'Comprada', ?,?,?,?,?)""",
        (key, part, norm_part(part), cantidad, fecha, eta, po, notas, user["id"], user["username"], now, now, proveedor))
    if solucion_con_aprobacion(case["option_jenny"], case["propuesta"]) == "FG" and case["aprobacion_kam"] == "Aprobada":
        conn.execute("UPDATE cases SET compra_fg='Compra enviada', updated_at=? WHERE key_notif=?", (now, key))
    audit(conn, user, "ceva_compra" if proveedor != "Miami" else "miami_compra", key,
          {"id": cur.lastrowid, "proveedor": proveedor, "parte": part, "cantidad": cantidad, "fecha_compra": fecha, "eta": eta, "po": po})
    return {"id": cur.lastrowid, "eta": eta, "proveedor": proveedor}


def actualizar(conn, pid: int, body: dict, user) -> dict:
    row = conn.execute("SELECT * FROM miami_purchases WHERE id=?", (pid,)).fetchone()
    if not row:
        raise MiamiError("Compra no encontrada.", 404)
    old = dict(row)
    bloqueos.exigir(conn, user, old["key_notif"])
    accion = body.get("accion")
    hoy = today().isoformat()
    now = now_iso()
    if accion in ("recibida", "cancelada") and old["estado"] != "Comprada":
        raise MiamiError(f"La compra ya está {old['estado'].lower()}.", 409)
    if accion == "recibida":
        fecha = _fecha(body.get("fecha"), "la fecha de recepción") or hoy
        conn.execute("UPDATE miami_purchases SET estado='Recibida', fecha_estado=?, updated_at=? WHERE id=?", (fecha, now, pid))
        # Igual que la llegada de una guía: marca la recepción del caso si no la tenía.
        case = dict(conn.execute("SELECT * FROM cases WHERE key_notif=?", (old["key_notif"],)).fetchone())
        diff = recepcion(case, fecha)
        if diff:
            sets = {k: v["ahora"] for k, v in diff.items()}
            conn.execute(f"UPDATE cases SET {', '.join(f'{k}=?' for k in sets)}, updated_at=? WHERE key_notif=?",
                         [*sets.values(), now, old["key_notif"]])
            origen = "compra a CEVA Colombia" if proveedor_de(old) != "Miami" else "compra en Miami"
            audit(conn, user, "case_update", old["key_notif"], {**diff, "origen": f"{origen} recibida (#{pid})"})
        detalle = {"estado": "Recibida", "fecha": fecha}
    elif accion == "cancelada":
        motivo = (body.get("motivo") or "").strip()[:300]
        if not motivo:
            raise MiamiError("Indique el motivo de la cancelación.", 422)
        conn.execute("UPDATE miami_purchases SET estado='Cancelada', fecha_estado=?, motivo=?, updated_at=? WHERE id=?",
                     (hoy, motivo, now, pid))
        detalle = {"estado": "Cancelada", "motivo": motivo}
    elif accion == "editar":
        cambios = {}
        if "eta" in body:
            cambios["eta"] = _fecha(body.get("eta"), "la llegada esperada", obligatoria=True)
        if "po" in body:
            cambios["po"] = (body.get("po") or "").strip()[:60] or None
        if "notas" in body:
            cambios["notas"] = (body.get("notas") or "").strip()[:500] or None
        cambios = {k: v for k, v in cambios.items() if v != old[k]}
        if not cambios:
            return {"ok": True, "cambios": 0}
        conn.execute(f"UPDATE miami_purchases SET {', '.join(f'{k}=?' for k in cambios)}, updated_at=? WHERE id=?",
                     [*cambios.values(), now, pid])
        detalle = {k: {"antes": old[k], "ahora": v} for k, v in cambios.items()}
    else:
        raise MiamiError("Acción no válida.", 422)
    audit(conn, user, f"miami_{accion}", old["key_notif"], {"id": pid, **detalle})
    return {"ok": True}


def listado(conn, ctx, incluir_cerradas: bool = False) -> dict:
    """Todas las compras (Miami y CEVA Colombia) con el estado del caso y sus alertas (pestaña Abastecimiento)."""
    sql = "SELECT * FROM miami_purchases" + ("" if incluir_cerradas else " WHERE estado='Comprada'") + " ORDER BY COALESCE(eta,'9999'), id"
    compras = [dict(r) for r in conn.execute(sql)]
    keys = {c["key_notif"] for c in compras}
    casos = {}
    if keys:
        marcas = ",".join("?" * len(keys))
        for r in conn.execute(f"SELECT * FROM cases WHERE key_notif IN ({marcas})", list(keys)):
            casos[r["key_notif"]] = enrich(dict(r), ctx)
    for c in compras:
        c["proveedor"] = proveedor_de(c)
        caso = casos.get(c["key_notif"]) or {}
        c["tienda"] = caso.get("list_name")
        c["opcion"] = caso.get("option_short")
        c["limite_fr"] = caso.get("limite_fr")
        c["caso_abierto"] = caso.get("source_status") == "abierto"
        c["alertas"] = [a for a in caso.get("alerts", []) if a["code"].startswith(("MIAMI_", "CEVA_ATRASADA"))] if c["estado"] == "Comprada" else []
    sin_compra = sum(1 for r in conn.execute(
        "SELECT key_notif FROM cases WHERE source_status='abierto' AND finalizado IS NULL AND option_jenny='Miami'")
        if r["key_notif"] not in ctx.miami)
    ceva_sin_compra = sum(1 for r in conn.execute(
        "SELECT key_notif FROM cases WHERE source_status='abierto' AND finalizado IS NULL AND propuesta=?", ("CEVA Colombia",))
        if r["key_notif"] not in ctx.miami)
    return {"compras": compras, "lead_dias": ctx.miami_lead, "lead_ceva": ctx.ceva_lead, "ceva_fecha": ctx.ceva_fecha,
            "resumen": {"activas": sum(1 for c in compras if c["estado"] == "Comprada"),
                        "evaluar": sum(1 for c in compras if any(a["code"] == "MIAMI_EVALUAR" for a in c["alertas"])),
                        "atrasadas": sum(1 for c in compras if any(a["code"] == "MIAMI_ATRASADA" for a in c["alertas"])),
                        "miami_sin_compra": sin_compra, "ceva_sin_compra": ceva_sin_compra,
                        "ceva_disponibles": len(ctx.ceva_asignado)}}
