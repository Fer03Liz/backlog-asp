"""Reporte diario por cuenta (sold-to): las reparaciones de todas sus tiendas con la ETA de despacho que asignamos, en Excel, como
página HTML o como correo. Es el único correo diario a los clientes: sale uno por cuenta (uno para Mac Center, uno para
iShop...), con la tabla en el cuerpo y un Excel adjunto, ya no uno por ship-to.

La cuenta es el soldto de Ingram (nombre y SAP ID, domain/soldto.py). La tienda que no se puede asignar a un soldto sin
adivinar queda en una cuenta por marca y dominio de su correo, marcada «sin soldto» para que se asigne en Contactos.

El Excel adjunto tiene la hoja «Casos» (cada reparación del cliente con su ETA estimada de despacho), el Backlog en la
plantilla de Apple (application/reporte_ingram.py) con las líneas de la cuenta y una hoja con lo despachado desde el último
día hábil. La «ETA estimada de despacho» es la misma fecha de la página, del correo y del Backlog a Apple (despacho
confirmado o estimado; nunca la EDD del KGB ni la ETA de Apple tal cual). No lleva precios, PO ni datos internos (motivo,
comentarios, observaciones).
"""
import html
import io
import json
import re
import unicodedata
import zipfile
from collections import defaultdict
from datetime import date
from email import message_from_bytes, policy

from ..domain.calendario import d, fmt, iso
from ..domain.cuentas import cuentas
from ..domain.errores import ErrorNegocio
from ..infrastructure import correo_smtp
from . import contexto, correos, correos_apple, reporte_ingram
from .auditoria import audit, now_iso
from .correos import grupo_tienda, parametros_tienda
from .reportes import SITUACION, _fecha_tienda, _valor

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TIPO_EDD = {"comprometida": "Confirmada", "despacho": "Despacho estimado", "apple": "Estimada", "sin_eta": "Estimada"}

# (título, tipo, ancho). «ETA estimada de despacho» es la fecha que mostramos en la página y en el correo (despacho
# confirmado o estimado); no es la EDD del KGB, que es otra cosa (cuándo llega la guía).
ETA = "ETA estimada de despacho"
_CASO = [("Soldto", "texto", 30), ("SAP ID (AR)", "texto", 14), ("Tienda", "texto", 34), ("Ship-to", "texto", 11),
         ("Notificación", "texto", 14), ("Línea", "num", 7), ("Reparación (GSX)", "texto", 18), ("Parte", "texto", 13),
         ("Descripción", "texto", 46), ("Serial", "texto", 16)]
PENDIENTES = _CASO + [("Creado", "fecha", 12), ("Días", "num", 7), ("Estado", "texto", 46), ("Reemplazo", "texto", 14),
                      (ETA, "fecha", 16), ("Tipo de fecha", "texto", 19)]
DESPACHADAS = _CASO + [("Parte enviada", "texto", 14), ("Creado", "fecha", 12), ("Despachado", "fecha", 12)]


def _base(c, soldto=None) -> dict:
    soldto = soldto or {}
    return {"Soldto": soldto.get("nombre"), "SAP ID (AR)": soldto.get("sap_id"),
            "Tienda": (c.get("list_name") or "").strip() or c.get("ship_to"), "Ship-to": c.get("ship_to"),
            "Notificación": c.get("notifctn"), "Línea": c.get("line_item"), "Reparación (GSX)": c.get("dispatch_id"),
            "Parte": c.get("assembly"), "Descripción": c.get("description"), "Serial": c.get("serial_no"),
            "Creado": c.get("created_on")}


