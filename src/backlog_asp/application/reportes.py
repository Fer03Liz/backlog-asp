"""Reportes que pide el SOW de Apple (sección 11 y 6.1.7): vista previa y descarga en Excel.

Cada reporte se arma con lo que ya tiene la herramienta (backlog, KGB, Open Orders, BOH de SAP y la gestión de
cada caso). Los que necesitan datos que la herramienta no ve (todas las órdenes recibidas, el WMS, finanzas) se
listan en NO_CUBIERTOS con lo que hace falta para producirlos.

Las columnas que vienen de Apple conservan el nombre del archivo de Apple (Notifctn, Assembly, Ship_to…) para que
Apple las reconozca; el reporte para las tiendas va en español.
"""
import io
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from ..domain.calendario import d, fmt, iso
from ..domain.catalogos import CIERRE_AUTO, CIERRE_MIAMI
from ..domain.errores import ErrorNegocio
from ..domain.partes import APRUEBA_CLIENTE, norm_part
from . import contexto, motivos
from .correos import grupo_tienda, parametros_tienda
from .auditoria import audit

MAX_DIAS = 31          # periodo máximo de los reportes por fecha
MAX_VISTA = 300        # filas que se muestran en la vista previa (el Excel lleva todas)

CATALOGO = [
    {"id": "backlog", "nombre": "Daily Backlog", "clausula": "Sección 11 · 6.1.8", "frecuencia": "Diario",
     "periodo": False, "cobertura": "completo",
     "descripcion": "Cada línea del backlog en la plantilla de Apple «Ingram Update Template»: estado de Ingram, nueva ETA, razón del retraso, motivo y observaciones.",
     "falta": None},
    {"id": "eta_tiendas", "nombre": "Out-of-Stock ETA por tienda", "clausula": "6.1.7", "frecuencia": "Diario",
     "periodo": False, "cobertura": "completo",
     "descripcion": "Lo que cada tienda tiene en backorder, con la ETA de cada parte. Es el mismo contenido del correo diario.",
     "falta": None},
    {"id": "inventario", "nombre": "Daily Inventory", "clausula": "Sección 11 · 10.5", "frecuencia": "Diario",
     "periodo": False, "cobertura": "parcial",
     "descripcion": "Por parte: en mano (BOH de SAP), pedido a Apple sin despachar con orden y PO, y en tránsito con guía y estado.",
     "falta": "El lote y el Stock Type que pide 10.5 no vienen en el BOH."},
    {"id": "faltas", "nombre": "Órdenes no atendidas, con motivo", "clausula": "Sección 11 (Fill Rate y Ship Clean) · 4.5(b)",
     "frecuencia": "Diario", "periodo": True, "cobertura": "parcial",
     "descripcion": "Órdenes que entraron al backlog en el periodo (día en que aparecen por primera vez en el archivo de Apple), con el motivo de la falla en las categorías del SOW.",
     "falta": "Es el detalle de las fallas. El % de Fill Rate y de Ship Clean necesita el total de órdenes recibidas y despachadas (SAP / WMS)."},
    {"id": "despachos", "nombre": "Despachos del backlog con sustituciones", "clausula": "Sección 11 (Pick/Pack/Ship) · 6.1.8",
     "frecuencia": "Diario", "periodo": True, "cobertura": "parcial",
     "descripcion": "Líneas del backlog despachadas en el periodo, con la parte enviada y si fue sustituto oficial o reemplazo.",
     "falta": "Solo lo que pasó por el backlog. El Pick/Pack/Ship completo (todas las órdenes, serial del KGB, hora y guía) sale del WMS."},
]
NO_CUBIERTOS = [
    {"nombre": "Fill Rate (%)", "clausula": "Exhibit B · Sección 11", "frecuencia": "Diario",
     "necesita": "Órdenes de partes recibidas en el día (B) y cuántas tenían inventario disponible (A). Sale de SAP; "
                 "la herramienta aporta el detalle de las fallas con su motivo."},
    {"nombre": "Ship Clean (%)", "clausula": "Exhibit B · 4.4(c)", "frecuencia": "Diario",
     "necesita": "Partes despachadas en el día contra partes disponibles, marcadas como despachadas en el sistema de Apple, "
                 "y las órdenes retenidas por crédito. Sale del WMS y de cartera."},
    {"nombre": "Pick/Pack/Ship y Daily Parts Shipped", "clausula": "4.5(b) · 7.2(e) · Sección 11", "frecuencia": "Diario",
     "necesita": "Cada parte despachada con serial del KGB, fecha y hora, guía y documento. Sale del WMS; "
                 "la herramienta aporta las sustituciones y el motivo de cada orden no atendida."},
    {"nombre": "Receiving / Put-away", "clausula": "Sección 11 · 6.1.10", "frecuencia": "Diario",
     "necesita": "Recepciones de Apple por parte y cantidad, con novedades de conteo o daño. Sale del WMS."},
    {"nombre": "Account credit status", "clausula": "Sección 11 · 4.3(b)", "frecuencia": "Semanal (4.3(b) dice mensual)",
     "necesita": "Estado de crédito y cartera de cada tienda. Sale de cartera / finanzas."},
    {"nombre": "Reportes de reparación (Daily Operational, Weekly Activity, CSA-Aging)", "clausula": "Exhibit 8.1",
     "frecuencia": "Diario / semanal", "necesita": "Datos del Repair Center. Apple entrega las plantillas."},
    {"nombre": "Business Process Improvement", "clausula": "Sección 11", "frecuencia": "Trimestral",
     "necesita": "Presentación de la cuenta; no es un reporte de datos."},
]

