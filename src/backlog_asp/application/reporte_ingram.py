"""Backlog en la plantilla «KGB Parts Backlog — Ingram Update Template» de Apple (la que llena Ingram cada día).

34 columnas, exactamente las del archivo de Apple (no se agrega ni se mueve nada):
- A–X: datos de Apple (no se cambian). Lo que la herramienta no guarda se arma así: Soldto = primer cliente del KGB
  (`kgb_cust_ids`), Country = Colombia, Age = días desde la creación hasta hoy y Aging = ETA de Apple - creación.
- Y, AB, AE, AF: fórmulas de Excel (bandera inicial, diferencia de ETA, aging de reparación de Ingram y su bandera).
- Z, AA, AC, AD, AG, AH: lo que llena Ingram. Aquí salen de lo que ya sabe la herramienta (estado del caso, fecha que se
  le promete a la tienda, motivo del backlog y alertas). La persona los revisa en el Excel antes de enviarlos.

La versión para el cliente (`interno=False`) deja en blanco lo interno: PO, comentarios y notas de Apple, razón del
retraso, motivo y observaciones. Es la misma decisión del reporte por cuenta: la tienda ve tiempos, no el análisis.
"""
import io
from datetime import date

from ..domain.calendario import d, iso
from ..domain.catalogos import CAUSAS_ETA, MOTIVOS
from ..domain.casos import CEVA
from . import contexto
from .correos import parametros_tienda
from .eta import en_bodega
from .reportes import _categoria, _fecha_tienda, _valor

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NAVY, SLATE, TEAL = "1B365D", "475569", "0F766E"
BANDERA = {"rojo": "🔴", "amarillo": "🟡", "verde": "🟢", "pendiente": "⚪"}

# (título del archivo de Apple, tipo, ancho, grupo): grupo apple = navy, calc = fórmula (slate), ingram = teal
COLUMNAS = [
    ("Soldto", "num", 10, "apple"), ("Notifctn", "num", 14, "apple"), ("Line_item", "num", 10, "apple"),
    ("Key_Notif", "texto", 17, "apple"), ("Assembly", "texto", 14, "apple"), ("Description_Assembly", "texto", 38, "apple"),
    ("Created_on", "fecha", 12, "apple"), ("PO_Number", "num", 16, "apple"), ("Ship_to", "num", 10, "apple"),
    ("List_Name", "texto", 28, "apple"), ("Country", "texto", 11, "apple"), ("Material_desc", "texto", 24, "apple"),
    ("Serial_No", "texto", 15, "apple"), ("Warranty_coverage", "texto", 10, "apple"), ("Report_date", "fecha", 12, "apple"),
    ("Product Family", "texto", 15, "apple"), ("Age", "num", 7, "apple"), ("Repair Strategy", "texto", 10, "apple"),
    ("Product Description", "texto", 32, "apple"), ("Option", "texto", 18, "apple"),
    ("Initial ETA Resolution", "fecha", 14, "apple"), ("Comments", "texto", 26, "apple"), ("Aging", "num", 9, "apple"),
    ("Notes", "texto", 18, "apple"),
    ("FLAG Resolution (Initial)", "texto", 14, "calc"), ("Ingram Status", "texto", 24, "ingram"),
    ("New ETA Ingram", "fecha", 15, "ingram"), ("Diff ETA (Days)", "num", 13, "calc"),
    ("ETA Delay Reason", "texto", 24, "ingram"), ("Missed Reason", "texto", 25, "ingram"),
    ("Aging Repair (Ingram)", "num", 14, "calc"), ("FLAG Resolution (Ingram)", "texto", 14, "calc"),
    ("Last Updated", "fecha", 12, "ingram"), ("Observations / Action Plan", "texto", 120, "ingram"),
]
TITULOS = [c[0] for c in COLUMNAS]
# Listas desplegables de Z, AC y AD: las de la plantilla de Apple, sin los valores que Ferxxo pidió no usar (23-dic-2026):
# «Other», «New Line in Progress», «Purchasing AC» y las razones que sobran. Miami se escribe «In Transit Miami».
ESTADOS = ["Quoting", "Waiting Customer Confirmation", "FG in Transit", "Prepare to Ship", "Waiting Intransit AWB",
           "In Transit Miami", "Dispatched"]
