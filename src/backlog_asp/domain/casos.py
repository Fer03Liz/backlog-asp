"""Reglas de un caso del backlog: cruce con el KGB, fechas, alertas, precio y prioridad.

`ctx` es la foto de datos que arma la capa de aplicación (application/contexto.py): KGB, precios, partes,
llegadas de guías, compras en Miami, inventario asignado y parámetros.
"""
import json
import re
from datetime import timedelta

from .calendario import d, fmt, iso
from .catalogos import FLUJO, NUEVA_SOLUCION
from .seguimiento import solucion_efectiva
from .partes import es_unidad_completa, APRUEBA_CLIENTE, OPTION_SHORT, norm_part, reemplazo_en_aprobacion, solucion_con_aprobacion, leer_equipo, mismo_equipo_otro_color, es_logic_board, color_distinto


def _alert(code, level, text):
    return {"code": code, "level": level, "text": text}


def motivo_reporte(rows) -> str | None:
    """Por qué hay que reportar una guía, o None. Aplica a una guía con EDD cuyo estado en el KGB no es oportuno:
    «Ship No Pickup» (Apple la despachó y nadie la recogió) o fuera del SLA (IN_OUT_SLA_IND). Sin EDD no se reporta."""
    con_edd = [r for r in rows if r["edd"]]
    if any((r["status"] or "").strip().lower() == "ship no pickup" for r in con_edd):
        return "Ship No Pickup"
    if any("out" in (r["sla_ind"] or "").lower() for r in con_edd):
        return "Fuera de SLA"
    return None


def guia_a_reportar(tokens, ctx) -> dict | None:
    """La primera guía del caso que hay que reportar: {guia, destino (Ingram o CEVA), motivo, edd}. La guía viaja con
    cliente Ingram (tabla kgb) o con CEVA Colombia (kgb_ceva); se reporta a quien la lleva."""
    for tk in tokens:
        destino, rows = ("Ingram", ctx.kgb_by_trk.get(tk)) if ctx.kgb_by_trk.get(tk) else ("CEVA", ctx.kgb_ceva_by_trk.get(tk))
        motivo = motivo_reporte(rows or [])
        if motivo:
            return {"guia": tk, "destino": destino, "motivo": motivo,
                    "edd": min(r["edd"] for r in rows if r["edd"])}
    return None


def nivel_de(alerts) -> str:
    levels = {a["level"] for a in alerts}
    return "rojo" if "rojo" in levels else "ambar" if "ambar" in levels else "info" if "info" in levels else "ok"


# ---------------------------------------------------------------- alertas de Miami e inventario
CEVA = "CEVA Colombia"


USA_SUSTITUTO = re.compile(r"\buse\s+(the\s+)?substitute", re.I)      # comentario de Apple: «Use substitute part 661-…»
POSIBLE_MISS, SIN_FALTANTE = "Posible Miss", "Sin faltante"    # resultados de motivo_auto que no son un motivo


def alertas_miami(c, ctx, compra, limite, pnorm, sustituto) -> list:
    """Alertas de las compras de un caso pendiente: Miami (puede convenir cancelarla) o CEVA Colombia."""
    t, cal, out = ctx.today, ctx.cal, []
    opt = c.get("option_jenny") or ""
    if not compra and c.get("propuesta") == CEVA:
        out.append(_alert("CEVA_SIN_COMPRA", "info", "Solución CEVA Colombia sin compra registrada en el tablero."))
    if compra and compra.get("proveedor") == CEVA:
        eta = d(compra.get("eta"))
        if eta and eta < t:
            out.append(_alert("CEVA_ATRASADA", "ambar",
                              f"La compra a CEVA Colombia debía llegar el {fmt(eta)} y no está marcada como recibida."))
        return out
    if compra:
        eta = d(compra.get("eta"))
        grupo = {pnorm} | ({norm_part(sustituto)} if sustituto else set())
        kgb_edd = min((ctx.kgb_by_part[p]["edd"] for p in grupo if p in ctx.kgb_by_part and ctx.kgb_by_part[p]["edd"]), default=None)
        oo_lleg = min((ctx.oo_llegada[p] for p in grupo if p in ctx.oo_llegada), default=None)
        for fuente, f in (("el KGB (con guía)", d(kgb_edd)), ("un pedido en Open Orders", d(oo_lleg))):
            if not f:
                continue
            despacho = max(cal.next_business_after(f), cal.first_business_from(t))
            if limite and despacho <= limite:
                motivo = f"alcanza a despacharse dentro del límite ({fmt(limite)})"
            elif eta and f < eta:
                motivo = f"llega antes que Miami ({fmt(eta)})"
            else:
                continue
            out.append(_alert("MIAMI_EVALUAR", "ambar",
                              f"Apple trae esta parte por {fuente} hacia el {fmt(f)} y {motivo}. "
                              "Evaluar cancelar la compra en Miami si esa unidad no está asignada a otro caso."))
            break
        if eta and eta < t:
            out.append(_alert("MIAMI_ATRASADA", "ambar",
                              f"La compra en Miami debía llegar el {fmt(eta)} y no está marcada como recibida."))
    elif opt == "Miami":
        out.append(_alert("MIAMI_SIN_COMPRA", "info", "Solución Miami sin compra registrada en el tablero."))
    return out