# Categorías de falla del SOW 4.5(b): no se pidió, está en backorder o llegó después del corte. Más crédito (4.4(c)).
CATEGORIA_SOW = {
    "Demand_Increased / TSL < Demand": "Back order",
    "Demand_Increased / TSL=0": "Not ordered (no TSL)",
    "Logistics / Apple transportation": "Back order",
    "Logistics / DC Apple": "Back order",
    "No inventory / No inventory": "Back order",
    "Systems / Parts substitution": "Back order",
    "Systems / Shipment pending": "Back order",
}
TIPO_FECHA = {"Recibido": "in stock", "En inventario": "in stock", "Inventario propio": "in stock",
              "KGB (guía)": "in transit"}
SITUACION = {"confirmar": "Confirmar con su cliente (reemplazo aprobado por Apple)", "fecha": "Por despachar",
             "arribo": "En tránsito a Colombia", "gestion": "En gestión"}


def _categoria(motivo):
    return CATEGORIA_SOW.get(motivo or "", "Unclassified")


def _fuentes(conn) -> dict:
    return {r["kind"]: r["m"] for r in conn.execute("SELECT kind, MAX(file_date) m FROM loads GROUP BY kind")}


def periodo_defecto(ctx) -> tuple:
    """Los reportes diarios son de la actividad del día hábil anterior (definición D de la sección 11)."""
    dia = ctx.cal.prev_business_before(ctx.today)
    return dia.isoformat(), dia.isoformat()


def _fecha_tienda(c, ctx, td, horizonte) -> tuple:
    """(ETA Ingram, tipo): la misma del correo diario y de la pantalla (application/eta.py)."""
    return c.get("eta_ingram"), c.get("eta_tipo")


def _vieja(ctx, fecha_iso) -> bool:
    """El archivo es de antes del día hábil anterior."""
    return not fecha_iso or d(fecha_iso) < ctx.cal.prev_business_before(ctx.today)


def _aviso_fuente(ctx, fuentes, kind, nombre, out):
    f = fuentes.get(kind)
    if not f:
        out.append(f"No hay {nombre} cargado.")
    elif _vieja(ctx, f):
        out.append(f"El {nombre} cargado es del {f}: cargue el del día antes de enviar.")