RAZONES_RETRASO = list(dict.fromkeys(razon for razon, _ in CAUSAS_ETA.values()))
TRANSPORTE, EJECUCION, DESPACHO, PROVEEDOR_FG, CONFIRMACION, SIN_INVENTARIO = RAZONES_RETRASO
RAZONES_PERDIDA = MOTIVOS          # «Missed Reason»: es el mismo catálogo de motivos del backlog, sin traducción
# Lo que no sale en el Excel que va a la tienda
INTERNAS = {"PO_Number", "Comments", "Notes", "ETA Delay Reason", "Missed Reason", "Observations / Action Plan"}
DIAS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _md(v) -> str:
    f = d(v)
    return f"{f.month}/{f.day}" if f else "—"


def _letra(titulo: str) -> str:
    from openpyxl.utils import get_column_letter
    return get_column_letter(TITULOS.index(titulo) + 1)


# ---------------------------------------------------------------- reglas de las columnas de Ingram
def estado_ingram(c) -> str:
    """Ingram Status: en qué punto va el caso, según lo que ya sabe la herramienta. Lo comprado a CEVA es «Prepare to Ship».
    No se asignan «Purchasing AC» (Apple, 22-dic-2026) ni «New Line in Progress» ni «Other» (Ferxxo, 23-dic-2026)."""
    if c.get("finalizado"):
        return "Dispatched"
    reemplazo = c.get("aprobacion_cliente")                       # WUR, Upgrade o FG
    if reemplazo:
        aprobado = c.get("aprobacion_kam") == "Aprobada"
        if reemplazo == "FG":
            if not aprobado:
                return "Quoting"
            if c.get("compra_fg") == "Compra enviada":
                return "FG in Transit"
            return "FG in Transit" if c.get("apple_enviado") or c.get("confirmacion_cliente") == "Aprobada" else "Waiting Customer Confirmation"
        if not aprobado:
            return "Waiting Customer Confirmation"                # espera las aprobaciones
        return "Prepare to Ship" if c.get("apple_enviado") or c.get("confirmacion_cliente") == "Aprobada" else "Waiting Customer Confirmation"
    if en_bodega(c):
        return "Prepare to Ship"
    compra = c.get("compra_miami")
    if compra:
        return "Prepare to Ship" if compra.get("proveedor") == CEVA else "In Transit Miami"
    solucion = c.get("propuesta") if c.get("propuesta") not in (None, "", "Mantener") else c.get("option_jenny")
    if solucion == "In Transit":
        return "Waiting Intransit AWB"
    if solucion == "Miami":
        return "In Transit Miami"
    if solucion in ("OH", CEVA, "Sustituto"):                     # se compra a CEVA o sale con el sustituto
        return "Prepare to Ship"
    return "Waiting Customer Confirmation" if solucion == "Refund" else "Quoting"      # lo demás: solución por definir


def razon_perdida(c) -> str | None:
    """Missed Reason de Apple: el motivo que confirmó la persona (es la misma lista); sin motivo, queda en blanco."""
    motivo = c.get("motivo")
    return motivo if motivo in RAZONES_PERDIDA else None


