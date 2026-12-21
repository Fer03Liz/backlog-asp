"""Correos a Apple por los reemplazos (WUR, Upgrade, cambio de color y FG).

Apple les dice «sustitutos» a estos reemplazos. En el tablero, sustituto es solo lo del listado oficial (misma parte, fit y
función, otro número): esos no los aprueba Apple y no pasan por aquí.

1. Aprobación de la ACM: un correo con todos los reemplazos por aprobar en el formato de Apple (Template_Subs): datos de la
   reparación (notificación, parte, precio stocking, guía, EDD y aging con esa EDD) y del reemplazo (SKU, precio, diferencia,
   ETA y aging con el reemplazo). La tabla va en el cuerpo y en un Excel adjunto.
2. Con la aprobación de la ACM (y, si es Upgrade, la confirmación del cliente): un correo por caso al equipo de soporte de
   Apple (alac_upgrades@apple.com) con copia a Mariana Zompero (ALAC Field Service), con las plantillas que ella compartió
   el 4 de diciembre de 2026:
   - WUR, Upgrade o cambio de color: asunto «COL - Substitution - fecha - SRO», tablas «Pieza original (cancelar)» y
     «Pieza sustituta», y la línea del KBB que se retorna y del RMA que se cancela.
   - FG: asunto «Colombia: Finish Good Product Replacement: <Dispatch>», con la plantilla del CRU (like for like o no).
     Antes de enviarlo se adjunta a mano el correo con la aprobación de Field Services.
Los correos salen como borradores .eml (X-Unsent) para abrir y enviar desde Outlook: el tablero no envía correos.
"""
import base64
import html
import io
from collections import Counter
from datetime import date
from email import message_from_bytes, policy
from email.message import EmailMessage

from ..domain.calendario import d, fmt
from ..domain.errores import GestionError
from ..domain.partes import cliente_conforme, norm_part
from . import contexto
from .auditoria import audit, now_iso

# Columnas del Template_Subs v3 de la ACM (hoja «Subs»): (grupo, título, campo, tipo)
COLUMNAS = [
    ("rep", "Country", "country", "texto"), ("rep", "Notification", "notification", "texto"), ("rep", "Part", "part", "texto"),
    ("rep", "Description", "description", "texto"), ("rep", "WC", "wc", "texto"), ("rep", "Stocking Price", "stocking", "dinero"),
    ("rep", "Ship to Name", "ship_to_name", "texto"), ("rep", "Part Request", "part_request", "fecha"), ("rep", "Option", "option", "texto"),
    ("rep", "Current ETA", "current_eta", "fecha"), ("rep", "Comments", "comments", "texto"), ("rep", "Aging (EDD)", "aging_edd", "numero"),
    ("sub", "Apple Option?", "apple_option", "texto"), ("sub", "Subs Part", "sub_part", "texto"),
    ("sub", "Description", "sub_description", "texto"), ("sub", "Stocking Price", "sub_stocking", "dinero"),
    ("sub", "Price Diff.", "price_diff", "diferencia"), ("sub", "ETA Subs", "eta_subs", "fecha"), ("sub", "Aging (Subs)", "aging_subs", "numero"),
    ("sub", "Days Saved", "days_saved", "numero"), ("sub", "Justification (If ≠ Apple option)", "justification", "texto"),
]
ANCHOS = (8, 16, 13, 30, 6, 14, 22, 12, 12, 12, 22, 11, 12, 14, 30, 14, 13, 12, 12, 11, 44)
N_REP = sum(1 for g, *_ in COLUMNAS if g == "rep")
AZUL, VERDE, AZUL_CLARO, VERDE_CLARO = "1E3A5F", "0F766E", "E0ECFF", "D1FAE5"      # los colores de la plantilla
# Cobertura del backlog -> lista de la plantilla (LP, IW, OOW, AC+, CS). Un código sin equivalencia sale tal cual.
COBERTURA = {"LP": "LP", "LI": "IW", "OO": "OOW", "CS": "CS"}
PRIMERA_FILA = 3