def _avisos_transito(ctx, casos, out):
    def cuantos(codigo):
        return sum(c["pendiente"] and any(a["code"] == codigo and a["level"] == "rojo" for a in c["alerts"]) for c in casos)

    if n := cuantos("CAMBIAR_SOLUCION"):
        out.append(f"{n} casos en tránsito superan los {ctx.dias_cambio} días hábiles: ajustar a otra solución.")
    cierre = ctx.recepcion_hasta
    if not cierre or ctx.today.year != cierre.year:
        return
    if n := cuantos("LLEGA_TRAS_CIERRE"):
        out.append(f"{n} casos en tránsito llegan después del {fmt(cierre)}, último día de recepción.")
    # Todo el KGB, tenga o no caso de backlog: la reposición de stock tampoco se puede recibir
    guias, unidades = {}, 0
    for tracking, filas in ctx.kgb_by_trk.items():
        tarde = [r for r in filas if r["edd"] and d(r["edd"]) > cierre]
        if tarde and tracking not in ctx.arrivals:
            guias[tracking] = min(r["edd"] for r in tarde)
            unidades += sum(r["qty"] or 0 for r in tarde)
    if guias:
        lista = ", ".join(f"{g} ({fmt(d(f))})" for g, f in sorted(guias.items(), key=lambda x: (x[1], x[0]))[:15])
        out.append(f"KGB: {len(guias)} guías ({unidades:g} unid.) llegan después del {fmt(cierre)}: {lista}"
                   + (" y más." if len(guias) > 15 else "."))


# ---------------------------------------------------------------- reportes
def _backlog(conn, ctx, fuentes, desde, hasta):
    """Daily Backlog en la plantilla «Ingram Update Template» de Apple (34 columnas, application/reporte_ingram.py)."""
    from . import reporte_ingram
    cols = [(t, tipo) for t, tipo, _, _ in reporte_ingram.COLUMNAS]
    filas, del_reporte = reporte_ingram.filas_y_avisos(conn, ctx)
    sin_motivo, sugeridos, sin_eta, miss, sin_equivalente = 0, 0, 0, 0, 0
    td, horizonte = parametros_tienda(ctx)
    casos = contexto.load_cases(conn, ctx)
    for c in casos:
        if not c["pendiente"]:
            continue
        sin_eta += _fecha_tienda(c, ctx, td, horizonte)[1] == "sin_eta"
        if not c.get("motivo"):
            sin_motivo += 1
            sugeridos += bool(c.get("motivo_sugerido"))
            miss += c["posible_miss"]
        elif not reporte_ingram.razon_perdida(c):
            sin_equivalente += 1
    avisos = []
    _aviso_fuente(ctx, fuentes, "backlog", "backlog", avisos)
    hoy = ctx.today.isoformat()
    if viejos := [f"{n} ({fmt(d(fuentes[k])) if fuentes.get(k) else 'sin cargar'})" for k, n in
                  (("backlog", "backlog"), ("inventario", "inventario"), ("openorders", "Open Orders"), ("kgb", "KGB"),
                   ("ceva", "ONHAND CEVA"), ("zros", "ZROS"), ("seguimiento", "seguimiento")) if (fuentes.get(k) or "")[:10] < hoy]:
        avisos.append(f"Archivos que no son de hoy: {', '.join(viejos)}.")
    if cambiaron := sum(c["pendiente"] and c.get("eta_cambio_at") == hoy for c in casos):
        avisos.append(f"{cambiaron} líneas cambiaron hoy de ETA Ingram: revise la causa (filtro Alertas → «ETA cambió»).")
    avisos += del_reporte
    if sin_motivo := sum(1 for f in filas if not f["Missed Reason"]):
        avisos.append(f"{sin_motivo} líneas sin motivo (la columna Missed Reason sale en blanco)"
                      + (f"; {sugeridos} tienen un motivo sugerido por confirmar." if sugeridos else "."))
    if sin_equivalente:
        avisos.append(f"{sin_equivalente} líneas con un motivo que no tiene equivalente en la lista de Apple (Missed Reason en blanco).")
    if esperan := motivos.sin_evaluar(conn, ctx, casos):
        avisos.append(esperan)
    if miss:
        avisos.append(f"{miss} posibles Miss por revisar (filtro Motivo → «Posible Miss por revisar»).")
    _avisos_transito(ctx, casos, avisos)
    if sin_eta:
        avisos.append(f"{sin_eta} líneas sin ETA vigente de Apple (no tienen o ya pasó): New ETA Ingram es "
                      "estimada según la solución.")
    avisos.append("Ingram Status, ETA Delay Reason, Missed Reason y Observations se arman con lo que sabe la herramienta: revíselas "
                  "en el Excel antes de enviarlo a Apple.")
    return cols, filas, avisos