def razon_retraso(c, estado, nueva, inicial) -> str | None:
    """ETA Delay Reason: obligatoria cuando la fecha de Ingram pasa la ETA de Apple o se corrió frente a la anterior."""
    if not nueva or estado == "Dispatched":
        return None
    pasa_apple = bool(inicial) and nueva[:10] > inicial[:10]
    se_corrio = bool(c.get("eta_anterior")) and nueva[:10] > c["eta_anterior"][:10]
    if not (pasa_apple or se_corrio):
        return None
    if c.get("eta_causa") in CAUSAS_ETA:                          # la justificación registrada manda
        return CAUSAS_ETA[c["eta_causa"]][0]
    if c.get("aprobacion_cliente") and estado in ("Quoting", "Waiting Customer Confirmation") or c.get("option_jenny") == "Refund":
        return CONFIRMACION
    if en_bodega(c):
        return DESPACHO
    if c.get("aprobacion_cliente") == "FG":
        return EJECUCION
    if c.get("compra_miami"):                                     # comprada a Miami o a CEVA y sin entregar
        return TRANSPORTE
    if c.get("pedida_apple") and c.get("option_jenny") != "OH":   # pedida a Apple y sin despachar: el atraso es de Apple
        return TRANSPORTE
    if c.get("option_jenny") == "In Transit" or any(a["code"] in ("GUIA_RETRASADA", "FUERA_SLA_APPLE") for a in c["alerts"]):
        return TRANSPORTE
    return SIN_INVENTARIO


def observaciones(c, ctx, estado, nueva, inicial) -> str | None:
    """Observations / Action Plan, en inglés (lo lee Apple). Toda fecha de Ingram mayor a la ETA de Apple se justifica."""
    partes, eta, cal = [], d(inicial), ctx.cal
    if estado == "Dispatched":
        a_tiempo = eta and d(nueva) <= eta
        partes.append(f"Dispatched on {_md(nueva)}." + (f" {'Within' if a_tiempo else 'After'} initial ETA ({_md(inicial)})." if eta else ""))
    elif eta and d(nueva) and d(nueva) > eta:
        limite = d(c.get("limite_fr"))
        if not cal.is_business(eta):
            partes.append(f"Apple ETA {_md(inicial)} falls on a {DIAS[eta.weekday()]} (non-business day); "
                          f"first business day is {_md(iso(cal.first_business_from(eta)))}.")
        elif c.get("llegada_fuente") == "KGB (guía)" and d(c.get("kgb_edd")) and d(c["kgb_edd"]) > eta:
            partes.append(f"KGB EDD {_md(c['kgb_edd'])} is after the Apple ETA {_md(inicial)}.")
        elif limite and d(nueva) > limite:
            partes.append(f"Earliest possible dispatch is {_md(nueva)}, after the Apple ETA + {ctx.tol} days limit ({_md(iso(limite))}).")
        else:
            partes.append(f"Receiving and dispatch handling on the next business day after Apple ETA {_md(inicial)}: {_md(nueva)}.")
    if estado == "Prepare to Ship" and c.get("option_jenny") == "OH" and not en_bodega(c) and not c.get("compra_miami") and not c.get("aprobacion_cliente") and c.get("propuesta") in (None, "", "Mantener", "OH"):
        partes.append("To be purchased from CEVA.")
    if c.get("aprobacion_cliente") == "FG" and c.get("compra_fg") == "Esperando compra" and c.get("confirmacion_cliente") == "Aprobada":
        partes.append("FG approved; purchase in progress.")
    elif estado != "Dispatched" and c.get("aprobacion_cliente") and c.get("aprobacion_kam") != "Aprobada":
        partes.append("Replacement pending ACM approval.")
    elif estado == "Prepare to Ship" and c.get("propuesta") == "Sustituto":
        partes.append(f"Will be fulfilled with substitute part {c.get('sku_reemplazo') or ''}".strip() + ".")
    elif estado == "Prepare to Ship" and c.get("propuesta") == CEVA and not c.get("compra_miami"):
        partes.append("To be purchased from CEVA.")
    elif estado == "Quoting" and c.get("option_jenny") == "To be Defined":
        partes.append("Solution to be defined by Apple.")
    elif c.get("option_jenny") == "Refund" and estado == "Waiting Customer Confirmation" and not c.get("aprobacion_cliente"):
        partes.append("Refund option; no part required, pending closure with the customer.")
    if estado != "Dispatched" and nueva and c.get("eta_anterior") and c["eta_anterior"][:10] != nueva[:10]:
        causa = CAUSAS_ETA.get(c.get("eta_causa"))                # una fecha que se adelanta no es un atraso: va sin causa
        partes.append(f"Ingram ETA moved from {_md(c['eta_anterior'])} to {_md(nueva)}" + (f": {causa[1]}." if causa else "."))
    codigos = {a["code"] for a in c["alerts"]}
    guias = ", ".join(c.get("tracking_list") or [])
    if "GUIA_NO_KGB" in codigos:
        partes.append(f"Tracking {guias} not visible in KGB as of {_md(ctx.kgb_date)}.")
    if "GUIA_RETRASADA" in codigos and c.get("kgb_evento"):
        partes.append(f"Tracking {guias} shows in KGB with delay ({c['kgb_evento']}).")
    if "FUERA_SLA_APPLE" in codigos:
        partes.append(f"Apple flags tracking {guias} outside its SLA (EDD does not pass the ETA).")
    if "COLOR_NO_COINCIDE" in codigos:
        partes.append(f"Replacement {c.get('sku_reemplazo')} does not match customer device color; pending ACM/Apple validation.")
    return " ".join(partes) or None