def alertas_inventario(c, ctx, inv) -> list:
    """Alertas de inventario propio para un caso pendiente."""
    if not ctx.inv_fecha:
        return []
    fecha = fmt(d(ctx.inv_fecha))
    opt = c.get("option_jenny") or ""
    if inv and opt != "OH":
        extra = " (con el sustituto oficial)" if inv["via"] == "sustituto" else ""
        return [_alert("INV_DISPONIBLE", "ambar",
                       f"Hay inventario propio de {inv['parte']}{extra} en el archivo del {fecha}: este caso se puede despachar.")]
    if opt == "OH" and not inv and not c.get("fecha_recepcion"):
        return [_alert("INV_OH_SIN_STOCK", "ambar",
                       f"La ACM lo marca OH, pero el inventario del {fecha} no tiene unidades libres de esta parte.")]
    return []


def alertas_transito(c, ctx, llegada, despacho, sust_disp, ceva) -> list:
    """Lo que viene en camino y ya no sirve esperar: el caso envejece demasiado o llega cuando ya no se recibe."""
    out, t, cal = [], ctx.today, ctx.cal
    creado, hasta = d(c.get("created_on")), despacho or t
    edad = cal.business_days_between(creado, hasta)
    if ctx.dias_cambio and edad > ctx.dias_cambio:
        opciones = [f"sustituto {x['parte']} en inventario" for x in sust_disp if x["inventario"]][:2]
        if ceva:
            opciones.append(f"compra de {ceva['parte']} a CEVA Colombia")
        out.append(_alert("CAMBIAR_SOLUCION", "rojo",
                          f"En tránsito: al {fmt(hasta)} tendrá {edad} días hábiles (máximo {ctx.dias_cambio}). "
                          "Ajustar a otra solución" + (f": {'; '.join(opciones)}." if opciones else ".")))
    cierre = ctx.recepcion_hasta
    if cierre and t.year == cierre.year:           # el cierre es de ese año: en enero se vuelve a recibir
        if llegada and llegada > cierre:
            out.append(_alert("LLEGA_TRAS_CIERRE", "rojo",
                              f"Llega el {fmt(llegada)}, después del {fmt(cierre)} (último día de recepción): "
                              "adelantar el envío o ajustar a otra solución."))
        elif not llegada:
            out.append(_alert("LLEGA_TRAS_CIERRE", "ambar",
                              f"En tránsito sin fecha de llegada: confirmar que llega a más tardar el {fmt(cierre)}."))
    return out