def _eta_tiendas(conn, ctx, fuentes, desde, hasta):
    cols = [("Ship-to", "texto"), ("Tienda", "texto"), ("Correo", "texto"), ("Notificación", "texto"), ("Línea", "num"),
            ("Parte", "texto"), ("Descripción", "texto"), ("Creado", "fecha"), ("Situación", "texto"),
            ("Fecha", "fecha"), ("Tipo de fecha", "texto"), ("Reemplazo", "texto")]
    filas, sin_correo = [], set()
    td, horizonte = parametros_tienda(ctx)
    for c in contexto.load_cases(conn, ctx):
        if not c["pendiente"]:
            continue
        situacion = SITUACION[grupo_tienda(c, ctx, td, horizonte)]
        fecha, tipo = _fecha_tienda(c, ctx, td, horizonte)
        tipo = {"despacho": "Despacho estimado", "comprometida": "Despacho estimado", "apple": "ETA estimada (ETA de Apple + plazo)",
                "transito": "ETA estimada (llegada de la guía o de la compra)",
                "sin_eta": "ETA estimada (sin ETA vigente de Apple)"}[tipo]
        info = ctx.shipto.get(c.get("ship_to")) or {}
        if not info.get("email"):
            sin_correo.add(c.get("ship_to"))
        filas.append({"Ship-to": c.get("ship_to"), "Tienda": (c.get("list_name") or "").strip() or None,
                      "Correo": info.get("email"), "Notificación": c.get("notifctn"), "Línea": c.get("line_item"),
                      "Parte": c.get("assembly"), "Descripción": c.get("description"), "Creado": c.get("created_on"),
                      "Situación": situacion, "Fecha": fecha, "Tipo de fecha": tipo, "Reemplazo": c.get("sku_reemplazo")})
    filas.sort(key=lambda r: (r["Tienda"] or "", r["Notificación"] or "", r["Línea"] or 0))
    avisos = []
    _aviso_fuente(ctx, fuentes, "backlog", "backlog", avisos)
    if sin_correo:
        avisos.append(f"{len(sin_correo)} tiendas sin correo en el archivo de tiendas: no recibirían su reporte.")
    return cols, filas, avisos