def bandera(valor, pendiente_definir: bool) -> str:
    """Misma regla de las fórmulas Y y AF de la plantilla (más de 25 días rojo, más de 20 amarillo)."""
    if pendiente_definir or (valor is not None and valor > 25):
        return BANDERA["rojo"]
    return BANDERA["amarillo"] if valor is not None and valor > 20 else BANDERA["verde"]


# ---------------------------------------------------------------- filas
def fila(c, ctx, td, horizonte, interno=True) -> dict:
    creado, eta = d(c.get("created_on")), d(c.get("eta_jenny"))
    estado = estado_ingram(c)
    nueva = c["finalizado"][:10] if c.get("finalizado") else _fecha_tienda(c, ctx, td, horizonte)[0]
    aging = (eta - creado).days if eta and creado else None
    diff = (d(nueva) - eta).days if nueva and eta else None
    aging_ingram = (d(nueva) - creado).days if nueva and creado else None
    definir = c.get("option_jenny") == "To be Defined"
    soldto = c.get("soldto_apple") or next((x.strip() for x in ctx.settings.get("kgb_cust_ids", "").split(",") if x.strip()), None)
    motivo = c.get("motivo")
    f = {
        "Soldto": soldto, "Notifctn": c.get("notifctn"), "Line_item": c.get("line_item"), "Key_Notif": c["key_notif"],
        "Assembly": c.get("assembly"), "Description_Assembly": c.get("description"), "Created_on": c.get("created_on"),
        "PO_Number": c.get("po_number"), "Ship_to": c.get("ship_to"), "List_Name": c.get("list_name"), "Country": "Colombia",
        "Material_desc": c.get("material_desc"), "Serial_No": c.get("serial_no"), "Warranty_coverage": c.get("warranty"),
        "Report_date": c.get("report_date"), "Product Family": c.get("product_family"), "Age": c.get("edad"),
        "Repair Strategy": c.get("repair_strategy"), "Product Description": c.get("product_description"),
        "Option": c.get("option_jenny"), "Initial ETA Resolution": c.get("eta_jenny"), "Comments": c.get("comments_jenny"),
        "Aging": aging, "Notes": c.get("notes_jenny"),
        "FLAG Resolution (Initial)": bandera(aging, definir), "Ingram Status": estado, "New ETA Ingram": nueva,
        "Diff ETA (Days)": diff, "ETA Delay Reason": razon_retraso(c, estado, nueva, c.get("eta_jenny")),
        "Missed Reason": razon_perdida(c), "Aging Repair (Ingram)": aging_ingram,
        "FLAG Resolution (Ingram)": BANDERA["pendiente"] if not nueva else bandera(aging_ingram, definir),
        "Last Updated": ctx.today.isoformat(), "Observations / Action Plan": observaciones(c, ctx, estado, nueva, c.get("eta_jenny")),
        # No son columnas: alimentan la participación por motivo y los avisos
        "Reason": _categoria(motivo), "Reason detail": motivo,
    }
    if not interno:
        for k in INTERNAS:
            f[k] = None
        f["Reason detail"] = None
    return f


