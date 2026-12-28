"""Reembolso de iPhone Duo (V68): no hay inventario en el país, así que Apple le devuelve el dinero al cliente.

Proceso de la ACM (9 de diciembre de 2026, ajustado el 10): se le piden los datos a la cuenta, se envía un correo por reparación a
Customer Relations (alac_css_escalations@apple.com, nunca a alac_upgrades) y, apenas se envía, la parte se marca PNS en
Field Service Tool sin esperar respuesta. La ACM pidió no cambiar ni el asunto ni ningún campo del cuerpo: por eso el correo
lleva solo la plantilla, sin saludo ni firma.
El nombre, el teléfono y el correo del cliente van al borrador y no se guardan en la base ni en la bitácora.
"""
import html
import re

from ..domain import finishgoods
from ..domain.errores import GestionError
from . import contexto
from .auditoria import audit, now_iso
from .correos_apple import _html_doc, campo, completar, copia

MOTIVO = "backlog - KGB part unavailable with no alternative fulfillment options."
_DUO = re.compile(r"\biphone\s*duo\b|\bv68\b", re.I)


def es_duo(c) -> bool:
    textos = [c.get(k) or "" for k in ("product_description", "material_desc", "description")]
    return any(_DUO.search(t) or (finishgoods.leer(t) or {}).get("model") == "iphone duo" for t in textos)


def por_reembolsar(c) -> bool:
    """Línea de un iPhone Duo por resolver: sin pieza recibida, sin un reemplazo elegido y sin la escalación ya enviada."""
    return bool(c["pendiente"] and es_duo(c) and not c.get("refund_enviado") and not c.get("pns")
                and not c.get("sku_reemplazo") and not c.get("fecha_recepcion"))


def _campos(c) -> list:
    return [campo("cliente", "Customer Name"), campo("reparacion", "GSX Repair number", c.get("notifctn")),
            campo("telefono", "Phone Number"), campo("correo", "Email"),
            campo("monto", "Total Refund Amount (con impuestos)"),
            campo("pop", "POP attached (en Duo no es obligatorio)", "No", opciones=["No", "Yes"])]


def _correo(ctx, lineas: list, datos=None) -> dict:
    c = lineas[0]
    campos = completar(_campos(c), datos)
    v = {x["id"]: x["valor"] for x in campos}
    cuerpo = [("Refund reason", MOTIVO), ("Customer Name", v["cliente"]), ("GSX Repair number", v["reparacion"]),
              ("Phone Number", v["telefono"]), ("Email", v["correo"]), ("Total Refund Amount", v["monto"]), ("POP attached", v["pop"])]
    e = html.escape
    return {
        "reparacion": c["notifctn"], "tienda": c.get("list_name") or c.get("ship_to"), "casos": [x["key_notif"] for x in lineas],
        "partes": [x.get("assembly") for x in lineas], "plantilla": "refund",
        "para": ctx.settings.get("refund_email") or "", "cc": copia(ctx.settings.get("refund_cc"), ctx.settings.get("acm_email")),
        "subject": f"{v['cliente'] or '(nombre del cliente)'} {v['reparacion']} - Refund Request V68",
        "body": "\n".join(f"- {k}: {t}" for k, t in cuerpo),
        "html": _html_doc("<ul>" + "".join(f"<li>{e(k)}: {e(t)}</li>" for k, t in cuerpo) + "</ul>"),
        "campos": campos, "faltan_datos": [x["etiqueta"] for x in campos if x["obligatorio"] and not x["valor"]],
        "aviso": "Adjunte la POP (prueba de compra)." if v["pop"] == "Yes" else None,
    }


def _por_reparacion(casos) -> dict:
    grupos = {}
    for c in casos:
        grupos.setdefault(c["notifctn"], []).append(c)
    return grupos


def pendientes(conn, ctx) -> dict:
    """Los correos por enviar (uno por reparación) y las líneas ya escaladas a las que les falta el PNS."""
    casos = contexto.load_cases(conn, ctx)
    return {"correos": [_correo(ctx, g) for g in _por_reparacion(filter(por_reembolsar, casos)).values()],
            "falta_pns": [{"key": c["key_notif"], "reparacion": c["notifctn"], "parte": c.get("assembly"),
                           "tienda": c.get("list_name") or c.get("ship_to"), "enviado": c["refund_enviado"]}
                          for c in casos if c["pendiente"] and c.get("refund_enviado") and not c.get("pns")]}


def vista(conn, ctx, reparacion: str, datos=None) -> dict:
    """El correo como quedaría con esos datos, sin marcar nada."""
    lineas = _por_reparacion(filter(por_reembolsar, contexto.load_cases(conn, ctx))).get(reparacion)
    if not lineas:
        raise GestionError("Esa reparación no tiene un reembolso de iPhone Duo por enviar.", 404)
    return _correo(ctx, lineas, datos)


def preparar_envio(conn, ctx, user, reparacion: str, datos=None) -> dict:
    grupo = vista(conn, ctx, reparacion, datos)
    if grupo["faltan_datos"]:
        raise GestionError(f"Para el reembolso falta: {', '.join(grupo['faltan_datos'])}.", 409)
    for key in grupo["casos"]:
        conn.defer("UPDATE cases SET refund_enviado=?, updated_at=? WHERE key_notif=?", (ctx.today.isoformat(), now_iso(), key))
        audit(conn, user, "email_refund", key, {"para": grupo["para"], "plantilla": "refund"})      # sin datos del cliente
    return grupo