def _inventario(conn, ctx, fuentes, desde, hasta):
    cols = [("Part", "texto"), ("Description", "texto"), ("On hand (SAP BOH)", "num"),
            ("On order from Apple (not shipped)", "num"), ("Apple sales orders", "texto"), ("PO numbers", "texto"),
            ("Order status", "texto"), ("In transit", "num"), ("Tracking numbers", "texto"), ("Shipment status", "texto"),
            ("Earliest EDD", "fecha"), ("Shipped by Apple, not picked up", "num")]
    p = defaultdict(lambda: {"desc": None, "oh": 0.0, "oo": 0.0, "ordenes": set(), "po": set(), "estado_oo": set(),
                             "tr": 0.0, "guias": set(), "eventos": set(), "edd": None, "np": 0.0, "parte": None})
    inv, oo, kgb = conn.select_many([
        ("SELECT part, part_norm, cantidad, descripcion FROM inventario", ()),
        ("SELECT sales_ord, cust_po, part, part_norm, description, remaining_qty, status FROM open_orders", ()),
        ("SELECT tracking, prod_id, prod_norm, prod_desc, status, current_event, edd, qty FROM kgb", ()),
    ])
    for r in inv:
        x = p[r["part_norm"]]
        x["parte"], x["desc"] = x["parte"] or r["part"], x["desc"] or r["descripcion"]
        x["oh"] += r["cantidad"] or 0
    for r in oo:
        if not (r["remaining_qty"] or 0) > 0:
            continue
        x = p[r["part_norm"]]
        x["parte"], x["desc"] = x["parte"] or r["part"], x["desc"] or r["description"]
        x["oo"] += r["remaining_qty"]
        x["ordenes"].add(r["sales_ord"])
        if r["cust_po"]:
            x["po"].add(r["cust_po"])
        if r["status"]:
            x["estado_oo"].add(r["status"].strip())
    for r in kgb:
        st = (r["status"] or "").strip().lower()
        if st not in ("in transit", "ship no pickup"):
            continue                         # «Ship Backlog»: Apple aún no despacha; ya está en Open Orders
        x = p[r["prod_norm"]]
        x["parte"], x["desc"] = x["parte"] or r["prod_id"], x["desc"] or r["prod_desc"]
        if st == "ship no pickup":
            x["np"] += r["qty"] or 0
            continue
        x["tr"] += r["qty"] or 0
        if r["tracking"]:
            x["guias"].add(r["tracking"])
        if r["current_event"]:
            x["eventos"].add(r["current_event"])
        if r["edd"] and (x["edd"] is None or r["edd"] < x["edd"]):
            x["edd"] = r["edd"]
    junta = lambda s: ", ".join(sorted(s)) or None
    filas = [{"Part": x["parte"] or n, "Description": x["desc"], "On hand (SAP BOH)": x["oh"],
              "On order from Apple (not shipped)": x["oo"], "Apple sales orders": junta(x["ordenes"]),
              "PO numbers": junta(x["po"]), "Order status": junta(x["estado_oo"]), "In transit": x["tr"],
              "Tracking numbers": junta(x["guias"]), "Shipment status": junta(x["eventos"]),
              "Earliest EDD": x["edd"], "Shipped by Apple, not picked up": x["np"]}
             for n, x in p.items() if n and (x["oh"] or x["oo"] or x["tr"] or x["np"])]
    filas.sort(key=lambda r: r["Part"])
    avisos = []
    _aviso_fuente(ctx, fuentes, "inventario", "BOH de SAP (inventario)", avisos)
    _aviso_fuente(ctx, fuentes, "openorders", "Open Orders", avisos)
    _aviso_fuente(ctx, fuentes, "kgb", "KGB", avisos)
    avisos.append("Sin lote ni Stock Type (10.5): el BOH de SAP no los trae.")
    return cols, filas, avisos


def _casos_periodo(conn, ctx, desde, hasta, campo):
    dias = (ctx.today - d(desde)).days + 5
    return [c for c in contexto.load_cases(conn, ctx, include_closed=True, closed_days=max(dias, 45))
            if c.get(campo) and desde <= c[campo][:10] <= hasta]