def casos_abiertos(conn, ctx, keys=None, ship_tos=None) -> list:
    """Líneas que siguen en el archivo de Apple (incluye las ya despachadas que Apple aún no cierra), con su filtro."""
    casos = [c for c in contexto.load_cases(conn, ctx)
             if c["pendiente"] or (c.get("finalizado") and c.get("source_status") != "cerrado")]
    if keys is not None:
        pedidas = set(keys)
        casos = [c for c in casos if c["key_notif"] in pedidas]
    if ship_tos is not None:
        casos = [c for c in casos if c.get("ship_to") in set(ship_tos)]
    casos.sort(key=lambda c: (c.get("created_on") or "", c["key_notif"]))
    return casos


def filas_y_avisos(conn, ctx, keys=None) -> tuple:
    """(filas, advertencias) del reporte a Apple. El reparto de stock y tránsito se hace con todas las líneas abiertas; si se
    piden unas `keys`, se filtran al final: lo que sale de una línea no depende de cuáles se descarguen."""
    from . import reporte_apple
    td, horizonte = parametros_tienda(ctx)
    casos = casos_abiertos(conn, ctx)
    todas = [fila(c, ctx, td, horizonte) for c in casos]
    _, avisos = reporte_apple.aplicar(conn, ctx, casos, todas)
    if keys is not None:
        pedidas = set(keys)
        todas = [f for f in todas if f["Key_Notif"] in pedidas]
    return todas, avisos


def filas(conn, ctx, keys=None, ship_tos=None, interno=True) -> list:
    if interno and ship_tos is None:
        return filas_y_avisos(conn, ctx, keys)[0]
    td, horizonte = parametros_tienda(ctx)
    return [fila(c, ctx, td, horizonte, interno) for c in casos_abiertos(conn, ctx, keys, ship_tos)]


# ---------------------------------------------------------------- Excel
def _celda(v, tipo):
    if tipo == "num":
        try:
            n = float(v)
            return int(n) if n.is_integer() else n
        except (TypeError, ValueError):
            return _valor(v, "texto")
    return _valor(v, tipo)


def _formulas(r: int) -> dict:
    inicial, opcion, aging, eta, nueva, creado = (_letra(t) for t in (
        "Initial ETA Resolution", "Option", "Aging", "Initial ETA Resolution", "New ETA Ingram", "Created_on"))
    aging_ingram = _letra("Aging Repair (Ingram)")
    return {
        "FLAG Resolution (Initial)": f'=IF({opcion}{r}="To be Defined","🔴",IF({aging}{r}>25,"🔴",IF({aging}{r}>20,"🟡","🟢")))',
        "Diff ETA (Days)": f'=IF(OR({nueva}{r}="",{eta}{r}=""),"",{nueva}{r}-{inicial}{r})',
        "Aging Repair (Ingram)": f'=IF({nueva}{r}="","",{nueva}{r}-{creado}{r})',
        "FLAG Resolution (Ingram)": (f'=IF({nueva}{r}="","⚪",IF({opcion}{r}="To be Defined","🔴",'
                                     f'IF({aging_ingram}{r}>25,"🔴",IF({aging_ingram}{r}>20,"🟡","🟢"))))'),
    }