def armar(conn, ctx) -> dict:
    """{cuenta: {"pendientes": [...], "despachadas": [...], "plantilla": [...]}}, en orden alfabético. `plantilla` son las
    filas del Excel (plantilla de Apple, sin datos internos): lo pendiente y lo ya despachado que Apple aún lista."""
    casos = contexto.load_cases(conn, ctx, include_closed=True, closed_days=10)
    nombres = {c["ship_to"]: c.get("list_name") or "" for c in casos if c.get("ship_to")}
    # La marca y el dominio se miran también en las tiendas del archivo que hoy no tienen casos
    for s, info in ctx.shipto.items():
        nombres.setdefault(s, info.get("name") or "")
    # La cuenta es el soldto de Ingram (nombre y SAP ID); la tienda que no se pudo asignar a uno sin adivinar sigue
    # agrupándose por marca y dominio del correo, como antes, y sale «sin soldto» para que se revise
    de = cuentas(nombres, {s: (ctx.shipto.get(s) or {}).get("cliente") for s in nombres})
    soldto_de = {}
    for s in nombres:
        sold = ctx.soldto_de(s, nombres[s])
        if sold:
            de[s] = sold["nombre"]
            soldto_de[sold["nombre"]] = sold

    td, horizonte = parametros_tienda(ctx)
    desde = iso(ctx.cal.prev_business_before(ctx.today))
    out = defaultdict(lambda: {"pendientes": [], "despachadas": [], "plantilla": [], "soldto": None})
    for c in casos:
        cuenta = de.get(c.get("ship_to"))
        if not cuenta:
            continue
        if c["pendiente"] or (c["finalizado"] and c.get("source_status") != "cerrado"):
            out[cuenta]["plantilla"].append(reporte_ingram.fila(c, ctx, td, horizonte, interno=False))
        if c["finalizado"]:
            if c["finalizado"][:10] >= desde:
                out[cuenta]["despachadas"].append({**_base(c, soldto_de.get(cuenta)), "Parte enviada": c.get("sku_reemplazo") or c.get("assembly"),
                                                   "Despachado": c["finalizado"]})
        elif c["pendiente"]:
            situacion = grupo_tienda(c, ctx, td, horizonte)
            edd, tipo = _fecha_tienda(c, ctx, td, horizonte)
            # Un reemplazo que la ACM aún no aprueba no se le muestra a la cuenta
            sku = None if c["reemplazo_pendiente"] and situacion != "confirmar" else c.get("sku_reemplazo")
            out[cuenta]["pendientes"].append({**_base(c, soldto_de.get(cuenta)), "Días": c.get("edad"), "Estado": SITUACION[situacion],
                                              "Reemplazo": sku, ETA: edd, "Tipo de fecha": TIPO_EDD[tipo],
                                              # fecha que queda como comunicada al enviar (igual que en el correo por tienda)
                                              "_key": c["key_notif"], "_comunicar": c["fecha_cliente"] if situacion == "fecha" else None})
    for k, g in out.items():
        g["soldto"] = soldto_de.get(k)
        for clave in ("pendientes", "despachadas"):
            g[clave].sort(key=lambda r: (r["Tienda"] or "", r["Notificación"] or "", r["Línea"] or 0))
        g["plantilla"].sort(key=lambda r: (r["Created_on"] or "", r["Key_Notif"]))
    return dict(sorted(out.items()))


def _tiendas(g: dict) -> list:
    return sorted({r["Ship-to"] for clave in ("pendientes", "despachadas") for r in g[clave]})


def _destinatarios(conn, ctx, ship_tos: list) -> tuple:
    """(Para, CC) de la cuenta: la suma de los correos y contactos de sus tiendas."""
    extra = defaultdict(list)
    for r in conn.execute("SELECT ship_to, email, tipo FROM contactos WHERE activo=1 ORDER BY id"):
        extra[r["ship_to"], r["tipo"]].append(r["email"])
    para, cc = [], []
    for s in ship_tos:
        info = ctx.shipto.get(s) or {}
        para += [info.get("email"), *extra[s, "Para"]]
        cc += [info.get("cc_email"), *extra[s, "CC"]]
    para = correos._lista(*para)
    en_para = {x.lower() for x in para}
    return "; ".join(para) or None, "; ".join(x for x in correos._lista(*cc) if x.lower() not in en_para) or None


def resumen(conn, ctx) -> list:
    out = []
    for k, g in armar(conn, ctx).items():
        ship_tos = _tiendas(g)
        para, cc = _destinatarios(conn, ctx, ship_tos)
        sold = g["soldto"] or {}
        out.append({"cuenta": k, "sap_id": sold.get("sap_id"), "sin_soldto": not sold, "vigilada": bool(sold.get("sin_casos")), "tiendas": len(ship_tos),
                    "pendientes": len(g["pendientes"]), "despachadas": len(g["despachadas"]), "para": para, "cc": cc})
    return out