def _faltas(conn, ctx, fuentes, desde, hasta):
    cols = [("Backlog entry date", "fecha"), ("Entry date note", "texto"), ("Order date", "fecha"), ("Key_Notif", "texto"),
            ("Notifctn", "texto"), ("Line_item", "num"),
            ("Ship_to", "texto"), ("List_Name", "texto"), ("Assembly", "texto"), ("Description_Assembly", "texto"),
            ("Warranty_coverage", "texto"), ("Miss reason", "texto"), ("Reason detail", "texto"),
            ("Apple option", "texto"), ("Apple ETA", "fecha"), ("Status", "texto"), ("Shipped on", "fecha")]
    filas, sin, iniciales = [], 0, 0
    # El archivo de Apple es acumulativo: el día de una falta es el primer día en que la orden aparece en el backlog
    for c in _casos_periodo(conn, ctx, desde, hasta, "first_seen"):
        sin += not c.get("motivo")
        iniciales += c["ingreso_inicial"]
        filas.append({"Backlog entry date": c["first_seen"][:10],
                      "Entry date note": "Initial load: entered on or before this date" if c["ingreso_inicial"] else None,
                      "Order date": (c.get("created_on") or "")[:10] or None, "Key_Notif": c["key_notif"], "Notifctn": c.get("notifctn"),
                      "Line_item": c.get("line_item"), "Ship_to": c.get("ship_to"), "List_Name": c.get("list_name"),
                      "Assembly": c.get("assembly"), "Description_Assembly": c.get("description"),
                      "Warranty_coverage": c.get("warranty"), "Miss reason": _categoria(c.get("motivo")),
                      "Reason detail": c.get("motivo"), "Apple option": c.get("option_jenny"),
                      "Apple ETA": c.get("eta_first") or c.get("eta_jenny"),
                      "Status": "Shipped" if c.get("finalizado") else ("Closed" if c["source_status"] == "cerrado" else "Open"),
                      "Shipped on": c.get("finalizado")})
    filas.sort(key=lambda r: (r["Backlog entry date"], r["Key_Notif"]))
    avisos = []
    _aviso_fuente(ctx, fuentes, "backlog", "backlog", avisos)
    if iniciales:
        avisos.append(f"{iniciales} órdenes venían en el primer archivo cargado ({fmt(d(ctx.backlog_primera))}): su día de ingreso real "
                      "es anterior y quedan con esa fecha (nota «Initial load»).")
    if sin:
        avisos.append(f"{sin} órdenes sin motivo (salen como «Unclassified»): clasifíquelas antes de enviar.")
    avisos.append("«Llegó después del corte» (4.5(b)) aún no se registra: la herramienta no guarda la hora de la orden.")
    return cols, filas, avisos


def _despachos(conn, ctx, fuentes, desde, hasta):
    cols = [("Ship date", "fecha"), ("Key_Notif", "texto"), ("Notifctn", "texto"), ("Line_item", "num"),
            ("Ship_to", "texto"), ("List_Name", "texto"), ("Ordered part", "texto"), ("Shipped part", "texto"),
            ("Substitution type", "texto"), ("ACM approval", "texto"), ("Customer confirmation", "texto"),
            ("Order date", "fecha"), ("Days to ship", "num"), ("Shipping note", "texto")]
    filas, con_sust = [], 0
    de_miami = sin_registro = 0
    for c in _casos_periodo(conn, ctx, desde, hasta, "finalizado"):
        if c.get("finalizado_por") == CIERRE_MIAMI:        # los despachó Miami, no Ingram
            de_miami += 1
            continue
        automatico = c.get("finalizado_por") == CIERRE_AUTO
        sin_registro += automatico
        prop, sku = c.get("propuesta"), c.get("sku_reemplazo")
        enviada = sku if sku else c.get("assembly")
        if prop in APRUEBA_CLIENTE:
            tipo = prop
        elif sku and norm_part(sku) in {norm_part(x) for x in c.get("sustitutos_oficiales") or []}:
            tipo = "Official substitute"
        elif prop == "Sustituto" or (sku and norm_part(sku) != norm_part(c.get("assembly"))):
            tipo = "Substitute"
        else:
            tipo = "Same part"
        con_sust += tipo != "Same part"
        creado = d(c.get("created_on"))
        filas.append({"Ship date": c["finalizado"][:10], "Key_Notif": c["key_notif"], "Notifctn": c.get("notifctn"),
                      "Line_item": c.get("line_item"), "Ship_to": c.get("ship_to"), "List_Name": c.get("list_name"),
                      "Ordered part": c.get("assembly"), "Shipped part": enviada, "Substitution type": tipo,
                      "ACM approval": c.get("aprobacion_kam") if prop in APRUEBA_CLIENTE else None,
                      "Customer confirmation": c.get("confirmacion_cliente") or None,
                      "Order date": iso(creado), "Days to ship": (d(c["finalizado"]) - creado).days if creado else None,
                      "Shipping note": c.get("novedad_despacho") or ("Left the backlog; ship date not recorded by Ingram" if automatico else None)})
    filas.sort(key=lambda r: (r["Ship date"], r["Key_Notif"]))
    avisos = []
    if sin_registro:
        avisos.append(f"{sin_registro} despachos los marcó el sistema porque salieron del backlog: la fecha es la del archivo en que ya no "
                      "aparecieron. Compárelos con las entregas de SAP antes de enviar.")
    if de_miami:
        avisos.append(f"{de_miami} casos que despachó Miami no se incluyen.")
    if con_sust:
        avisos.append(f"{con_sust} despachos con sustituto o reemplazo: Apple pide registrarlos (6.1.8).")
    sin_lista = [r for r in filas if r["Substitution type"] == "Substitute"]
    if sin_lista:
        avisos.append(f"{len(sin_lista)} sustitutos que no están en el listado oficial de Apple: revise que estén autorizados.")
    return cols, filas, avisos