def hoja_backlog(ws, rows: list):
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    color = {"apple": NAVY, "calc": SLATE, "ingram": TEAL}
    ws.append(TITULOS)
    for n, (_, _, ancho, grupo) in enumerate(COLUMNAS, start=1):
        cab = ws.cell(row=1, column=n)
        cab.font, cab.fill = Font(name="Calibri", size=10, bold=True, color="FFFFFF"), PatternFill("solid", fgColor=color[grupo])
        cab.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(n)].width = ancho
    ws.row_dimensions[1].height = 34
    borde = Border(*(Side(style="thin", color="D0D7DE"),) * 4)
    for i, f in enumerate(rows, start=2):
        formulas = _formulas(i)
        for n, (titulo, tipo, _, _) in enumerate(COLUMNAS, start=1):
            cell = ws.cell(row=i, column=n, value=formulas.get(titulo) or _celda(f.get(titulo), tipo))
            cell.font, cell.border = Font(name="Calibri", size=10), borde
            largo = titulo in ("Description_Assembly", "Comments", "Observations / Action Plan", "List_Name", "Product Description", "Material_desc")
            cell.alignment = Alignment(horizontal="left" if largo else "center", vertical="center")
            if tipo == "fecha":
                cell.number_format = "mm/dd/yy"
            elif titulo in ("Diff ETA (Days)", "Aging Repair (Ingram)", "Soldto", "Notifctn", "Line_item", "PO_Number", "Ship_to", "Age", "Aging"):
                cell.number_format = "0"
    ultima = max(len(rows) + 1, 2)
    ws.freeze_panes = "E2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNAS))}{ultima}"
    rojo, ambar, verde = (Font(color=c, bold=True) for c in ("991B1B", "92400E", "166534"))
    for titulo in ("Aging", "Aging Repair (Ingram)"):
        col = _letra(titulo)
        ws.conditional_formatting.add(f"{col}2:{col}{ultima}", CellIsRule(operator="greaterThan", formula=["25"], font=rojo))
        ws.conditional_formatting.add(f"{col}2:{col}{ultima}", CellIsRule(operator="between", formula=["21", "25"], font=ambar))
    dif = _letra("Diff ETA (Days)")
    ws.conditional_formatting.add(f"{dif}2:{dif}{ultima}", CellIsRule(operator="greaterThan", formula=["0"], font=rojo))
    ws.conditional_formatting.add(f"{dif}2:{dif}{ultima}", CellIsRule(operator="lessThanOrEqual", formula=["0"], font=verde))
    for titulo, lista in (("Ingram Status", ESTADOS), ("ETA Delay Reason", RAZONES_RETRASO), ("Missed Reason", RAZONES_PERDIDA)):
        col = _letra(titulo)
        dv = DataValidation(type="list", formula1='"' + ",".join(lista) + '"', allow_blank=True)
        dv.add(f"{col}2:{col}1000")
        ws.add_data_validation(dv)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def _hoja_resumen(ws, rows: list):
    """Resumen con fórmulas sobre la hoja Backlog (se recalcula solo al editar), como el de la plantilla."""
    from collections import Counter
    from openpyxl.styles import Alignment, Font, PatternFill

    ultima = max(len(rows) + 1, 2)
    rng = lambda t: f"Backlog!${_letra(t)}$2:${_letra(t)}${ultima}"
    flag, opcion, familia = rng("FLAG Resolution (Initial)"), rng("Option"), rng("Product Family")
    fill = lambda c: PatternFill("solid", fgColor=c)
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 3
    for col, ancho in zip("BCDEFGHI", (36, 28, 18, 18, 36, 18, 17, 17)):
        ws.column_dimensions[col].width = ancho
    ws["B2"], ws["B3"] = "KGB Parts Backlog — Ingram Update Template", "Daily Backlog Tracking & Distributor ETA Alignment | Apple Care Field Services (ALAC)"
    for rango, tam, negrita, texto in (("B2:I2", 18, True, "FFFFFF"), ("B3:I3", 10, False, "E2E8F0")):
        ws.merge_cells(rango)
        celda = ws[rango.split(":")[0]]
        celda.font, celda.fill = Font(name="Calibri", size=tam, bold=negrita, color=texto), fill(NAVY)
        celda.alignment = Alignment(vertical="center", indent=1)
    ws.row_dimensions[2].height = 30
    ws["B5"] = "Executive Backlog Snapshot (Live from Backlog Tab)"
    ws["B5"].font = Font(name="Calibri", size=12, bold=True, color=NAVY)
    tarjetas = [("Total Open Lines", NAVY, f'=COUNTA({rng("Key_Notif")})', "0"),
                ("Initial Critical (🔴)", "991B1B", f'=COUNTIF({flag},"🔴")', "0"),
                ("Initial Warning (🟡)", "92400E", f'=COUNTIF({flag},"🟡")', "0"),
                ("Initial On Track (🟢)", "166534", f'=COUNTIF({flag},"🟢")', "0"),
                ("Ingram ETA Provided", TEAL, f'=COUNT({rng("New ETA Ingram")})', "0"),
                ("Pending Ingram ETA (⚪)", SLATE, f'=COUNTIF({rng("FLAG Resolution (Ingram)")},"⚪")', "0"),
                ("Avg Initial Aging (Days)", NAVY, f'=IFERROR(AVERAGE({rng("Aging")}),0)', "0.0"),
                ("% Cases w/ Higher ETA", "991B1B",
                 f'=IFERROR(COUNTIF({rng("Diff ETA (Days)")},">0")/COUNT({rng("New ETA Ingram")}),0)', "0.0%")]
    for col, (titulo, color, formula, fmt) in zip("BCDEFGHI", tarjetas):
        a, b = ws[f"{col}6"], ws[f"{col}7"]
        a.value, a.font, a.fill = titulo, Font(name="Calibri", size=9, bold=True, color="FFFFFF"), fill(color)
        a.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        b.value, b.number_format = formula, fmt
        b.font, b.fill, b.alignment = Font(name="Calibri", size=16, bold=True, color=color), fill("F8FAFC"), Alignment(horizontal="center")
    ws.row_dimensions[6].height = 26
    ws.row_dimensions[7].height = 28
    familias = ["iphone", "accessories", "macbook", "macbookpro", "applewatch", "ipad", "beats", "imac", "appletv"]
    familias += [k for k, _ in Counter((f.get("Product Family") or "").lower() for f in rows).most_common() if k and k not in familias]
    opciones = ["In Transit", "Miami", "OH", "FG", "To be Defined", "WUR", "Substitute Upgrade or/and Color change", "Refund"]
    opciones += [k for k, _ in Counter(f.get("Option") or "" for f in rows).most_common() if k and k not in opciones]
    for celda, texto, color in (("B9", "Breakdown by Product Family", NAVY), ("F9", "Breakdown by Option", NAVY)):
        ws[celda] = texto
        ws[celda].font = Font(name="Calibri", size=11, bold=True, color=color)
    for col, texto in zip("BCDEFGH", ("Product Family", "Total", "🔴 Critical", "🟡 Warning", "Option", "Total", "🔴 Critical")):
        ws[f"{col}10"] = texto
        ws[f"{col}10"].font, ws[f"{col}10"].fill = Font(name="Calibri", size=10, bold=True, color="FFFFFF"), fill(NAVY)
    for i, nombre in enumerate(familias, start=11):
        ws[f"B{i}"] = nombre
        ws[f"C{i}"] = f"=COUNTIF({familia},B{i})"
        ws[f"D{i}"] = f'=COUNTIFS({familia},B{i},{flag},"🔴")'
        ws[f"E{i}"] = f'=COUNTIFS({familia},B{i},{flag},"🟡")'
    for i, nombre in enumerate(opciones, start=11):
        ws[f"F{i}"] = nombre
        ws[f"G{i}"] = f"=COUNTIF({opcion},F{i})"
        ws[f"H{i}"] = f'=COUNTIFS({opcion},F{i},{flag},"🔴")'
    fin = 11 + max(len(familias), len(opciones))
    for fila_n in range(11, fin):
        for col in "BCDEFGH":
            ws[f"{col}{fila_n}"].font = Font(name="Calibri", size=10, color="1E293B")
            ws[f"{col}{fila_n}"].fill = fill("FFFFFF" if fila_n % 2 else "F8FAFC")
    base = fin + 1
    ws[f"B{base}"] = "Instructions & Column Color Guide (For Ingram Team)"
    ws[f"B{base}"].font = Font(name="Calibri", size=11, bold=True, color=TEAL)
    guia = [("Column Range", "Section", "Visual Cue", "Instructions"),
            ("Columns A – X", "Apple Daily Data (DO NOT MODIFY)", "Navy Header (#1B365D)",
             "Source data exported daily by Apple. Please do not edit, delete, or reorder these columns."),
            ("Columns Y, AB, AE, AF", "Auto-Calculated Formulas (DO NOT EDIT)", "Slate Header (#475569)",
             "Automatically calculates Initial Flag, ETA Difference (Days), Ingram Repair Aging, and Ingram Flag."),
            ("Columns Z, AA, AC, AD, AG, AH", "Ingram Action Columns (EDIT HERE)", "Teal Header (#0F766E)",
             "Fill in: Z (Ingram Status), AA (New ETA Ingram), AC (ETA Delay Reason), AD (Missed Reason), AG (Last Updated), AH (Observations).")]
    for i, (a, b, c, e) in enumerate(guia, start=base + 1):
        for col, texto in zip("BCDE", (a, b, c, e)):
            ws[f"{col}{i}"] = texto
            ws[f"{col}{i}"].font = Font(name="Calibri", size=10, bold=(i == base + 1 or col == "B"), color="FFFFFF" if i == base + 1 else "1E293B")
            if i == base + 1:
                ws[f"{col}{i}"].fill = fill(TEAL)
        ws.merge_cells(f"E{i}:I{i}")
        ws[f"E{i}"].alignment = Alignment(wrap_text=True, vertical="center")