# ---------------------------------------------------------------- datos de una pieza
def _precio(ctx, parte):
    if not parte:
        return None
    pr = ctx.prices.get(str(parte).upper()) or ctx.prices_norm.get(norm_part(parte))
    if pr:
        return pr.get("stocking")
    return (ctx.fg.get(str(parte).strip().upper()) or {}).get("precio")


def _descripcion(conn, ctx, parte, cache=None):
    """Descripción de una pieza: Parts Data, precios, backlog, inventario propio, ONHAND de CEVA o KGB (la primera que la tenga)."""
    if not parte:
        return None
    n = norm_part(parte)
    if cache is not None and n in cache:
        return cache[n]
    desc = (ctx.parts_norm.get(n) or {}).get("description") or (ctx.prices_norm.get(n) or {}).get("description")
    if not desc:
        r = conn.select_many([("SELECT TOP 1 description FROM cases WHERE assembly=? AND description IS NOT NULL", (str(parte).strip().upper(),)),
                              ("SELECT TOP 1 descripcion FROM inventario WHERE part_norm=? AND descripcion IS NOT NULL", (n,)),
                              ("SELECT TOP 1 descripcion FROM ceva_onhand WHERE part_norm=? AND descripcion IS NOT NULL", (n,)),
                              ("SELECT TOP 1 prod_desc FROM kgb WHERE prod_norm=? AND prod_desc IS NOT NULL", (n,))])
        desc = next((fila[0][0] for fila in r if fila), None)
    if cache is not None:
        cache[n] = desc
    return desc


def _descripcion_original(ctx, c) -> str:
    """La que pide GSX: viene en la línea del backlog (Description_Assembly). Si falta, la de los maestros."""
    return c.get("description") or ctx.descripcion(c.get("assembly")) or ""


def eta_reemplazo(ctx, sku):
    """Cuándo tendríamos el SKU de reemplazo: (fecha, de dónde sale)."""
    n = norm_part(sku)
    if not n:
        return None, "Sin SKU de reemplazo"
    if ctx.inv_por_parte.get(n, 0) > 0:
        return ctx.today, "En inventario de Ingram"
    k = ctx.kgb_by_part.get(n)
    if k and k["qty"] > 0:
        guias = ", ".join(sorted(k["guides"])[:3])
        return d(k["edd"]), f"En tránsito de Apple{f' (guía {guias})' if guias else ''}"
    if ctx.ceva_por_parte.get(n, 0) > 0:
        return ctx.cal.add_business_days(ctx.today, ctx.ceva_lead), "Disponible en CEVA Colombia"
    if ctx.oo_llegada.get(n):
        return d(ctx.oo_llegada[n]), "Pedido en Open Orders de Apple"
    return None, "Sin unidades ni fecha de llegada"


def opcion_texto(c) -> str:
    """Cómo se nombra la opción en la plantilla de Apple: WUR, Upgrade o Cambio de Color (FG tiene su propia plantilla)."""
    if c.get("aprobacion_cliente") == "Upgrade" and c.get("reemplazo_tipo") == "Cambio de color":
        return "Cambio de Color"
    return c.get("aprobacion_cliente") or "Reemplazo"


def opcion_de_apple(c) -> bool:
    """¿El reemplazo es el que propone Apple? Si sus comentarios nombran piezas, debe ser una de ellas; si no nombran
    ninguna, debe ser la misma solución que trae en «Option»."""
    sugeridas = {norm_part(x["parte"]) for x in c.get("subs_clasif") or []}
    if sugeridas:
        return norm_part(c.get("sku_reemplazo")) in sugeridas
    return (c.get("option_short") or c.get("option_jenny")) == c.get("aprobacion_cliente")


def justificacion_sugerida(c, origen, eta_sub, edd) -> str:
    """Solo hechos que la herramienta conoce; la persona puede escribir la suya en el caso."""
    texto = f"{opcion_texto(c)}: {origen}"
    if eta_sub and edd and edd > eta_sub:
        texto += f". Llega {(edd - eta_sub).days} días antes que la pieza original"
    elif eta_sub and not edd:
        texto += ". La pieza original no tiene ETA"
    return texto + "."


