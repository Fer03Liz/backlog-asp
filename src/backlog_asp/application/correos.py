"""Correo diario por tienda: por despachar (con fecha), en gestión (sin fecha) y despachados.

Identifica cada línea por notificación y número de parte; nunca incluye precios, PO ni datos de otras tiendas.
"""
import io
import json
import zipfile
from collections import defaultdict
from email.message import EmailMessage

from ..domain.calendario import d, fmt, iso
from ..domain.partes import norm_part
from . import contexto
from .auditoria import audit, get_settings, now_iso


def signature(conn, user) -> str:
    """Nombre de quien envía y su firma personal (si no la definió, la firma general de los parámetros)."""
    sig = (user.get("firma") or "").strip() or get_settings(conn).get("email_signature", "")
    return f"{user['full_name']}\n{sig}" if user.get("full_name") else sig


def _lista(*valores) -> list:
    """Correos únicos (sin distinguir mayúsculas), en orden; acepta varios por texto separados por ; o ,."""
    vistos, out = set(), []
    for v in valores:
        for e in (v or "").replace(",", ";").split(";"):
            e = e.strip()
            if e and e.lower() not in vistos:
                vistos.add(e.lower())
                out.append(e)
    return out


def eta_estimada(c, ctx) -> tuple:
    """ETA que se le promete a la tienda (SOW 6.1.7: una ETA por parte). ETA de Apple + el plazo de tolerancia;
    si Apple no da ETA o esa fecha ya pasó, N días hábiles desde hoy (una fecha vencida no se promete)."""
    lim = d(c.get("limite_fr"))
    if lim and lim >= ctx.today:
        return lim, "apple"
    return ctx.cal.add_business_days(ctx.today, int(ctx.settings.get("eta_sin_fecha_dias", "10"))), "sin_eta"


def grupo_tienda(c, ctx, transit_days: int, horizon) -> str:
    """Bloque del correo a la tienda para un caso pendiente: confirmar, fecha (por despachar), arribo o gestión."""
    if c["reemplazo_pendiente"]:       # la ACM aún no aprueba (o rechazó) o falta el visto bueno del cliente
        aprobado = c.get("aprobacion_kam") == "Aprobada" and c.get("confirmacion_cliente") == "Pendiente"
        return "confirmar" if aprobado else "gestion"
    en_bodega = c["llegada_fuente"] in ("Recibido", "En inventario", "Inventario propio")
    transito = (transit_days > 0 and c["llegada_fuente"] == "KGB (guía)" and c["nivel"] != "rojo"
                and d(c["llegada"]) <= horizon)
    sku = norm_part(c.get("sku_reemplazo"))
    trazada = c["kgb_match"] in ("guia_parte", "guia_sustituto") or bool(sku and sku in ctx.kgb_by_part)
    return "fecha" if en_bodega or transito else "arribo" if trazada else "gestion"


def parametros_tienda(ctx) -> tuple:
    transit_days = int(ctx.settings.get("email_transit_days", "0"))
    return transit_days, ctx.cal.add_business_days(ctx.today, transit_days)