def excel(rows: list, *, resumen: bool = True) -> bytes:
    """Libro con la hoja «Backlog» y, si se pide, «Summary & Instructions»: las dos hojas de la plantilla de Apple, nada más.
    La participación por motivo es interna y se descarga aparte (`reportes.descargar_participacion`)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    if resumen:
        _hoja_resumen(wb.active, rows)
        wb.active.title = "Summary & Instructions"
        ws = wb.create_sheet("Backlog")
    else:
        ws = wb.active
        ws.title = "Backlog"
    hoja_backlog(ws, rows)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def nombre_archivo(hoy: date, cuenta: str | None = None) -> str:
    import re
    import unicodedata
    base = ""
    if cuenta:
        base = unicodedata.normalize("NFKD", cuenta).encode("ascii", "ignore").decode()   # el encabezado HTTP es ASCII
        base = "_" + (re.sub(r"[^A-Za-z0-9]+", "_", base).strip("_") or "cuenta")
    return f"Backlog_Ingram{base}_{hoy:%Y_%m_%d}.xlsx"


def descargar(conn, user, ctx, keys=None) -> tuple:
    """(contenido, nombre) del Excel interno con todas las líneas abiertas o solo con las `keys` pedidas."""
    from .auditoria import audit
    rows = filas(conn, ctx, keys=keys)
    if keys is not None and not rows:
        from ..domain.errores import ErrorNegocio
        raise ErrorNegocio("Ninguno de los casos pedidos sigue en el backlog.", 404)
    data = excel(rows)
    audit(conn, user, "reporte_ingram", "seleccion" if keys is not None else "todo", {"lineas": len(rows)})
    return data, nombre_archivo(ctx.today)
