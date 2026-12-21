"""Recordatorios de lo que está esperando respuesta y reporte de aprobaciones a pedido de la ACM.

- ACM: se le pidió la aprobación hace N días hábiles y no ha respondido. Va la tabla del Template_Subs.
- Cotización: casos «En cotización» desde hace N días hábiles (correo interno).
- Cliente: la ACM ya aprobó y el cliente lleva N días calendario sin confirmar. Un correo por cuenta, sin precios.

Todo sale como borrador: el tablero no envía nada y pedir un recordatorio no cambia los casos.
"""
import html

from ..domain.calendario import d, fmt
from ..domain.errores import GestionError
from . import contexto, correos_apple, reemplazos, reporte_cuentas
from .auditoria import audit
from .correos import _lista


def _ref(c):
    return f"{c['notifctn']}-{int(c['line_item'] or 0):02d}"


def _fila(c, desde, dias) -> dict:
    return {"key": c["key_notif"], "notificacion": _ref(c), "tienda": c.get("list_name") or c.get("ship_to"),
            "parte": c.get("assembly"), "sku": c.get("sku_reemplazo"), "desde": desde.isoformat() if desde else None, "dias": dias}


def _pendientes(conn, ctx) -> dict:
    """{"acm": [(caso, desde, días)], "cotizacion": [...], "cliente": [...]} de lo que ya pasó el plazo."""
    t, cal = ctx.today, ctx.cal
    plazo = {k: int(ctx.settings.get(f"recordatorio_{k}_dias") or 2) for k in ("acm", "cotizacion", "cliente")}
    out = {"acm": [], "cotizacion": [], "cliente": []}
    for c in contexto.load_cases(conn, ctx):
        if not c["pendiente"]:
            continue
        solucion, acm = c.get("aprobacion_cliente"), c.get("aprobacion_kam")
        if solucion and acm == "Pendiente" and c.get("kam_enviado"):
            desde = d(c["kam_enviado"])
            dias = cal.business_days_between(desde, t)
            if dias >= plazo["acm"]:
                out["acm"].append((c, desde, dias))
        if c.get("estado") == "En cotización":
            desde = d(c.get("cotizacion_desde"))            # sin fecha: quedó así antes de que se guardara el día
            dias = cal.business_days_between(desde, t) if desde else None
            if dias is None or dias >= plazo["cotizacion"]:
                out["cotizacion"].append((c, desde, dias))
        if (solucion and acm == "Aprobada" and not c.get("apple_enviado")
                and c.get("confirmacion_cliente") not in ("Aprobada", "Rechazada")):
            desde = d(c.get("kam_respuesta"))
            dias = (t - desde).days if desde else None
            if dias is None or dias >= plazo["cliente"]:
                out["cliente"].append((c, desde, dias))
    for filas in out.values():
        filas.sort(key=lambda x: (-(x[2] if x[2] is not None else 9999), x[0]["key_notif"]))
    return out


def _tabla(columnas: list, filas: list) -> str:
    e = html.escape
    td = 'style="border:1px solid #000;padding:3px 6px;font-family:Calibri,Arial,sans-serif;font-size:10pt"'
    cab = "".join(f'<th {td[:-1]};background:#E0ECFF">{e(t)}</th>' for t in columnas)
    cuerpo = "".join("<tr>" + "".join(f"<td {td}>{e(str(v if v is not None else ''))}</td>" for v in f) + "</tr>" for f in filas)
    return f'<table style="border-collapse:collapse"><tr>{cab}</tr>{cuerpo}</table>'


def _correo(tipo, titulo, para, cc, asunto, intro, columnas, datos, filas, firma, cuenta=None) -> dict:
    cierre = f"Quedamos atentos a su respuesta.\n\nSaludos,\n{firma}"
    texto = "\n".join("- " + " | ".join(f"{k}: {v}" for k, v in zip(columnas, f) if v not in (None, "")) for f in datos)
    return {"tipo": tipo, "titulo": titulo, "cuenta": cuenta, "para": para, "cc": cc, "subject": asunto, "casos": filas,
            "body": f"{intro}\n\n{texto}\n\n{cierre}",
            "html": correos_apple._html_doc(correos_apple._parrafos(intro) + _tabla(columnas, datos) + correos_apple._parrafos(cierre))}