def _hoja(ws, cols, filas):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    ws.append([t for t, _, _ in cols])
    for f in filas:
        ws.append([_valor(f.get(t), tipo) for t, tipo, _ in cols])
    for n, (_, tipo, ancho) in enumerate(cols, start=1):
        letra = get_column_letter(n)
        ws.column_dimensions[letra].width = ancho
        if tipo == "fecha":
            for cell in ws[letra][1:]:
                cell.number_format = "dd/mm/yyyy"
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3A5F")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{len(filas) + 1}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def _excel(g: dict) -> bytes:
    """Excel del cliente: «Casos» (cada reparación con su ETA estimada de despacho, la misma de la página y del correo),
    «Backlog» (la plantilla de Apple, sin datos internos) y, si hubo despachos recientes, «Despachadas»."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    if g["pendientes"]:
        ws.title = "Casos"
        _hoja(ws, PENDIENTES, g["pendientes"])
        ws = wb.create_sheet()
    ws.title = "Backlog"
    reporte_ingram.hoja_backlog(ws, g["plantilla"])
    if g["despachadas"]:
        _hoja(wb.create_sheet("Despachadas"), DESPACHADAS, g["despachadas"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _archivo(cuenta: str, fecha: str) -> str:
    return reporte_ingram.nombre_archivo(date.fromisoformat(fecha), cuenta)


def descargar(conn, user, ctx, cuenta: str | None = None) -> tuple:
    """(contenido, nombre, tipo): el Excel de una cuenta o, sin cuenta, un .zip con todas."""
    grupos = armar(conn, ctx)
    hoy = ctx.today.isoformat()
    if cuenta is not None:
        if cuenta not in grupos:
            raise ErrorNegocio("Esa cuenta no tiene reparaciones para reportar.", 404)
        data, nombre, tipo = _excel(grupos[cuenta]), _archivo(cuenta, hoy), XLSX
        grupos = {cuenta: grupos[cuenta]}
    else:
        if not grupos:
            raise ErrorNegocio("No hay reparaciones para reportar.", 404)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for k, g in grupos.items():
                zf.writestr(_archivo(k, hoy), _excel(g))
        data, nombre, tipo = buf.getvalue(), f"reporte_cuentas_{hoy}.zip", "application/zip"
    audit(conn, user, "reporte_cuenta", cuenta or "todas",
          {"cuentas": len(grupos), "lineas": sum(len(g["pendientes"]) for g in grupos.values())})
    return data, nombre, tipo


# ---------------------------------------------------------------- correo y HTML por cuenta
_CELDA = 'style="border:1px solid #999;padding:3px 8px;text-align:left;vertical-align:top"'
_EN_CORREO = ("Tienda", "Notificación", "Línea", "Reparación (GSX)", "Parte", "Descripción", "Estado", "Reemplazo", ETA,
              "Tipo de fecha", "Parte enviada", "Despachado")


def _texto(v, tipo) -> str:
    if v is None or v == "":
        return ""
    return fmt(d(v[:10])) if tipo == "fecha" else str(v)


def _tabla(titulo: str, columnas: list, filas: list) -> tuple:
    """(texto plano, HTML) de una tabla del correo."""
    cols = [(t, tipo) for t, tipo, _ in columnas if t in _EN_CORREO]
    valores = [[_texto(f.get(t), tipo) for t, tipo in cols] for f in filas]
    texto = f"{titulo}\n" + "\n".join("- " + " | ".join(f"{t}: {v}" for (t, _), v in zip(cols, fila) if v) for fila in valores)
    cab = "".join(f'<th {_CELDA[:-1]};background:#1f3a5f;color:#fff">{html.escape(t)}</th>' for t, _ in cols)
    cuerpo = "".join("<tr>" + "".join(f"<td {_CELDA}>{html.escape(v)}</td>" for v in fila) + "</tr>" for fila in valores)
    return texto, (f"<p><b>{html.escape(titulo)}</b></p>"
                   f'<table style="border-collapse:collapse;font-size:10pt"><tr>{cab}</tr>{cuerpo}</table>')


def _correo(conn, ctx, cuenta: str, g: dict, firma: str) -> dict:
    para, cc = _destinatarios(conn, ctx, _tiendas(g))
    sap = (g["soldto"] or {}).get("sap_id")
    intro = (f"Buenos días,\n\nEste es el estado de las reparaciones de {cuenta}{f' (SAP ID {sap})' if sap else ''} al {fmt(ctx.today)}. "
             "En el Excel adjunto, la hoja Casos trae cada reparación con su ETA estimada de despacho; "
             "la hoja Backlog es la plantilla de Apple con la misma fecha (New ETA Ingram).")
    if any(f["Estado"] == SITUACION["confirmar"] for f in g["pendientes"]):
        intro += ("\n\nHay reemplazos aprobados por Apple que necesitan la confirmación de su cliente: "
                  "por favor respondan este correo.")
    tablas = [_tabla(t, cols, filas) for t, cols, filas in (("Reparaciones pendientes", PENDIENTES, g["pendientes"]),
                                                            ("Despachadas", DESPACHADAS, g["despachadas"])) if filas]
    cierre = f"Saludos,\n{firma}"
    return {"cuenta": cuenta, "email": para, "cc": cc,
            "subject": f"Estado de sus reparaciones – {cuenta}{f' – SAP {sap}' if sap else ''} – {fmt(ctx.today)}",
            "body": "\n\n".join([intro, *(t for t, _ in tablas), cierre]),
            "html": correos_apple._html_doc(correos_apple._parrafos(intro) + "".join(h for _, h in tablas)
                                            + correos_apple._parrafos(cierre))}


def _mime(grupo: dict, g: dict, fecha: str) -> bytes:
    return correos_apple.eml({**grupo, "para": grupo["email"]},
                             [(_archivo(grupo["cuenta"], fecha), _excel(g), XLSX)])


def _registrar(conn, user, grupo: dict, g: dict, formato: str) -> None:
    """Deja la fecha comunicada y el envío de cada tienda en la bitácora, como el correo por tienda."""
    for ship_to in _tiendas(g):
        filas = [f for f in g["pendientes"] + g["despachadas"] if f["Ship-to"] == ship_to]
        keys = [f["_key"] for f in g["pendientes"] if f["Ship-to"] == ship_to]
        for f in filas:
            if f.get("_comunicar"):
                conn.defer("UPDATE cases SET fecha_comunicada=? WHERE key_notif=?", (f["_comunicar"], f["_key"]))
        conn.defer("INSERT INTO emails_log(at, user_id, ship_to, n_cases, keys) VALUES(?,?,?,?,?)",
                   (now_iso(), user["id"], ship_to, len(filas), json.dumps(keys)))
    detalle = {"formato": formato, "lineas": len(g["pendientes"])}
    if formato == "smtp":
        detalle.update({"para": grupo["email"], "cc": grupo["cc"]})
    audit(conn, user, "email_cuenta", grupo["cuenta"], detalle)


def _una(grupos: dict, cuenta: str) -> dict:
    if cuenta not in grupos:
        raise ErrorNegocio("Esa cuenta no tiene reparaciones para reportar.", 404)
    return grupos[cuenta]


def pagina_html(conn, user, ctx, firma: str, cuenta: str | None = None, para=None, cc=None) -> tuple:
    """(contenido, nombre, tipo): la página HTML de una cuenta o, sin cuenta, un .zip con todas."""
    grupos, hoy = armar(conn, ctx), ctx.today.isoformat()
    elegidas = [cuenta] if cuenta is not None else list(grupos)
    if not elegidas:
        raise ErrorNegocio("No hay reparaciones para reportar.", 404)
    paginas = []
    for k in elegidas:
        g = _una(grupos, k)
        grupo = _correo(conn, ctx, k, g, firma)
        if cuenta is not None:
            grupo = correos.editar(conn, grupo, para, cc)
        paginas.append((_archivo(k, hoy)[:-5] + ".html", correos_apple.pagina(_mime(grupo, g, hoy))))
        _registrar(conn, user, grupo, g, "html")
    if cuenta is not None:
        return paginas[0][1], paginas[0][0], "text/html; charset=utf-8"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for nombre, data in paginas:
            zf.writestr(nombre, data)
    return buf.getvalue(), f"reporte_cuentas_{hoy}.zip", "application/zip"


def enviar(conn, user, ctx, firma: str, cuenta: str, para=None, cc=None) -> dict:
    """Envía por SMTP el correo de la cuenta; si falla, no se registra nada."""
    grupos = armar(conn, ctx)
    g = _una(grupos, cuenta)
    grupo = correos.editar(conn, _correo(conn, ctx, cuenta, g, firma), para, cc)
    if not grupo["email"]:
        raise ErrorNegocio("El correo no tiene destinatario (Para).", 422)
    msg = message_from_bytes(_mime(grupo, g, ctx.today.isoformat()), policy=policy.default)
    del msg["X-Unsent"]
    msg["From"] = correo_smtp.remitente()
    resultado = correo_smtp.enviar(msg)
    _registrar(conn, user, grupo, g, "smtp")
    return {"para": grupo["email"], "cc": grupo["cc"], **resultado}