def fila_template(conn, ctx, c, cache=None) -> dict:
    """Una fila del Template_Subs v3 para un caso con reemplazo propuesto."""
    creado = d(c.get("created_on"))
    eta = d(c.get("eta_jenny"))
    edd = d(c.get("kgb_edd")) or eta
    sku = c.get("sku_reemplazo")
    eta_sub, origen = eta_reemplazo(ctx, sku)
    p_orig, p_sub = _precio(ctx, c.get("assembly")), _precio(ctx, sku)
    if c.get("reserva_sku") and c.get("reserva_iwm"):
        origen = "Unidad reservada en nuestro inventario"
    de_apple = opcion_de_apple(c)
    aging_edd = (edd - creado).days if edd and creado else None
    aging_subs = (eta_sub - creado).days if eta_sub and creado else None
    return {
        "key": c["key_notif"], "country": "CO",
        "notification": f"{c.get('notifctn') or ''}-{int(c.get('line_item') or 0)}",
        "part": c.get("assembly"), "description": _descripcion_original(ctx, c),
        "wc": COBERTURA.get((c.get("warranty") or "").upper(), c.get("warranty")),
        "stocking": p_orig, "ship_to_name": c.get("list_name") or c.get("ship_to"), "part_request": creado,
        "option": c.get("option_jenny"), "current_eta": eta, "comments": c.get("comments_jenny"), "aging_edd": aging_edd,
        "apple_option": "Yes" if de_apple else "No",
        "tipo": opcion_texto(c) + (f" ({c['reemplazo_tipo']})" if c.get("reemplazo_tipo") not in (None, "", "Cambio de color") else ""),
        "sub_part": sku, "sub_description": ctx.descripcion(sku) or _descripcion(conn, ctx, sku, cache), "sub_stocking": p_sub,
        "price_diff": p_sub - p_orig if p_sub is not None and p_orig is not None else None,
        "eta_subs": eta_sub, "aging_subs": aging_subs,
        "days_saved": aging_edd - aging_subs if aging_edd is not None and aging_subs is not None else None,
        "justification": c.get("justificacion_subs") or (None if de_apple else justificacion_sugerida(c, origen, eta_sub, edd)),
    }


# ---------------------------------------------------------------- formato de la tabla (Excel, HTML y texto)
def _valor_texto(v, tipo, moneda):
    if v is None or v == "":
        return ""
    if tipo == "fecha":
        return fmt(v)
    if tipo in ("dinero", "diferencia"):
        signo = "+" if tipo == "diferencia" and v > 0 else ""
        return f"{signo}{moneda} {v:,.0f}".replace(",", ".")
    return str(v)


def _titulo(titulo, tipo, moneda) -> str:
    return f"{titulo} ({moneda})" if tipo in ("dinero", "diferencia") else titulo