def _grupos(conn, ctx, firma: str) -> list:
    pend, hoy, out = _pendientes(conn, ctx), ctx.today, []
    if pend["acm"]:
        casos = [x[0] for x in pend["acm"]]
        g = correos_apple.solicitud_acm(
            conn, ctx, casos, "; ".join(_lista(ctx.settings.get("acm_email"))), firma,
            intro="Hola,\n\nLe recordamos que estos reemplazos siguen pendientes de su aprobación. El detalle está en el Excel adjunto.",
            asunto=f"Recordatorio: aprobaciones de backlog pendientes – {fmt(hoy)}")
        out.append({**g, "tipo": "acm", "titulo": "Aprobación de la ACM", "cuenta": None, "cc": None,
                    "casos": [_fila(*x) for x in pend["acm"]]})
    if pend["cotizacion"]:
        datos = [[_ref(c), c.get("list_name") or c.get("ship_to"), c.get("assembly"), c.get("sku_reemplazo"),
                  fmt(desde) if desde else "Sin fecha"] for c, desde, _ in pend["cotizacion"]]
        out.append(_correo("cotizacion", "Cotización", "; ".join(_lista(ctx.settings.get("cotizacion_email"))) or None, None,
                           f"Recordatorio: cotizaciones pendientes – {fmt(hoy)}", "Hola,\n\nEstos casos siguen pendientes de cotización:",
                           ["Notificación", "Tienda", "Parte", "SKU a cotizar", "En cotización desde"], datos,
                           [_fila(*x) for x in pend["cotizacion"]], firma))
    if pend["cliente"]:
        cuentas = reporte_cuentas.armar(conn, ctx)
        de = {f["_key"]: nombre for nombre, g in cuentas.items() for f in g["pendientes"]}
        por_cuenta = {}
        for x in pend["cliente"]:
            por_cuenta.setdefault(de.get(x[0]["key_notif"]) or x[0].get("list_name") or x[0].get("ship_to"), []).append(x)
        for nombre, filas in sorted(por_cuenta.items()):
            para, cc = reporte_cuentas._destinatarios(conn, ctx, sorted({x[0]["ship_to"] for x in filas}))
            datos = [[_ref(c), c.get("list_name") or c.get("ship_to"), c.get("assembly"), correos_apple.opcion_texto(c),
                      c.get("sku_reemplazo"), ctx.descripcion(c.get("sku_reemplazo")) or ""] for c, _, _ in filas]
            out.append(_correo("cliente", f"Aprobación del cliente: {nombre}", para, cc,
                               f"Recordatorio: confirmación de reemplazo pendiente – {nombre} – {fmt(hoy)}",
                               "Buenos días,\n\nNecesitamos que su cliente confirme el reemplazo de estos casos para continuar. "
                               "Por favor respondan este correo:",
                               ["Notificación", "Tienda", "Parte", "Solución", "Reemplazo", "Descripción"], datos,
                               [_fila(*x) for x in filas], firma, cuenta=nombre))
    return out


def listar(conn, ctx, firma: str) -> list:
    return [{k: v for k, v in g.items() if not k.startswith("_") and k != "html"} for g in _grupos(conn, ctx, firma)]


def borrador(conn, ctx, user, tipo: str, cuenta: str | None, firma: str) -> tuple:
    """(página .html, nombre) del recordatorio. No marca nada en los casos; queda en la bitácora."""
    g = next((x for x in _grupos(conn, ctx, firma) if x["tipo"] == tipo and x["cuenta"] == cuenta), None)
    if not g:
        raise GestionError("Ya no hay nada pendiente para ese recordatorio.", 404)
    adjuntos = [(g["adjunto_nombre"], correos_apple.adjunto_acm(g, ctx.currency), correos_apple.XLSX)] if tipo == "acm" else []
    audit(conn, user, "recordatorio", tipo, {"cuenta": cuenta, "casos": len(g["casos"])})
    nombre = "".join(ch for ch in (cuenta or "") if ch.isalnum() or ch in " -_").strip().replace(" ", "_")
    return correos_apple.pagina(correos_apple.eml(g, adjuntos)), f"recordatorio_{tipo}{'_' + nombre if nombre else ''}.html"


def aprobaciones(conn, ctx) -> tuple:
    """(Excel Template_Subs, nombre) con TODO lo que espera a la ACM (pedido o no): el reporte que ella solicita."""
    casos = [c for c in contexto.load_cases(conn, ctx)
             if c["pendiente"] and c.get("aprobacion_cliente") and c.get("aprobacion_kam") == "Pendiente" and c.get("sku_reemplazo")
             and not c.get("color_no_coincide")]
    if not casos:
        raise GestionError("No hay reemplazos con SKU pendientes de aprobación.", 404)
    casos.sort(key=lambda c: (c["notifctn"] or "", c["line_item"] or 0))
    cache = {}
    filas = [correos_apple.fila_template(conn, ctx, c, cache) for c in casos]
    return correos_apple.xlsx_template(filas, ctx.currency), f"Template_Subs_{ctx.today.isoformat()}.xlsx"
