"""Avisos de seguimiento: qué le toca hacer ahora a quien empezó cada caso.

Salen de lo registrado en el caso, así que no se marcan como leídos: desaparecen cuando el paso se hace. Solo van en la
campana; no se envía ningún correo. Los casos que nadie ha empezado los ve servicio al cliente y el supervisor.
"""
from datetime import date

from ..domain.calendario import Calendar, d, today
from ..domain.catalogos import NUEVA_SOLUCION
from ..domain.partes import solucion_con_aprobacion
from ..domain.seguimiento import solucion_efectiva
from .bloqueos import nombre_de
from .reemplazos import falta_compra

SIN_DUENO = ("atencion", "supervisor")
_COLUMNAS = ("key_notif, notifctn, line_item, list_name, ship_to, option_jenny, propuesta, estado, sku_reemplazo, aprobacion_kam, "
             "kam_enviado, kam_respuesta, confirmacion_cliente, cliente_enviado, apple_enviado, css_linea, compra_fg, reserva_sku, "
             "solucion_anterior, solucion_cambio_at, responsable, responsable_user")


def _dias(n) -> str:
    return "hoy" if not n else f"hace {n} día{'' if n == 1 else 's'}"


def pendientes(c: dict, hoy: date, cal, plazo: dict) -> list:
    """[(tipo, título, texto, desde, vencido)] de un caso pendiente. `plazo`: días de acm, cliente y gsx."""
    out = []
    def poner(tipo, titulo, texto, desde=None, vencido=False):
        out.append((tipo, titulo, texto, desde, vencido))
    if c.get("estado") == NUEVA_SOLUCION:
        ahora = solucion_efectiva(c.get("option_jenny"), c.get("propuesta")) or "por definir"
        poner("solucion", "Nueva solución", f"Pasó de {c.get('solucion_anterior') or 'otra'} a {ahora}. Revise qué sigue.", c.get("solucion_cambio_at"))
    solucion = solucion_con_aprobacion(c.get("option_jenny"), c.get("propuesta"))
    if not solucion:
        return out
    acm, cliente = c.get("aprobacion_kam"), c.get("confirmacion_cliente")
    if "Rechazada" in (acm, cliente):
        poner("rechazo", "Reemplazo rechazado", f"{'La ACM' if acm == 'Rechazada' else 'El cliente'} no aprobó el {solucion}. Busque otra solución.")
        return out
    if acm != "Aprobada":
        if c.get("kam_enviado") and (n := cal.business_days_between(d(c["kam_enviado"]), hoy)) >= plazo["acm"]:
            poner("acm", "La ACM no ha respondido", f"Se le pidió {_dias(n)} (hábiles). Envíe el recordatorio desde Correos.", c["kam_enviado"], True)
        return out
    if c.get("apple_enviado"):
        if not c.get("css_linea"):
            n = cal.business_days_between(d(c["apple_enviado"]), hoy)
            if n >= plazo["gsx"]:
                poner("gsx", "Sin línea en GSX", f"Se montó en ALAC {_dias(n)} (hábiles) y la línea no está registrada. Revise GSX o reclame desde Correos.",
                      c["apple_enviado"], True)
    elif cliente == "Aprobada":
        poner("alac", "Por montar en ALAC", f"El cliente aprobó el {solucion}. Descargue el correo de ALAC desde Correos.")
    elif not c.get("cliente_enviado"):
        poner("pregunta", "Pregúntele al cliente", f"La ACM aprobó el {solucion}. Descargue la pregunta para la tienda desde Correos.", c.get("kam_respuesta"))
    elif (n := (hoy - d(c["cliente_enviado"])).days) >= plazo["cliente"]:
        poner("cliente", "El cliente no ha respondido", f"Se le preguntó {_dias(n)}. Envíe el recordatorio desde Correos.", c["cliente_enviado"], True)
    if cliente == "Aprobada" and falta_compra(c):
        poner("compra", "FG sin comprar", "Va en paralelo con ALAC: sin la compra y la línea en GSX no se puede despachar.")
    return out


def listar(conn, user) -> list:
    casos, festivos, ajustes, gente = conn.select_many([
        (f"SELECT {_COLUMNAS} FROM cases WHERE source_status='abierto' AND finalizado IS NULL", ()),
        ("SELECT day FROM holidays_extra", ()),
        ("SELECT [key], value FROM settings WHERE [key] LIKE 'recordatorio_%'", ()),
        ("SELECT username, full_name FROM users WHERE active=1", ())])
    ajustes = {r["key"]: r["value"] for r in ajustes}
    plazo = {k: int(ajustes.get(f"recordatorio_{k}_dias") or 2) for k in ("acm", "cliente", "gsx")}
    activos = {r["username"] for r in gente}
    por_nombre = {nombre_de(dict(r)): r["username"] for r in gente}       # casos de antes: solo guardaban el nombre
    hoy, cal, out = today(), Calendar(r["day"] for r in festivos), []
    for r in casos:
        c = dict(r)
        dueno = c["responsable_user"] or por_nombre.get(c["responsable"])
        if dueno not in activos:
            dueno = None
        if dueno != user["username"] and not (dueno is None and user["role"] in SIN_DUENO):
            continue
        for tipo, titulo, texto, desde, vencido in pendientes(c, hoy, cal, plazo):
            out.append({"tipo": tipo, "titulo": titulo, "texto": texto, "desde": desde, "vencido": vencido, "key": c["key_notif"],
                        "notificacion": f"{c['notifctn']}-{int(c['line_item'] or 0):02d}", "tienda": c["list_name"] or c["ship_to"],
                        "sin_responsable": dueno is None})
    out.sort(key=lambda x: (not x["vencido"], x["desde"] or "9999", x["key"]))
    return out