def xlsx_template(filas: list, moneda: str) -> bytes:
    """Excel con el diseño del Template_Subs v3: hoja «Subs», sus listas y las fórmulas de diferencia y días ahorrados."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Subs"
    centro = Alignment(horizontal="center", vertical="center", wrap_text=True)
    lado = Side(style="thin", color="CBD5E1")
    borde = Border(left=lado, right=lado, top=lado, bottom=lado)
    total = len(COLUMNAS)
    ws.cell(row=1, column=1, value="Repair Information")
    ws.cell(row=1, column=N_REP + 1, value="Substitute Information")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=N_REP)
    ws.merge_cells(start_row=1, start_column=N_REP + 1, end_row=1, end_column=total)
    for col, (grupo, titulo, _, tipo) in enumerate(COLUMNAS, start=1):
        arriba, abajo = ws.cell(row=1, column=col), ws.cell(row=2, column=col, value=_titulo(titulo, tipo, moneda))
        arriba.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        arriba.fill = PatternFill("solid", fgColor=AZUL if grupo == "rep" else VERDE)
        abajo.font = Font(name="Calibri", size=10, bold=True, color="1F2937")
        abajo.fill = PatternFill("solid", fgColor=AZUL_CLARO if grupo == "rep" else VERDE_CLARO)
        arriba.alignment = abajo.alignment = centro
        arriba.border = abajo.border = borde
        ws.column_dimensions[get_column_letter(col)].width = ANCHOS[col - 1]
    ws.row_dimensions[2].height = 32
    letra = {campo: get_column_letter(n) for n, (_, _, campo, _) in enumerate(COLUMNAS, start=1)}
    for n, f in enumerate(filas, start=PRIMERA_FILA):
        formulas = {
            "price_diff": f'=IF(AND({letra["stocking"]}{n}<>"",{letra["sub_stocking"]}{n}<>""),{letra["sub_stocking"]}{n}-{letra["stocking"]}{n},"")',
            "days_saved": f'=IF(AND({letra["aging_edd"]}{n}<>"",{letra["aging_subs"]}{n}<>""),{letra["aging_edd"]}{n}-{letra["aging_subs"]}{n},"")',
        }
        for col, (_, _, campo, tipo) in enumerate(COLUMNAS, start=1):
            valor = formulas.get(campo, f[campo])
            celda = ws.cell(row=n, column=col, value=valor)
            if isinstance(valor, str) and campo not in formulas:
                celda.data_type = "s"           # un comentario que empiece por «=» es texto, no una fórmula
            celda.font = Font(name="Calibri", size=10, color="111827")
            celda.alignment, celda.border = centro, borde
            if tipo == "fecha":
                celda.number_format = "dd-mmm-yy"
            elif tipo == "dinero":
                celda.number_format = '"$"#,##0'
            elif tipo == "diferencia":
                celda.number_format = '+"$"#,##0;-"$"#,##0;"$"0'
    ultima = max(PRIMERA_FILA + len(filas) - 1, 30)
    for campo, lista in (("wc", '"LP,IW,OOW,AC+,CS"'), ("apple_option", '"Yes,No"')):
        dv = DataValidation(type="list", formula1=lista, allow_blank=True)
        dv.add(f"{letra[campo]}{PRIMERA_FILA}:{letra[campo]}{ultima}")
        ws.add_data_validation(dv)
    ws.freeze_panes = "C3"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


_TD = 'style="border:1px solid #000;padding:3px 6px;text-align:center;font-family:Calibri,Arial,sans-serif;font-size:10pt"'


def html_template(filas: list, moneda: str) -> str:
    e = html.escape
    cab1 = (f'<th colspan="{N_REP}" {_TD[:-1]};background:#{AZUL};color:#fff">Repair Information</th>'
            f'<th colspan="{len(COLUMNAS) - N_REP}" {_TD[:-1]};background:#{VERDE};color:#fff">Substitute Information</th>')
    cab2 = "".join(f'<th {_TD[:-1]};background:#{AZUL_CLARO if g == "rep" else VERDE_CLARO}">{e(_titulo(t, tipo, moneda))}</th>'
                   for g, t, _, tipo in COLUMNAS)
    cuerpo = "".join("<tr>" + "".join(f"<td {_TD}>{e(_valor_texto(f[campo], tipo, moneda))}</td>" for _, _, campo, tipo in COLUMNAS)
                     + "</tr>" for f in filas)
    return f'<table style="border-collapse:collapse"><tr>{cab1}</tr><tr>{cab2}</tr>{cuerpo}</table>'


def texto_template(filas: list, moneda: str) -> str:
    lineas = []
    for f in filas:
        v = {campo: _valor_texto(f[campo], tipo, moneda) for _, _, campo, tipo in COLUMNAS}
        lineas.append(
            f"- {v['notification']} | {v['ship_to_name']} | Parte {v['part']} ({v['wc']}) {v['stocking']} | "
            f"ETA {v['current_eta'] or '—'}, aging {v['aging_edd'] or '—'} días\n"
            f"  {f['tipo']}: {v['sub_part'] or 'por definir'} {v['sub_description']} {v['sub_stocking']} "
            f"(diferencia {v['price_diff'] or '—'}) | ETA {v['eta_subs'] or '—'}, aging {v['aging_subs'] or '—'} días"
            + (f" | {v['justification']}" if v["justification"] else ""))
    return "\n".join(lineas)


def _html_doc(cuerpo: str) -> str:
    return ('<html><body style="font-family:Calibri,Arial,sans-serif;font-size:11pt">' + cuerpo + "</body></html>")


def _parrafos(texto: str) -> str:
    return "".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in texto.split("\n\n"))


# ---------------------------------------------------------------- 1. aprobación de la ACM
def solicitud_acm(conn, ctx, casos: list, para: str, firma: str, intro: str = None, asunto: str = None) -> dict:
    """Correo a la ACM con los reemplazos por aprobar en el formato de Apple."""
    cache = {}
    casos = sorted(casos, key=lambda c: (c["notifctn"] or "", c["line_item"] or 0))
    filas = [fila_template(conn, ctx, c, cache) for c in casos]
    intro = intro or ("Hola,\n\nSolicitamos su aprobación para los siguientes reemplazos. Va la información de la reparación y "
                      "del reemplazo; el mismo detalle está en el Excel adjunto.")
    tipos = Counter(f["tipo"] for f in filas)
    intro += "\n\n" + " · ".join(f"{t}: {n}" for t, n in sorted(tipos.items()))
    cierre = f"Quedamos atentos a su respuesta.\n\nSaludos,\n{firma}"
    return {
        "para": para, "casos": [c["key_notif"] for c in casos], "filas": len(filas),
        "subject": asunto or f"Solicitud de aprobación de reemplazos – {fmt(ctx.today)}",
        "body": f"{intro}\n\n{texto_template(filas, ctx.currency)}\n\n{cierre}",
        "html": _html_doc(_parrafos(intro) + html_template(filas, ctx.currency) + _parrafos(cierre)),
        "_filas": filas,
        "adjunto_nombre": f"Reemplazos_por_aprobar_{ctx.today.isoformat()}.xlsx",
    }


def adjunto_acm(grupo: dict, moneda: str) -> bytes:
    return xlsx_template(grupo["_filas"], moneda)


# ---------------------------------------------------------------- 2. correo al equipo de soporte de Apple
def listo_para_apple(c) -> bool:
    """Reemplazo aprobado por la ACM (y por el cliente: siempre en Upgrade, en FG solo si se le pidió) que aún no se le envió a Apple."""
    return bool(c["pendiente"] and c.get("aprobacion_cliente") and c.get("aprobacion_kam") == "Aprobada"
                and cliente_conforme(c.get("aprobacion_cliente"), c.get("confirmacion_cliente"))
                and not c.get("apple_enviado") and not c.get("color_no_coincide"))


def _tabla_pieza(titulo: str, columnas: list, valores: list) -> str:
    e = html.escape
    rotulo = (f'<table style="border-collapse:collapse;margin-top:12px"><tr><td style="background:#e53228;font-weight:bold;'
              f'padding:3px 8px;font-family:Calibri,Arial,sans-serif;font-size:11pt">{e(titulo)}</td></tr></table>')
    cab = "".join(f'<th {_TD[:-1]};background:#0b1f5c;color:#fff;text-align:left">{e(c)}</th>' for c in columnas)
    fila = "".join(f'<td {_TD[:-1]};text-align:left">{e(v or "")}</td>' for v in valores)
    return f'{rotulo}<table style="border-collapse:collapse"><tr>{cab}</tr><tr>{fila}</tr></table>'


def _plantilla_sustitucion(conn, ctx, c, firma) -> tuple:
    op = opcion_texto(c)
    sku, original = c.get("sku_reemplazo") or "", c.get("assembly") or ""
    tienda = c.get("list_name") or c.get("ship_to") or ""
    wc, rep, notif = c.get("warranty") or "", c.get("dispatch_id") or "", c.get("notifctn") or ""
    desc_sub = ctx.descripcion(sku) or _descripcion(conn, ctx, sku) or ""
    intro = (f"Buen día, equipo:\n\nDebido a la no disponibilidad de pieza solicitada en la reparación, se ofrece opción ({op}) "
             "para dar solución al siguiente caso:")
    kbb = f"El KBB que se va a retornar es el {sku}. Por favor cancelar el RMA de la parte {original}."
    cierre = f"Saludos,\n{firma}"
    cols_o = ["Notificación", "Reparación", "Pieza (cancelar)", "Descripción parte original", "WC", "Tienda"]
    cols_s = ["Notificación", "Reparación", "Pieza sustituta (Apple)", "Descripción sustituto", "WC", "Tienda"]
    val_o = [notif, rep, original, _descripcion_original(ctx, c), wc, tienda]
    val_s = [notif, rep, sku, desc_sub, wc, tienda]
    texto = (f"{intro}\n\nPieza Original (cancelar)\n" + " | ".join(f"{k}: {v}" for k, v in zip(cols_o, val_o))
             + f"\n\nPieza Sustituta ({op})\n" + " | ".join(f"{k}: {v}" for k, v in zip(cols_s, val_s)) + f"\n\n{kbb}\n\n{cierre}")
    cuerpo = (_parrafos(intro) + _tabla_pieza("Pieza Original (cancelar)", cols_o, val_o)
              + _tabla_pieza(f"Pieza Sustituta ({op})", cols_s, val_s) + "<br>" + _parrafos(kbb) + _parrafos(cierre))
    return f"COL - Substitution - {fmt(ctx.today)} - {rep}", texto, _html_doc(cuerpo)


def _plantilla_fg(conn, ctx, c, firma) -> tuple:
    sku = c.get("sku_reemplazo") or ""
    igual = norm_part(sku) == norm_part(c.get("assembly"))
    tienda = ctx.shipto.get(c.get("ship_to")) or {}
    correo_tienda = (tienda.get("email") or "").replace(",", ";").split(";")[0].strip()
    precio = _precio(ctx, sku)
    campos = [
        ("NOMBRE DEL SOLICITANTE (AASP)", c.get("list_name") or ""),
        ("TELÉFONO DEL SOLICITANTE", ""),
        ("CORREO ELECTRÓNICO DEL SOLICITANTE", correo_tienda),
        ("NOMBRE Y UBICACIÓN DEL CENTRO DE SERVICIO", ", ".join(x for x in (c.get("list_name"), tienda.get("city")) if x)),
        ("SOLD TO", ""), ("SHIP TO", c.get("ship_to") or ""), None,
        ("NOMBRE DEL CLIENTE", ""), ("TELÉFONO DEL CLIENTE", ""), ("CORREO ELECTRÓNICO DEL CLIENTE", ""), None,
        ("NUMERO DE SERIE", c.get("serial_no") or ""), ("NUMERO DE REPARACIÓN", c.get("dispatch_id") or ""),
        ("ESTADO DE GARANTIA", c.get("warranty") or ""), ("FECHA DE COMPRA", ""),
        ("TIPO DE TECLADO", "(Ingles, Español, N/A)"), ("DISPOSITIVO SITUADO CON", "(EL CLIENTE o con EL AASP)"),
        ("NUMERO DE CASO GSX", ""), ("DESCRIPCIÓN BREVE DEL PROBLEMA", ""),
    ]
    ingram = [("Número de Material", sku), ("Nombre del Modelo", _descripcion(conn, ctx, sku) or ""),
              ("Valor de la unidad nueva", _valor_texto(precio, "dinero", ctx.currency)),
              ("Valor de Envío / Flete", ""), ("Impuestos de importación/ Duties", "")]
    if igual:
        titulo, nota = "LIKE FOR LIKE", ["Like for Like NO CUSTOMER CONTACT IS NEDDED"]
    else:
        titulo = "NOT LIKE FOR LIKE"
        nota = ["El Cliente ha aprobado el siguiente material disponible de Ingram.", "Outreach Date of Approval: ",
                "NO CUSTOMER CONTACT IS NEDDED"]
    lineas = ["Hola,", "", "Esta es la plantilla que se requiere para el pedido del CRU:", ""]
    lineas += ["" if x is None else f"{x[0]}: {x[1]}" for x in campos]
    lineas += ["", "FOR INGRAM ONLY", *nota, "", *(f"{k}: {v}" for k, v in ingram), "", "Saludos,", firma]
    texto = "\n".join(lineas)
    e = html.escape
    def bloque(pares):
        return "<br>".join("" if x is None else f"{e(x[0])}: <b>{e(x[1])}</b>" for x in pares)
    cuerpo = (f"<p><b>{titulo}</b></p><p>Hola,</p><p>Esta es la plantilla que se requiere para el pedido del CRU:</p>"
              f"<p>{bloque(campos)}</p><p style=\"color:#d00000\"><b>FOR INGRAM ONLY</b></p>"
              f"<p>{'<br>'.join(e(x) for x in nota)}</p><p>{bloque(ingram)}</p>" + _parrafos(f"Saludos,\n{firma}"))
    return f"Colombia: Finish Good Product Replacement: {c.get('dispatch_id') or ''}", texto, _html_doc(cuerpo)


def correo_apple(conn, ctx, c, firma) -> dict:
    """Borrador para alac_upgrades de un caso aprobado. `falta` dice qué dato impide generarlo."""
    falta = [x for x, ok in (("Dispatch ID (reparación)", c.get("dispatch_id")), ("SKU de reemplazo", c.get("sku_reemplazo"))) if not ok]
    fg = c.get("aprobacion_cliente") == "FG"
    subject, texto, cuerpo = (_plantilla_fg if fg else _plantilla_sustitucion)(conn, ctx, c, firma)
    return {
        "key": c["key_notif"], "notificacion": f"{c['notifctn']}-{int(c['line_item'] or 0):02d}",
        "tienda": c.get("list_name") or c.get("ship_to"), "parte": c.get("assembly"), "sku": c.get("sku_reemplazo"),
        "tipo": opcion_texto(c), "plantilla": "fg" if fg else "sustitucion", "dispatch_id": c.get("dispatch_id"),
        "para": ctx.settings.get("apple_soporte_email") or "", "cc": ctx.settings.get("apple_soporte_cc") or "",
        "subject": subject, "body": texto, "html": cuerpo, "falta": falta,
        "aviso": ("Adjunte el correo con la aprobación de Field Services antes de enviarlo." if fg else None),
    }


def pendientes_apple(conn, ctx, firma) -> list:
    return [correo_apple(conn, ctx, c, firma) for c in contexto.load_cases(conn, ctx) if listo_para_apple(c)]


def preparar_envio(conn, ctx, user, key: str, firma: str) -> dict:
    c = next((c for c in contexto.load_cases(conn, ctx) if c["key_notif"] == key), None)
    if not c or not listo_para_apple(c):
        raise GestionError("Este caso no tiene un reemplazo aprobado pendiente de enviar a Apple.", 404)
    grupo = correo_apple(conn, ctx, c, firma)
    if grupo["falta"]:
        raise GestionError(f"Falta {' y '.join(grupo['falta'])} para el correo a Apple.", 409)
    conn.defer("UPDATE cases SET apple_enviado=?, updated_at=? WHERE key_notif=?", (ctx.today.isoformat(), now_iso(), key))
    audit(conn, user, "email_apple", key, {"para": grupo["para"], "asunto": grupo["subject"], "plantilla": grupo["plantilla"]})
    return grupo


# ---------------------------------------------------------------- borrador .eml
def eml(grupo: dict, adjuntos=()) -> bytes:
    """Borrador para Outlook: texto, HTML (si lo hay) y adjuntos [(nombre, bytes, tipo MIME)]."""
    msg = EmailMessage()
    if grupo.get("para"):
        msg["To"] = grupo["para"].replace(";", ",")   # en la cabecera se separan con coma: con «;» solo llega al primero
    if grupo.get("cc"):
        msg["Cc"] = grupo["cc"].replace(";", ",")
    msg["Subject"] = grupo["subject"]
    msg["X-Unsent"] = "1"
    msg.set_content(grupo["body"])
    if grupo.get("html"):
        msg.add_alternative(grupo["html"], subtype="html")
    for nombre, datos, mime in adjuntos:
        principal, sub = mime.split("/", 1)
        msg.add_attachment(datos, maintype=principal, subtype=sub, filename=nombre)
    return bytes(msg)


# ---------------------------------------------------------------- descarga en HTML
_COPIAR = ("var r=document.createRange();r.selectNodeContents(document.getElementById('correo'));var s=getSelection();"
           "s.removeAllRanges();s.addRange(r);document.execCommand('copy');this.textContent='Correo copiado: péguelo en Outlook'")


def pagina(data: bytes) -> bytes:
    """El borrador como página web, para que la tabla no se deforme: destinatarios y asunto, botón para copiar el cuerpo
    con su formato y los adjuntos para descargar. Se arma a partir del .eml (así sirve para los correos ya guardados)."""
    msg = message_from_bytes(data, policy=policy.default)
    e = html.escape
    cuerpo = msg.get_body(("html",)).get_content()
    cuerpo = cuerpo[cuerpo.find(">", cuerpo.find("<body")) + 1:cuerpo.rfind("</body>")]
    datos = "".join(f"<div><b>{rotulo}:</b> {e(str(msg[campo]))}</div>"
                    for rotulo, campo in (("Para", "To"), ("CC", "Cc"), ("Asunto", "Subject")) if msg[campo])
    adjuntos = "".join(
        f'<div><a download="{e(a.get_filename())}" href="data:{a.get_content_type()};base64,'
        f'{base64.b64encode(a.get_payload(decode=True)).decode("ascii")}">Descargar adjunto: {e(a.get_filename())}</a></div>'
        for a in msg.iter_attachments())
    return (f'<!doctype html><html lang="es"><head><meta charset="utf-8"><title>{e(str(msg["Subject"]))}</title></head>'
            '<body style="font-family:Calibri,Arial,sans-serif;font-size:11pt;margin:16px">'
            f'<div style="border-bottom:1px solid #999;padding-bottom:10px;margin-bottom:14px">{datos}{adjuntos}'
            f'<button type="button" style="margin-top:8px;padding:6px 14px" onclick="{_COPIAR}">Copiar correo</button></div>'
            f'<div id="correo">{cuerpo}</div></body></html>').encode("utf-8")


# ---------------------------------------------------------------- descarga en HTML
_COPIAR = ("var r=document.createRange();r.selectNodeContents(document.getElementById('correo'));var s=getSelection();"
           "s.removeAllRanges();s.addRange(r);document.execCommand('copy');this.textContent='Correo copiado: péguelo en Outlook'")


def pagina(data: bytes) -> bytes:
    """El borrador como página web, para que la tabla no se deforme: destinatarios y asunto, botón para copiar el cuerpo
    con su formato y los adjuntos para descargar. Se arma a partir del .eml (así sirve para los correos ya guardados)."""
    msg = message_from_bytes(data, policy=policy.default)
    e = html.escape
    cuerpo = msg.get_body(("html",)).get_content()
    cuerpo = cuerpo[cuerpo.find(">", cuerpo.find("<body")) + 1:cuerpo.rfind("</body>")]
    datos = "".join(f"<div><b>{rotulo}:</b> {e(str(msg[campo]))}</div>"
                    for rotulo, campo in (("Para", "To"), ("CC", "Cc"), ("Asunto", "Subject")) if msg[campo])
    adjuntos = "".join(
        f'<div><a download="{e(a.get_filename())}" href="data:{a.get_content_type()};base64,'
        f'{base64.b64encode(a.get_payload(decode=True)).decode("ascii")}">Descargar adjunto: {e(a.get_filename())}</a></div>'
        for a in msg.iter_attachments())
    return (f'<!doctype html><html lang="es"><head><meta charset="utf-8"><title>{e(str(msg["Subject"]))}</title></head>'
            '<body style="font-family:Calibri,Arial,sans-serif;font-size:11pt;margin:16px">'
            f'<div style="border-bottom:1px solid #999;padding-bottom:10px;margin-bottom:14px">{datos}{adjuntos}'
            f'<button type="button" style="margin-top:8px;padding:6px 14px" onclick="{_COPIAR}">Copiar correo</button></div>'
            f'<div id="correo">{cuerpo}</div></body></html>').encode("utf-8")


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