ARMADORES = {"backlog": _backlog, "eta_tiendas": _eta_tiendas, "inventario": _inventario,
             "faltas": _faltas, "despachos": _despachos}


def catalogo(ctx) -> dict:
    desde, hasta = periodo_defecto(ctx)
    return {"reportes": CATALOGO, "no_cubiertos": NO_CUBIERTOS, "desde": desde, "hasta": hasta,
            "hoy": ctx.today.isoformat()}


def participacion(filas: list) -> list:
    """Cuántas líneas del backlog tiene cada motivo y qué parte del total son."""
    conteo = Counter((f["Reason"], f["Reason detail"] or "Sin clasificar") for f in filas)
    return [{"Reason": r, "Reason detail": m, "Lines": n, "Share": n / len(filas)}
            for (r, m), n in sorted(conteo.items(), key=lambda x: (-x[1], x[0]))]


def generar(conn, rid: str, desde=None, hasta=None) -> dict:
    meta = next((r for r in CATALOGO if r["id"] == rid), None)
    if not meta:
        raise ErrorNegocio("Reporte no reconocido.", 404)
    ctx = contexto.Context(conn)
    if meta["periodo"]:
        dd, hh = periodo_defecto(ctx)
        desde, hasta = desde or dd, hasta or desde or hh
        if hasta < desde:
            raise ErrorNegocio("La fecha final es anterior a la inicial.", 422)
        if (d(hasta) - d(desde)).days >= MAX_DIAS:
            raise ErrorNegocio(f"El periodo no puede pasar de {MAX_DIAS} días.", 422)
    else:
        desde = hasta = ctx.today.isoformat()
    fuentes = _fuentes(conn)
    cols, filas, avisos = ARMADORES[rid](conn, ctx, fuentes, desde, hasta)
    return {**meta, "desde": desde, "hasta": hasta, "generado": datetime.now().isoformat(timespec="seconds"),
            "resumen": participacion(filas) if rid == "backlog" else None,
            "columnas": [{"titulo": n, "tipo": t} for n, t in cols], "filas": filas, "total": len(filas),
            "advertencias": avisos, "fuentes": fuentes}


def vista_previa(conn, rid, desde=None, hasta=None) -> dict:
    rep = generar(conn, rid, desde, hasta)
    return {**rep, "filas": rep["filas"][:MAX_VISTA], "recortado": rep["total"] > MAX_VISTA}


# ---------------------------------------------------------------- Excel
def _valor(v, tipo):
    if v is None or v == "":
        return None
    if tipo == "fecha":
        try:
            return date.fromisoformat(str(v)[:10])
        except ValueError:
            return str(v)
    if tipo == "num":
        try:
            n = float(v)
            return int(n) if n.is_integer() else n
        except (TypeError, ValueError):
            return v
    s = str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s      # sin fórmulas: un texto no se ejecuta al abrir el Excel


def nombre_archivo(rep) -> str:
    if rep["id"] == "backlog":
        from . import reporte_ingram
        return reporte_ingram.nombre_archivo(date.fromisoformat(rep["hasta"]))
    base = unicodedata.normalize("NFKD", rep["nombre"]).encode("ascii", "ignore").decode()   # el encabezado HTTP es ASCII
    base = re.sub(r"[^A-Za-z0-9-]+", "_", base).strip("_")
    sufijo = rep["desde"] if rep["desde"] == rep["hasta"] else f"{rep['desde']}_a_{rep['hasta']}"
    return f"{base}_{sufijo}.xlsx"