def email_groups(conn, ctx, firma: str) -> list:
    t = ctx.today
    transit_days, horizon = parametros_tienda(ctx)
    last_sent = {r["ship_to"]: r["at"][:10] for r in conn.execute(
        "SELECT ship_to, MAX(at) at FROM emails_log GROUP BY ship_to")}
    default_since = iso(ctx.cal.prev_business_before(t))
    contactos = defaultdict(lambda: {"Para": [], "CC": []})
    for r in conn.execute("SELECT ship_to, email, tipo FROM contactos WHERE activo=1 ORDER BY id"):
        contactos[r["ship_to"]][r["tipo"]].append(r["email"])

    groups = defaultdict(lambda: {"confirmar": [], "fecha": [], "arribo": [], "gestion": [], "despachados": []})
    for c in contexto.load_cases(conn, ctx, include_closed=True, closed_days=10):
        if c["fecha_despacho"]:
            if c["fecha_despacho"] >= last_sent.get(c["ship_to"], default_since):
                groups[c["ship_to"]]["despachados"].append(c)
        elif c["pendiente"]:
            groups[c["ship_to"]][grupo_tienda(c, ctx, transit_days, horizon)].append(c)

    def ref(c):
        return f"Notificación {c['notifctn']}-{int(c['line_item'] or 0):02d} | Parte {c.get('assembly') or '—'}"

    def eta(c):
        return f" | ETA estimada: {fmt(eta_estimada(c, ctx)[0])}"

    out = []
    for ship_to, g in groups.items():
        for rows in g.values():
            rows.sort(key=lambda c: (c["notifctn"] or "", c["line_item"] or 0))
        todos = g["confirmar"] + g["fecha"] + g["arribo"] + g["gestion"] + g["despachados"]
        store = (todos[0]["list_name"] or ship_to).strip()
        parts = [f"Buenos días,\n\nEste es el estado de sus casos de repuesto al {fmt(t)}:"]
        if g["confirmar"]:
            def confirmar(c):
                tipo = f" ({c['reemplazo_tipo']})" if c.get("reemplazo_tipo") else ""
                sku = f" | Reemplazo: {c['sku_reemplazo']}" if c.get("sku_reemplazo") else ""
                return f"- {ref(c)} | Solución: {c['aprobacion_cliente']}{tipo}{sku}{eta(c)}"
            parts.append("Confirme con su cliente (Apple ya aprobó el reemplazo; necesitamos que su cliente acepte el cambio "
                         "y nos responda este correo)\n" + "\n".join(confirmar(c) for c in g["confirmar"]))
        if g["fecha"]:
            parts.append("Por despachar\n" + "\n".join(
                f"- {ref(c)} | Despacho estimado: {fmt(d(c['fecha_cliente']))}" for c in g["fecha"]))
        if g["arribo"]:
            parts.append("En espera de arribo de la pieza a Colombia (ya viene en tránsito; le damos la fecha cuando llegue)\n" + "\n".join(
                f"- {ref(c)}" + (f" | Reemplazo: {c['sku_reemplazo']}" if c.get("sku_reemplazo") else "") + eta(c) for c in g["arribo"]))
        if g["gestion"]:
            parts.append("En gestión (la ETA es estimada; le confirmaremos la fecha cuando tengamos el repuesto)\n" + "\n".join(
                f"- {ref(c)}{eta(c)}" for c in g["gestion"]))
        if g["despachados"]:
            parts.append("Despachados\n" + "\n".join(
                f"- {ref(c)} | Despachado el {fmt(d(c['fecha_despacho']))}" for c in g["despachados"]))
        parts.append("Saludos,\n" + firma)
        info = ctx.shipto.get(ship_to) or {}
        extra = contactos.get(ship_to, {"Para": [], "CC": []})
        para = _lista(info.get("email"), *extra["Para"])
        cc = [e for e in _lista(info.get("cc_email"), *extra["CC"]) if e.lower() not in {x.lower() for x in para}]
        out.append({"ship_to": ship_to, "tienda": store, "email": "; ".join(para) or None, "cc": "; ".join(cc) or None,
                    "conteo": {k: len(v) for k, v in g.items()},
                    "casos": [c["key_notif"] for c in todos],
                    "partes": [c.get("assembly") for c in todos],
                    "fechas": {c["key_notif"]: c["fecha_cliente"] for c in g["fecha"]},
                    "subject": f"Estado de sus casos de repuesto – {store} – {fmt(t)}",
                    "body": "\n\n".join(parts)})
    out.sort(key=lambda g: g["tienda"])
    return out


def eml(group) -> bytes:
    msg = EmailMessage()
    if group["email"]:
        msg["To"] = group["email"]
    if group.get("cc"):
        msg["Cc"] = group["cc"]
    msg["Subject"] = group["subject"]
    msg["X-Unsent"] = "1"   # Outlook lo abre como borrador listo para enviar
    msg.set_content(group["body"])
    return bytes(msg)


def eml_name(group) -> str:
    safe = "".join(ch for ch in group["tienda"] if ch.isalnum() or ch in " -_").strip().replace(" ", "_")[:60]
    return f"correo_{safe or group['ship_to']}.eml"


def registrar(conn, user, group, formato) -> None:
    """Guarda la fecha comunicada (solo de los casos con fecha) y deja el envío en la bitácora."""
    for key, f in group["fechas"].items():
        conn.defer("UPDATE cases SET fecha_comunicada=? WHERE key_notif=?", (f, key))
    conn.defer("INSERT INTO emails_log(at, user_id, ship_to, n_cases, keys) VALUES(?,?,?,?,?)",
               (now_iso(), user["id"], group["ship_to"], len(group["casos"]), json.dumps(group["casos"])))
    audit(conn, user, "email", group["ship_to"], {"casos": len(group["casos"]), "formato": formato})


def zip_del_dia(conn, user, groups) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for g in groups:
            zf.writestr(eml_name(g), eml(g))
            registrar(conn, user, g, "lote")
    return buf.getvalue()