# ---------------------------------------------------------------- enriquecimiento
def enrich(c: dict, ctx) -> dict:
    """Agrega fechas calculadas, cruce KGB, precio, alertas y prioridad a un caso."""
    t, cal = ctx.today, ctx.cal
    opt = c.get("option_jenny") or ""
    eta = d(c.get("eta_jenny"))
    tokens = json.loads(c.get("tracking") or "[]")
    comentadas = [p for p in json.loads(c.get("subs") or "[]") if norm_part(p) != norm_part(c.get("assembly"))]
    pnorm = norm_part(c.get("assembly"))
    master = ctx.parts.get((c.get("assembly") or "").upper()) or ctx.parts_norm.get(pnorm) or {}
    oficiales = ctx.sustitutos(pnorm)              # listado oficial de Apple (R1, R2...)
    oficiales_norm = {x["norm"] for x in oficiales}
    sustituto = oficiales[0]["parte"] if oficiales else None
    # Una parte citada en los comentarios de Apple es un sustituto si está en el listado oficial; si no, es un reemplazo
    # (WUR, Upgrade, FG) y necesita aprobación de la ACM.
    subs_clasif = [{"parte": p, "tipo": "sustituto" if norm_part(p) in oficiales_norm else "reemplazo"} for p in comentadas]
    subs_norm = {norm_part(p) for p in comentadas} | oficiales_norm
    reemplazos_norm = {norm_part(p) for p in comentadas} - oficiales_norm
    closed = c.get("source_status") == "cerrado"
    shipped = d(c.get("finalizado"))                # salió de verdad (botón «Finalizar caso»)
    comprometida = d(c.get("fecha_despacho"))       # fecha de despacho que se compromete: no cierra el caso
    pending = not closed and not shipped
    compra = ctx.miami.get(c.get("key_notif"))     # compra activa (Miami o CEVA Colombia)
    inv = ctx.inv_asignado.get(c.get("key_notif"))  # unidad de inventario propio asignada
    ceva_c = getattr(ctx, "ceva_asignado", {}).get(c.get("key_notif"))   # unidad que CEVA Colombia nos puede vender
    # Sustitutos oficiales (misma parte, fit y función; no los aprueba Apple) que tenemos, vienen o podemos comprar
    # Del inventario cuenta lo que queda libre tras repartirlo entre los casos, más la unidad que ya es de este caso por
    # sustituto: así el caso con unidad asignada sigue con su letrero y el que se quedó sin unidad no ve stock ajeno.
    libre = getattr(ctx, "inv_libre", None)
    if libre is None:
        libre = ctx.inv_por_parte
    propia = inv["parte"] if inv and inv.get("via") == "sustituto" else None
    sust_disp, sust_repartido = [], []
    for x in oficiales:
        n = x["norm"]
        kgb_x = ctx.kgb_by_part.get(n)
        fila = {"parte": x["parte"], "prioridad": x["prioridad"], "via": x["via"], "inventario": int(libre.get(n, 0) or 0) + (1 if n == propia else 0),
                "transito": int(kgb_x["qty"]) if kgb_x else 0, "transito_edd": kgb_x["edd"] if kgb_x else None,
                "open_orders": ctx.oo_llegada.get(n), "ceva": int(getattr(ctx, "ceva_por_parte", {}).get(n, 0) or 0)}
        if fila["inventario"] or fila["transito"] or fila["open_orders"] or fila["ceva"]:
            sust_disp.append(fila)
        elif ctx.inv_por_parte.get(n):             # hay unidades, pero ya son de casos con más prioridad
            sust_repartido.append({"parte": x["parte"], "qty": int(ctx.inv_por_parte[n])})
    sust_asignado = next((x["parte"] for x in oficiales if x["norm"] == propia), None) if propia else None

    # CEVA tiene la parte o un sustituto, pero las unidades ya se repartieron entre casos más antiguos
    ceva_repartido = []
    if pending and not ceva_c and not inv and not compra and c.get("option_jenny") != "OH" and not c.get("fecha_recepcion"):
        por_parte = getattr(ctx, "ceva_por_parte", {})
        ceva_repartido = [{"parte": p, "qty": int(por_parte[n])}
                          for p, n in [(c.get("assembly"), pnorm), *((x["parte"], x["norm"]) for x in oficiales)] if por_parte.get(n)]

    # Mismo equipo en otro color, cuando no hay de la parte pedida. Solo se sugiere: no reserva ni cambia nada
    cambio_color = []
    equipo = leer_equipo(c.get("description"), cortable=False)
    # Logic Board: el reemplazo por una unidad (WUR) tiene que ser del color del equipo del cliente
    logic = es_logic_board(ctx.descripcion(c.get("assembly")), c.get("description"))
    equipo_cliente = next((e for e in (leer_equipo(c.get(k), cortable=k == "material_desc")
                                       for k in ("product_description", "material_desc", "description")) if e), None)
    color_mal = None
    if pending and logic and c.get("sku_reemplazo") and solucion_con_aprobacion(opt, c.get("propuesta")) in ("WUR", "Upgrade"):
        color_mal = color_distinto(equipo_cliente, leer_equipo(ctx.descripcion(c["sku_reemplazo"])))
    if (equipo and not logic and pending and not inv and not c.get("sku_reemplazo") and not c.get("reserva_sku")
            and not ctx.inv_por_parte.get(pnorm)):
        prefijo = (c.get("assembly") or "").upper().removesuffix(pnorm)
        precio = lambda parte, n: (ctx.prices.get(parte) or ctx.prices_norm.get(n) or {}).get("stocking")
        mio = precio((c.get("assembly") or "").upper(), pnorm)
        cambio_color = sorted((x for x in ctx.equipos_libres
                               if x["parte"].removesuffix(x["norm"]) == prefijo
                               and es_unidad_completa(x["descripcion"])     # el color solo se cambia con la unidad completa
                               and mismo_equipo_otro_color(equipo, x["equipo"], mio, precio(x["parte"], x["norm"]))),
                              key=lambda x: (-x["libres"], x["parte"]))

    # --- Cruce con KGB por guía (número de tracking que escribe la KAM)
    guide_rows = [r for tk in tokens for r in ctx.kgb_by_trk.get(tk, [])]
    mine, trae = [], []
    if not tokens:
        match = "sin_guia"
    elif not guide_rows:
        match = "guia_no_kgb"
    else:
        # La guía puede traer la parte, un sustituto y/o un reemplazo a la vez: no es excluyente.
        trae = [k for k, ok in (("parte", lambda x: x == pnorm), ("sustituto", lambda x: x in oficiales_norm),
                                ("reemplazo", lambda x: x in reemplazos_norm)) if any(ok(r["prod_norm"]) for r in guide_rows)]
        mine = [r for r in guide_rows if r["prod_norm"] == pnorm or r["prod_norm"] in subs_norm]
        match = "guia_parte" if "parte" in trae else ("guia_sustituto" if trae else "guia_sin_parte")
    edds = sorted(r["edd"] for r in mine if r["edd"])
    kgb_edd = d(edds[0]) if edds else None
    # La misma guía puede ir a CEVA (Anovo): esa entrega solo cuenta para la ETA
    ceva_edds = sorted(r["edd"] for tk in tokens for r in ctx.kgb_ceva_by_trk.get(tk, [])
                       if r["edd"] and (r["prod_norm"] == pnorm or r["prod_norm"] in subs_norm)) if not mine else []
    kgb_event = next((r["current_event"] for r in mine if r["current_event"]), None)
    # Retrasada = Apple reporta demora (evento Shipment Delay o issue). "Out of SLA" es el SLA interno de Apple:
    # solo informa, salvo que la EDD quede después de la ETA (eso lo cubre ETA_ANTES_KGB / GUIA_RETRASADA abajo).
    kgb_problem = next((r for r in mine if (r["current_event"] or "").lower().startswith("shipment delay") or r["issue"]), None)
    kgb_fuera_sla = next((r for r in mine if "out" in (r["sla_ind"] or "").lower()), None)
    refs = [ctx.kgb_by_part[x] for x in {pnorm, *oficiales_norm} if x in ctx.kgb_by_part]
    part_ref = {"qty": sum(r["qty"] for r in refs), "edd": min((r["edd"] for r in refs if r["edd"]), default=None),
                "guides": set().union(*(r["guides"] for r in refs))} if refs else None

    # --- Llegada y despacho posible (no se despacha el mismo día ni fines de semana/festivos)
    arrived_guides = [ctx.arrivals[tk] for tk in tokens if tk in ctx.arrivals]
    received = d(c.get("fecha_recepcion")) or (d(min(arrived_guides)) if arrived_guides else None)
    if received:
        llegada, fuente = received, "Recibido"
    elif opt == "OH":
        llegada, fuente = d(c.get("oh_since")) or t, "En inventario"
    elif inv:
        llegada, fuente = d(ctx.inv_fecha), "Inventario propio"
    elif opt == "In Transit" and kgb_edd:
        llegada, fuente = kgb_edd, "KGB (guía)"
    elif compra and compra.get("eta"):
        llegada, fuente = d(compra["eta"]), "Compra CEVA" if compra.get("proveedor") == CEVA else "Compra Miami"
    elif eta:
        llegada, fuente = eta, "ETA Apple"
    else:
        llegada, fuente = None, "Sin fecha"
    # Una llegada que ya pasó sin recepción no sirve como fecha: lo más pronto que puede llegar es hoy (o el próximo día hábil)
    llegada_vencida = None
    if pending and llegada and llegada < t and fuente in ("KGB (guía)", "Compra CEVA", "Compra Miami", "ETA Apple"):
        llegada_vencida, llegada = llegada, cal.first_business_from(t)

    vigente = bool(pending and comprometida and comprometida >= t)
    if shipped:
        despacho = shipped
    elif vigente:
        despacho = comprometida
    elif llegada:
        despacho = max(cal.next_business_after(llegada), cal.first_business_from(t))
    else:
        despacho = None
    if not eta:
        limite = None
    elif ctx.tol_business:
        limite = cal.add_business_days(eta, ctx.tol)
    else:
        limite = eta + timedelta(days=ctx.tol)
    fecha_cliente = despacho

    # --- Alertas
    alerts = []
    guia_reportar = None
    if pending and comprometida and comprometida < t:
        alerts.append(_alert("DESPACHO_VENCIDO", "rojo", f"La fecha de despacho ({fmt(comprometida)}) ya pasó y el caso no se ha "
                             "finalizado: finalícelo si ya salió o cambie la fecha."))
    if pending:
        if limite and t > limite:
            alerts.append(_alert("FUERA_FR", "rojo", f"Venció el plazo (ETA + {ctx.tol} días) el {fmt(limite)}; despachar cuanto antes."))
        elif limite and despacho and despacho > limite:
            alerts.append(_alert("RIESGO_FR", "rojo", f"El despacho posible ({fmt(despacho)}) queda después del límite (ETA + {ctx.tol} días: {fmt(limite)})."))
        elif limite and despacho and despacho == limite:
            alerts.append(_alert("SIN_MARGEN", "ambar", f"Sin margen: el despacho posible ({fmt(despacho)}) es el último día del plazo (ETA + {ctx.tol} días)."))
        if opt == "OH":
            since = d(c.get("oh_since")) or t
            if cal.business_days_between(since, t) > ctx.oh_max:
                alerts.append(_alert("OH_DEMORADO", "rojo", f"OH sin despachar desde el {fmt(since)}."))
        if eta and not cal.is_business(eta):
            alerts.append(_alert("ETA_NO_HABIL", "info", f"La ETA de Apple cae en día no hábil ({fmt(eta)}); no se despacha ese día."))
        if opt == "In Transit" and not received:
            if match == "guia_no_kgb":
                alerts.append(_alert("GUIA_NO_KGB", "ambar", f"La guía {', '.join(tokens)} no aparece en el KGB del {ctx.kgb_date or '—'}."))
            elif match == "guia_sin_parte":
                alerts.append(_alert("GUIA_SIN_PARTE", "ambar", "La guía está en el KGB, pero no trae esta parte ni sus sustitutos."))
            elif match == "sin_guia":
                alerts.append(_alert("SIN_GUIA", "info", "In Transit sin número de guía en los comentarios."))
            if eta and kgb_edd and eta < kgb_edd:
                alerts.append(_alert("ETA_ANTES_KGB", "ambar", f"La ETA ({fmt(eta)}) es anterior a la llegada que muestra el KGB ({fmt(kgb_edd)})."))
        notes_l = (c.get("notes_jenny") or "").lower()
        if opt == "In Transit" and kgb_problem:
            alerts.append(_alert("GUIA_RETRASADA", "ambar", f"La guía {kgb_problem['tracking']} aparece con retraso en el KGB ({kgb_problem['current_event'] or 'issue'})."))
        elif opt == "In Transit" and kgb_fuera_sla and eta and kgb_edd and kgb_edd > eta:
            alerts.append(_alert("GUIA_RETRASADA", "ambar", f"La guía {kgb_fuera_sla['tracking']} va fuera del SLA de Apple y llega después de la ETA."))
        elif opt == "In Transit" and kgb_fuera_sla:
            alerts.append(_alert("FUERA_SLA_APPLE", "info", f"Apple marca la guía {kgb_fuera_sla['tracking']} fuera de su SLA, pero la EDD ({fmt(kgb_edd)}) no pasa la ETA."))
        elif opt == "In Transit" and "delayed" in notes_l and (not tokens or any(tk.lower() in notes_l for tk in tokens)):
            alerts.append(_alert("GUIA_RETRASADA", "ambar", "Apple reporta la guía como retrasada (Notes)."))
        guia_reportar = guia_a_reportar(tokens, ctx)
        if guia_reportar:
            alerts.append(_alert("GUIA_POR_REPORTAR", "ambar", f"Reportar la guía {guia_reportar['guia']} a {guia_reportar['destino']}: "
                                 f"{guia_reportar['motivo']} (EDD {fmt(d(guia_reportar['edd']))})."))
        if llegada_vencida and fuente in ("KGB (guía)", "ETA Apple") and opt in ("In Transit", "Miami"):
            alerts.append(_alert("SIN_RECEPCION", "ambar", f"Debió llegar el {fmt(llegada_vencida)} y no hay recepción registrada."))
        if opt == "Miami" and not compra and part_ref and part_ref["qty"] > 0:
            alerts.append(_alert("POSIBLE_DOBLE_COMPRA", "ambar",
                                 f"Esta parte (o su sustituto) viene en el KGB: {int(part_ref['qty'])} unid., primera llegada {fmt(d(part_ref['edd']))}."))
        alerts.extend(alertas_miami(c, ctx, compra, limite, pnorm, sustituto))
        en_camino = not received and not inv and opt != "OH" and bool(
            opt in ("In Transit", "Miami") or compra or match in ("guia_parte", "guia_sustituto"))
        if en_camino:
            alerts.extend(alertas_transito(c, ctx, llegada, despacho, sust_disp, ceva_c))
        if solucion_con_aprobacion(opt, c.get("propuesta")) and c.get("aprobacion_kam") != "Rechazada" and not c.get("reserva_sku"):
            if not c.get("sku_reemplazo"):
                alerts.append(_alert("REEMPLAZO_SIN_SKU", "ambar", "Falta el SKU del reemplazo: sin él no se puede reservar la pieza."))
            else:
                alerts.append(_alert("RESERVA_PENDIENTE", "ambar", f"No hay unidades libres de {c['sku_reemplazo']}: la reserva queda "
                                     "pendiente y se hace sola cuando llegue inventario."))
        alerts.extend(alertas_inventario(c, ctx, inv))
        if color_mal:
            alerts.append(_alert("COLOR_NO_COINCIDE", "rojo", f"Reemplazo no válido: el equipo del cliente es {color_mal[0]} y "
                                 f"{c['sku_reemplazo']} es {color_mal[1]}. En Logic Board el WUR debe ser del mismo color."))
        if (c.get("reserva_sku") and not c.get("reserva_iwm") and ctx.inv_fecha
                and not ctx.inv_por_parte.get(norm_part(c["reserva_sku"]))):
            alerts.append(_alert("RESERVA_SIN_STOCK", "rojo", f"{c['reserva_sku']} ya no está en el inventario y no se reservó en IWM."))
        if cambio_color:
            opciones = "; ".join(f"{x['parte']} ({x['equipo']['nombre']}, {x['libres']} libre{'s' if x['libres'] > 1 else ''})"
                                 for x in cambio_color[:3])
            alerts.append(_alert("CAMBIO_COLOR", "ambar",
                                 f"Posible cambio de color: {opciones}. Confirme que es el mismo equipo; requiere aprobación "
                                 "de Apple y que el cliente acepte."))
        if ceva_c and not received:
            extra = f" (sustituto oficial de {c.get('assembly')})" if ceva_c["via"] == "sustituto" else ""
            alerts.append(_alert("CEVA_DISPONIBLE", "ambar",
                                 f"CEVA Colombia tiene {ceva_c['parte']}{extra} para vendernos ({ceva_c['qty']} unid. en el ONHAND del "
                                 f"{fmt(d(ctx.ceva_fecha))}). Comprarla no requiere aprobación de Apple."))
        en_kgb = [x for x in sust_disp if x["transito"] > 0]
        if (en_kgb and not received and not inv and not compra and match not in ("guia_parte", "guia_sustituto")
                and pnorm not in ctx.kgb_by_part):
            x = en_kgb[0]
            alerts.append(_alert("SUSTITUTO_EN_TRANSITO", "info",
                                 f"El sustituto oficial {x['parte']} viene en el KGB ({x['transito']} unid., primera llegada "
                                 f"{fmt(d(x['transito_edd']))}): no requiere aprobación de Apple."))
        if c.get("aprobacion_kam") == "Pendiente":
            sol = d(c.get("kam_solicitado"))
            if sol and (t - sol).days > ctx.kam_days:
                alerts.append(_alert("KAM_PENDIENTE", "ambar", f"Aprobación del Apple Care Manager pendiente desde el {fmt(sol)}."))
    if shipped and not closed and (c.get("last_seen") or "")[:10] > (c.get("finalizado") or "")[:10]:
        # Se finalizó y Apple lo volvió a listar en un backlog posterior: no salió del backlog y hay que revisarlo
        alerts.append(_alert("NO_SALIO_BACKLOG", "ambar", f"Se finalizó el {fmt(shipped)} pero Apple lo volvió a listar en el backlog del "
                             f"{fmt(d(c['last_seen']))}: no salió del backlog. Caso a revisar (¿se despachó de verdad? ¿falta el delivery?)."))
    elif shipped and not closed and eta and cal.business_days_between(eta, t) > ctx.grace:
        alerts.append(_alert("DESPACHADO_SIGUE", "info", "Despachado y sigue en el reporte; confirmar cierre con la tienda."))
    if c.get("reopened") and not closed:
        alerts.append(_alert("REABIERTO", "ambar", "El caso había salido del reporte y volvió a aparecer: no salió del backlog. Caso a revisar."))
    nivel = nivel_de(alerts)
    # Motivo sugerido (la persona lo confirma): primero TSL, ABCNO e inventario; si no, tránsito demorado o en aduana
    eventos = " ".join((r["current_event"] or "") + " " + (r["issue"] or "") for r in mine).lower()
    motivo_sugerido, motivo_razon, posible_miss = None, None, False
    if pending:
        parte = (c.get("assembly") or "").upper()
        # Una variante sin nivel propio usa el TSL de su primario en el listado oficial de sustitutos
        nivel_tsl = ctx.tsl.get(parte) or ctx.tsl.get(pnorm) or max(
            (ctx.tsl.get(p, 0) for p in getattr(ctx, "primarios", {}).get(pnorm, ())), default=0)
        clase = ctx.abc.get(parte) or ctx.abc.get(pnorm)
        grupo = [pnorm, *(x["norm"] for x in oficiales)]        # la parte y sus sustitutos oficiales
        en_mano = sum(int(ctx.inv_por_parte.get(n, 0) or 0) for n in grupo)
        datos = f"TSL {nivel_tsl:g}, clase {clase or 'sin dato'}"
        # Solo cubre el faltante la unidad que le tocó a este caso: la misma unidad no tapa a todos los que piden la parte.
        # Una unidad reservada como reemplazo (WUR, Upgrade, FG) tampoco: la parte pedida sí faltó.
        cubierto = bool(inv and inv.get("via") != "reserva")
        if en_mano and not cubierto:
            datos += f", {en_mano} unid. en inventario ya asignadas a otros casos"
        # «Ship Backlog» = Apple aún no la despacha: está pedida, pero no viene en camino
        en_ruta = any(n in ctx.partes_en_camino for n in grupo)
        if ctx.tsl and ctx.inv_fecha and cubierto:
            motivo_razon = f"Tiene unidad en inventario (parte o sustituto): no es un faltante ({datos})."
        elif USA_SUSTITUTO.search(c.get("comments_jenny") or ""):
            viene = opt == "In Transit" or match in ("guia_parte", "guia_sustituto") or en_ruta
            motivo_sugerido = "Logistics / Apple transportation" if viene else "Systems / Parts substitution"
            motivo_razon = "Apple indica usar un sustituto" + (" y sigue en tránsito." if viene else ".")
        elif ctx.tsl and ctx.inv_fecha and nivel_tsl > 0:
            pedida = en_ruta or bool(compra) or any(n in ctx.oo_pedidas or n in ctx.kgb_by_part for n in grupo)
            if ctx.oo_fecha and ctx.kgb_date and not pedida:
                posible_miss = True
                motivo_razon = f"Posible Miss: {datos}, sin unidades y no aparece en Open Orders ni en tránsito."
            else:
                # Si ya viene en camino (guía o KGB) el faltante es de transporte de Apple; si no, Apple no tiene inventario
                en_camino = opt == "In Transit" or match in ("guia_parte", "guia_sustituto") or en_ruta
                motivo_sugerido = "Logistics / Apple transportation" if en_camino else "No inventory / No inventory"
                motivo_razon = (f"Sin unidades y {datos}; " + ("viene en tránsito." if en_camino else "pedida, pero aún no sale del proveedor." if pedida
                                else "falta cargar Open Orders o KGB para descartar un Miss."))
        elif ctx.tsl and ctx.inv_fecha:
            motivo_sugerido = "Demand_Increased / TSL=0"
            motivo_razon = f"Sin unidades y {datos}."
        elif (any(a["code"] == "GUIA_RETRASADA" for a in alerts)
              or any(x in eventos for x in ("customs", "aduana", "clearance"))):
            motivo_sugerido, motivo_razon = "Logistics / Apple transportation", "Tránsito demorado o en aduana."
        # Lo decidido el día en que entró el caso manda sobre los datos de hoy
        auto = c.get("motivo_auto")
        if auto and auto != SIN_FALTANTE:
            posible_miss = auto == POSIBLE_MISS
            motivo_sugerido = None if posible_miss else auto
            motivo_razon = c.get("motivo_auto_razon")
    posible_miss = posible_miss and not c.get("motivo")

    # --- Precio: el caso siempre vale stocking. Fuera de garantía la tienda paga exchange y Apple la diferencia.
    pr = ctx.prices.get((c.get("assembly") or "").upper()) or ctx.prices_norm.get(pnorm)
    fuera_garantia = (c.get("warranty") or "").upper() in ctx.exchange_codes
    tipo_precio = "fuera de garantía" if fuera_garantia else "en garantía"
    precio = pr.get("stocking") if pr else None
    precio_tienda = pr.get("exchange") if pr and fuera_garantia else (0 if pr else None)
    precio_apple = precio - precio_tienda if precio is not None and precio_tienda is not None else None
    precios_especiales = {k: pr.get(k) for k in ("battery", "display", "display_backglass", "backglass", "addon")
                          if pr and pr.get(k)}

    # --- Prioridad (menor = más urgente): OH, luego rojos, luego cercanía al límite
    super_asp = (c.get("repair_strategy") or "").upper() == "Z8.2"
    if closed:
        tier = 9
    elif shipped:
        tier = 6
    elif opt == "OH":
        tier = 0
    elif nivel == "rojo":
        tier = 1
    elif nivel == "ambar":
        tier = 2
    else:
        tier = 3
    dias_limite = (limite - t).days if limite else None
    prioridad = tier * 100000 + (max(min(dias_limite if dias_limite is not None else 999, 9999), -999) + 1000) * 10 + (0 if super_asp else 1)

    return {
        **c,
        "option_short": OPTION_SHORT.get(opt, opt or "—"),
        "solucion_actual": solucion_efectiva(opt, c.get("propuesta")),
        "aprobacion_cliente": solucion_con_aprobacion(opt, c.get("propuesta")),
        "reemplazo_pendiente": reemplazo_en_aprobacion(solucion_con_aprobacion(opt, c.get("propuesta")), c.get("aprobacion_kam"),
                                                        c.get("confirmacion_cliente"), c.get("apple_enviado")),
        # Compra en paralelo al correo a ALAC: unidades del SKU de reemplazo en el inventario propio y en el ONHAND de CEVA
        "sku_propio": int(ctx.inv_por_parte.get(norm_part(c.get("sku_reemplazo")), 0) or 0) if c.get("sku_reemplazo") else 0,
        "sku_ceva": int(getattr(ctx, "ceva_por_parte", {}).get(norm_part(c.get("sku_reemplazo")), 0) or 0) if c.get("sku_reemplazo") else 0,
        "tracking_list": tokens,
        "subs_list": json.loads(c.get("subs") or "[]"),
        "super_asp": super_asp,
        "pendiente": pending,
        "despacho_comprometido": vigente,
        "dias_eta": (eta - t).days if eta else None,
        "limite_fr": iso(limite),
        "dias_limite": dias_limite,
        "llegada": iso(llegada),
        "llegada_fuente": fuente,
        "llegada_vencida": iso(llegada_vencida),        # la fecha que se incumplió (la de arriba ya está corrida a futuro)
        # Pedida a Apple y sin salir (Open Orders o «Ship Backlog»): el atraso es de Apple
        "pedida_apple": bool(pending and not inv and not received and pnorm not in ctx.partes_en_camino
                             and (pnorm in ctx.oo_pedidas or pnorm in ctx.kgb_by_part)),
        "despacho_posible": iso(despacho),
        "fecha_cliente": iso(fecha_cliente),
        "fecha_resolucion": iso(shipped or despacho),   # Backlog diario del SOW: despacho real o, si falta, el despacho posible
        "edad": (t - d(c["created_on"])).days if c.get("created_on") else None,
        # Lo que ya venía en el primer archivo cargado: su ingreso real al backlog es anterior (el archivo es acumulativo)
        "ingreso_inicial": bool(c.get("first_seen") and c["first_seen"][:10] == (ctx.backlog_primera or "")[:10]
                                and c.get("created_on") and c["created_on"][:10] < c["first_seen"][:10]),
        "edad_despacho": (despacho - d(c["created_on"])).days if despacho and c.get("created_on") else None,
        "sustituto_pd": sustituto,
        "sustitutos_oficiales": [x["parte"] for x in oficiales],
        "sustitutos_encadenados": {x["parte"]: x["via"] for x in oficiales if x["nivel"] > 1},   # parte -> por cuál se llega
        "sustitutos_disponibles": sust_disp,
        "sustituto_disponible": bool(sust_disp),
        "sustituto_asignado": sust_asignado,
        "sustitutos_repartidos": sust_repartido,
        "cambio_color": [x["parte"] for x in cambio_color],
        "logic_board": logic,
        "color_no_coincide": bool(color_mal),
        "ceva": ceva_c,
        "ceva_repartido": [] if opt == "In Transit" and match in ("guia_parte", "guia_sustituto") else ceva_repartido,
        "subs_clasif": subs_clasif,
        "kgb_trae": trae,
        "motivo_sugerido": motivo_sugerido,
        "posible_miss": posible_miss,
        "motivo_razon": motivo_razon,
        "descripcion_pd": master.get("description"),
        "kgb_match": match,
        "kgb_edd": iso(kgb_edd),
        "ceva_edd": ceva_edds[0][:10] if ceva_edds else None,
        "kgb_evento": kgb_event,
        "parte_kgb_qty": part_ref["qty"] if part_ref else 0,
        "parte_kgb_edd": part_ref["edd"] if part_ref else None,
        "precio": precio,
        "tipo_precio": tipo_precio,
        "precio_tienda": precio_tienda,
        "precio_apple": precio_apple,
        "compra_miami": compra,
        "inventario": inv,
        "precios_especiales": precios_especiales,
        "moneda": ctx.currency,
        "alerts": alerts,
        "guia_reportar": guia_reportar,
        "nivel": nivel,
        "prioridad": prioridad,
        "tienda_email": (ctx.shipto.get(c.get("ship_to")) or {}).get("email"),
    }


# ---------------------------------------------------------------- vista de la tienda
EN_GESTION = {"En gestión", "En cotización", NUEVA_SOLUCION, *FLUJO, "En tránsito por Miami", "Sin solución"}


def estado_tienda(c: dict, hoy: str):
    """(estado, fecha, qué es la fecha). Fecha tentativa = ETA de Apple, salvo lo que está en gestión."""
    if c.get("estado") == "Entregado":
        return "Entregado", c.get("finalizado"), "Despachado el"
    if c.get("finalizado"):
        return "Despachado", c["finalizado"], "Despachado el"
    if c.get("reemplazo_pendiente"):
        return "En gestión", None, None
    if c.get("llegada_fuente") in ("Recibido", "En inventario", "Inventario propio"):
        return "En bodega, por despachar", c.get("fecha_cliente"), "Despacho estimado"
    if c.get("despacho_comprometido"):
        return "En proceso", c["fecha_despacho"], "Despacho estimado"
    eta = c.get("eta_jenny")
    if c.get("estado") in EN_GESTION or not eta or c.get("option_jenny") == "To be Defined" or eta < hoy:
        return "En gestión", None, None
    return "En proceso", eta, "Fecha tentativa (ETA de Apple)"