def _hoja_participacion(ws, resumen: list, total: int):
    from openpyxl.styles import Font, PatternFill
    ws.append(["Reason", "Reason detail", "Lines", "Share"])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3A5F")
    for f in resumen:
        ws.append([_valor(f["Reason"], "texto"), _valor(f["Reason detail"], "texto"), f["Lines"], f["Share"]])
    ws.append(["Total", None, total, 1])
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for cell in ws["D"][1:]:
        cell.number_format = "0.0%"
    for letra, ancho in zip("ABCD", (32, 42, 10, 10)):
        ws.column_dimensions[letra].width = ancho


def a_excel(rep: dict, usuario: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = rep["nombre"][:31].replace("/", "-")
    tipos = [c["tipo"] for c in rep["columnas"]]
    titulos = [c["titulo"] for c in rep["columnas"]]
    ws.append(titulos)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3A5F")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for f in rep["filas"]:
        ws.append([_valor(f.get(t), tp) for t, tp in zip(titulos, tipos)])
    for i, (t, tp) in enumerate(zip(titulos, tipos), start=1):
        letra = get_column_letter(i)
        if tp == "fecha":
            for cell in ws[letra][1:]:
                cell.number_format = "yyyy-mm-dd"
        largo = max([len(t)] + [len(str(f.get(t) or "")) for f in rep["filas"][:500]])
        ws.column_dimensions[letra].width = min(max(10, largo + 2), 50)
    ws.freeze_panes = "A2"
    if rep["filas"]:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(titulos))}{len(rep['filas']) + 1}"

    info = wb.create_sheet("Información")
    periodo = rep["desde"] if rep["desde"] == rep["hasta"] else f"{rep['desde']} a {rep['hasta']}"
    filas_info = [("Reporte", rep["nombre"]), ("Cláusula del SOW", rep["clausula"]), ("Frecuencia", rep["frecuencia"]),
                  ("Periodo / corte", periodo), ("Generado", rep["generado"]), ("Generado por", usuario),
                  ("Líneas", rep["total"]), ("Cobertura", rep["cobertura"]), ("Qué falta", rep.get("falta") or "—")]
    filas_info += [(f"Archivo {k}", v) for k, v in sorted(rep["fuentes"].items())]
    filas_info += [("Advertencia", a) for a in rep["advertencias"]]
    for k, v in filas_info:
        info.append([k, _valor(v, "texto")])
    info.column_dimensions["A"].width = 22
    info.column_dimensions["B"].width = 110
    for cell in info["A"]:
        cell.font = Font(bold=True)
    if rep.get("resumen"):
        _hoja_participacion(wb.create_sheet("Participación por motivo"), rep["resumen"], rep["total"])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def descargar(conn, user, rid, desde=None, hasta=None) -> tuple:
    rep = generar(conn, rid, desde, hasta)
    if rid == "backlog":
        from . import reporte_ingram
        data = reporte_ingram.excel(rep["filas"])
    else:
        data = a_excel(rep, user.get("full_name") or user["username"])
    audit(conn, user, "reporte_descarga", rid, {"desde": rep["desde"], "hasta": rep["hasta"], "lineas": rep["total"]})
    return data, nombre_archivo(rep)


def descargar_participacion(conn, user) -> tuple:
    """(contenido, nombre) del Excel interno con el porcentaje de cada motivo del backlog abierto. No va a Apple."""
    from openpyxl import Workbook
    rep = generar(conn, "backlog")
    wb = Workbook()
    wb.active.title = "Participación por motivo"
    _hoja_participacion(wb.active, rep["resumen"], rep["total"])
    buf = io.BytesIO()
    wb.save(buf)
    audit(conn, user, "reporte_descarga", "participacion_motivos", {"lineas": rep["total"]})
    return buf.getvalue(), f"Participacion_por_motivo_{rep['hasta'].replace('-', '_')}.xlsx"
