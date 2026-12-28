"""Reemplazos (solo WUR, Upgrade y FG): sugerencias de solución, reserva de la pieza y correos internos.

Flujo: la persona elige la pieza en «Soluciones» -> el caso queda en autorización con la ACM -> el correo a la ACM
pide la aprobación -> si es Upgrade, la tienda confirma con su cliente -> la pieza se reserva para que nadie más
la use y el jefe de logística la reserva en IWM -> cuando llega (guía en KGB) la tienda ve «En espera de arribo».

La reserva es automática: al proponer el reemplazo (WUR, Upgrade o FG) con su SKU, el tablero aparta una unidad libre del
inventario propio sin esperar la aprobación. Si no hay unidades libres, la reserva queda pendiente (alerta) y se aplica
sola cuando llegue inventario. Se libera sola si el reemplazo se rechaza, se cambia de solución o de SKU.
"""
from datetime import timedelta
from email.message import EmailMessage

from ..domain.calendario import d, fmt, today as ctx_hoy
from ..domain.catalogos import COMPRA_LISTA, EN_AUTORIZACION, NUEVA_SOLUCION
from ..domain.errores import GestionError
from ..domain.partes import APRUEBA_CLIENTE, REQUIERE_CSS, cliente_conforme, es_unidad_completa, norm_part, solucion_con_aprobacion
from . import bloqueos, contexto, correos_apple
from .auditoria import audit, now_iso
from .correos import _lista


def _caso(conn, ctx, key):
    c = next((c for c in contexto.load_cases(conn, ctx) if c["key_notif"] == key), None)
    if not c:
        raise GestionError("Caso no encontrado o ya cerrado.", 404)
    return c


def _candidatas(ctx, c, extra=None) -> list:
    """Pieza original, sustituto oficial y sustitutos de los comentarios (sin repetir)."""
    vistas, out = set(), []

    def add(parte, origen):
        n = norm_part(parte)
        if parte and n and n not in vistas:
            vistas.add(n)
            out.append((str(parte).strip().upper(), n, origen))
    add(c.get("assembly"), "Pieza original")
    for s in c.get("sustitutos_oficiales") or []:
        add(s, "Sustituto oficial")
    for x in c.get("subs_clasif") or []:
        add(x["parte"], "Sustituto en comentarios" if x["tipo"] == "sustituto" else "Reemplazo en comentarios")
    for x in c.get("cambio_color") or []:
        add(x, "Otro color (requiere aprobación)")
    add(c.get("sku_reemplazo"), "SKU elegido")
    add(c.get("reserva_sku"), "SKU reservado")
    add(extra, "SKU consultado")
    return out


def sugerencias(conn, ctx, key: str, extra: str = None) -> dict:
    """Disponibilidad de la pieza y de sus sustitutos: inventario propio libre y lo que viene en tránsito."""
    c = _caso(conn, ctx, key)
    reservadas = {}
    for r in conn.execute("SELECT key_notif, reserva_sku FROM cases WHERE reserva_sku IS NOT NULL AND source_status='abierto'"):
        reservadas.setdefault(norm_part(r["reserva_sku"]), []).append(r["key_notif"])
    filas = []
    for parte, n, origen in _candidatas(ctx, c, extra):
        en_mano = int(ctx.inv_por_parte.get(n, 0))
        libres = max(0, en_mano - len([k for k in reservadas.get(n, []) if k != key]))   # el reparto automático cede ante una reserva
        transito = ctx.kgb_by_part.get(n)
        desc = (ctx.parts_norm.get(n) or {}).get("description")
        if not desc:
            r = conn.execute("SELECT descripcion FROM inventario WHERE part_norm=?", (n,)).fetchone()
            desc = r["descripcion"] if r else None
        mia = key in reservadas.get(n, [])
        filas.append({
            "parte": parte, "origen": origen, "descripcion": desc, "en_mano": en_mano, "libres": libres,
            "reservada_aqui": mia, "reservada_otros": len([k for k in reservadas.get(n, []) if k != key]),
            "transito_qty": int(transito["qty"]) if transito else 0, "transito_edd": transito["edd"] if transito else None,
            "guias": sorted(transito["guides"])[:5] if transito else [], "open_order": ctx.oo_llegada.get(n),
            "ceva": int(ctx.ceva_por_parte.get(n, 0)),
            "disponibilidad": ("En inventario" if libres else "En tránsito" if transito and transito["qty"] > 0
                               else "CEVA Colombia" if ctx.ceva_por_parte.get(n) else "Open Orders" if ctx.oo_llegada.get(n)
                               else "Sin disponibilidad"),
        })
    rank = {"En inventario": 0, "En tránsito": 1, "CEVA Colombia": 2, "Open Orders": 3, "Sin disponibilidad": 4}
    filas.sort(key=lambda f: (rank[f["disponibilidad"]], f["origen"] != "Pieza original"))
    sku = norm_part(c.get("sku_reemplazo"))
    otros = [f"{x['notifctn']}-{int(x['line_item'] or 0):02d}" for x in contexto.load_cases(conn, ctx)
             if sku and x["key_notif"] != key and _necesita_reserva(x) and norm_part(x["sku_reemplazo"]) == sku]
    return {"key": key, "otros_mismo_sku": otros, "inventario_fecha": ctx.inv_fecha, "kgb_fecha": ctx.kgb_date, "ceva_fecha": ctx.ceva_fecha, "candidatas": filas,
            "aplica": bool(APRUEBA_CLIENTE), "reserva": c.get("reserva_sku")}


# ---------------------------------------------------------------- reserva de la pieza
def reservar(conn, user, key: str, sku: str) -> None:
    sku = (sku or "").strip().upper()
    if not sku:
        raise GestionError("Escriba el SKU que se va a reservar.", 422)
    ctx = contexto.Context(conn)
    c = _caso(conn, ctx, key)
    bloqueos.exigir(conn, user, key)
    if c["finalizado"]:
        raise GestionError("El caso ya se despachó.", 409)
    if c.get("reserva_sku") and norm_part(c["reserva_sku"]) != norm_part(sku):
        raise GestionError(f"Ya hay una reserva de {c['reserva_sku']}. Libérela antes de reservar otra pieza.", 409)
    n = norm_part(sku)
    otras = conn.execute("SELECT COUNT(*) q FROM cases WHERE source_status='abierto' AND key_notif<>? AND reserva_sku IS NOT NULL "
                         "AND UPPER(reserva_sku)=?", (key, sku)).fetchone()["q"]
    if ctx.inv_por_parte.get(n, 0) - otras < 1:
        raise GestionError(f"No hay unidades libres de {sku} en el inventario propio.", 409)
    conn.defer("UPDATE cases SET reserva_sku=?, reserva_at=?, reserva_por=?, reserva_correo=NULL, reserva_iwm=NULL, updated_at=? WHERE key_notif=?",
               (sku, ctx.today.isoformat(), bloqueos.nombre_de(user), now_iso(), key))
    audit(conn, user, "reserva", key, {"sku": sku})


LIMPIAR = "reserva_sku=NULL, reserva_at=NULL, reserva_correo=NULL, reserva_iwm=NULL"
# Si logística ya la había reservado en IWM, queda en «Por liberar en IWM» hasta que la marque liberada.
A_LIBERAR = "iwm_liberar=CASE WHEN reserva_iwm IS NOT NULL THEN reserva_sku ELSE iwm_liberar END"


def aprobado(c) -> bool:
    """La ACM aprobó y el cliente está conforme (si había que preguntarle): la pieza reservada ya se puede despachar."""
    return bool(c.get("aprobacion_cliente") and c.get("aprobacion_kam") == "Aprobada"
                and (c.get("apple_enviado") or cliente_conforme(c["aprobacion_cliente"], c.get("confirmacion_cliente"))))


def falta_compra(c) -> bool:
    """FG sin comprar: ni pedido, ni marcado como que no requiere compra, ni apartado del inventario propio."""
    return (solucion_con_aprobacion(c.get("option_jenny"), c.get("propuesta")) == "FG"
            and c.get("compra_fg") not in COMPRA_LISTA and not c.get("reserva_sku"))


def falta_gsx(c):
    """Pasos que faltan, después del correo a ALAC, antes de despachar un reemplazo (None si no falta ninguno)."""
    if solucion_con_aprobacion(c.get("option_jenny"), c.get("propuesta")) not in REQUIERE_CSS:
        return None
    faltan = [] if c.get("css_linea") else ["la respuesta de ALAC (línea nueva en GSX)"]
    if falta_compra(c):
        faltan.append("la compra del FG")
    if faltan:                                    # ALAC y la compra van en paralelo: se dicen los dos
        return f"falta {' y '.join(faltan)}"
    if not c.get("pns"):
        return "falta enviar el PNS de la línea anterior"
    if not c.get("sap_editado"):
        return "falta editar la nota de venta en SAP"
    return None


def rechazado(c) -> bool:
    return "Rechazada" in (c.get("aprobacion_kam"), c.get("confirmacion_cliente"))


AUTOMATICA = "Automática"      # reserva_por de las reservas que hace el sistema
VENCIDA = "Vencida"           # la reserva superó los días sin aprobación; no se vuelve a hacer hasta que cambie el SKU o la solución
LIBERADA = "Liberada"          # quien libera a mano una reserva evita que el sistema la vuelva a hacer


def _necesita_reserva(c) -> bool:
    return bool(c["pendiente"] and c.get("aprobacion_cliente")
                and not rechazado(c) and c.get("sku_reemplazo"))


def abrir_aprobaciones(conn, user, casos: list) -> list:
    """Todo caso en WUR, Upgrade o FG (aunque la solución venga de Apple y nadie la haya cambiado) espera a la ACM."""
    hoy, out = ctx_hoy().isoformat(), []
    for c in casos:
        sol = c.get("aprobacion_cliente")
        if c["pendiente"] and sol and c.get("aprobacion_kam") in (None, "", "No requiere"):
            cambios = {"aprobacion_kam": "Pendiente", "kam_solicitado": hoy}
            if c.get("estado") in ("Nuevo", "En gestión"):
                cambios["estado"] = "En autorización"
            if (c.get("confirmacion_cliente") or "No requiere") == "No requiere" and not c.get("apple_enviado"):
                cambios["confirmacion_cliente"] = "Pendiente"
            conn.defer(f"UPDATE cases SET {', '.join(f'{k}=?' for k in cambios)}, updated_at=? WHERE key_notif=?",
                       [*cambios.values(), now_iso(), c["key_notif"]])
            audit(conn, user, "case_update", c["key_notif"],
                  {**{k: {"antes": c.get(k), "ahora": v} for k, v in cambios.items()}, "origen": f"solución {sol}"})
            c = {**c, **cambios, "reemplazo_pendiente": True}
        out.append(c)
    return out


def sincronizar_reservas(conn, user) -> dict:
    """Reserva (o libera) sola la pieza de cada reemplazo por aprobar. Devuelve las claves reservadas, pendientes y liberadas.

    Solo toca las reservas automáticas: una reserva hecha a mano no se libera sola.
    """
    ctx = contexto.Context(conn)
    casos = abrir_aprobaciones(conn, user, contexto.load_cases(conn, ctx))
    casos = [c for c in casos if c["pendiente"] or c.get("reserva_sku")]
    out = {"reservadas": [], "pendientes": [], "liberadas": []}
    hoy = ctx.today.isoformat()
    dias = int(ctx.settings.get("reserva_vence_dias", "15"))
    limite = (ctx.today - timedelta(days=dias)).isoformat()
    # 1) liberar las reservas automáticas que ya no corresponden (rechazo, otra solución u otro SKU, caso despachado)
    vigentes = []
    for c in casos:
        actual = c.get("reserva_sku")
        if actual and c["pendiente"] and (rechazado(c) or c.get("reserva_por") == AUTOMATICA and (
                not _necesita_reserva(c) or norm_part(actual) != norm_part(c["sku_reemplazo"]))):
            conn.defer(f"UPDATE cases SET {A_LIBERAR}, {LIMPIAR}, reserva_por=NULL, updated_at=? WHERE key_notif=?",
                       (now_iso(), c["key_notif"]))
            audit(conn, user, "reserva_liberada", c["key_notif"], {"sku": actual, "origen": "automática"})
            out["liberadas"].append(c["key_notif"])
            c = {**c, "reserva_sku": None}
        elif (actual and c["pendiente"] and c.get("aprobacion_kam") != "Aprobada" and (c.get("reserva_at") or "9999") <= limite):
            # Vencimiento: pasados N días calendario sin que la ACM apruebe, la pieza vuelve al inventario libre (automática o manual)
            conn.defer(f"UPDATE cases SET {A_LIBERAR}, {LIMPIAR}, reserva_por=?, updated_at=? WHERE key_notif=?",
                       (VENCIDA, now_iso(), c["key_notif"]))
            audit(conn, user, "reserva_vencida", c["key_notif"], {"sku": actual, "desde": c.get("reserva_at"), "dias": dias})
            out["liberadas"].append(c["key_notif"])
            c = {**c, "reserva_sku": None, "reserva_por": VENCIDA}
        vigentes.append(c)
    # 2) reservar lo que falta; los que llevan más tiempo esperando la ACM se atienden primero
    reservados = {}
    for c in vigentes:
        if c.get("reserva_sku") and c["pendiente"]:
            n = norm_part(c["reserva_sku"])
            reservados[n] = reservados.get(n, 0) + 1
    for c in sorted(vigentes, key=lambda c: (c.get("kam_solicitado") or "9999", c["key_notif"])):
        if not _necesita_reserva(c) or c.get("reserva_sku") or c.get("reserva_por") in (LIBERADA, VENCIDA):
            continue
        sku = c["sku_reemplazo"].strip().upper()
        n = norm_part(sku)
        if ctx.inv_por_parte.get(n, 0) - reservados.get(n, 0) < 1:
            out["pendientes"].append(c["key_notif"])
            continue
        conn.defer("UPDATE cases SET reserva_sku=?, reserva_at=?, reserva_por=?, reserva_correo=NULL, reserva_iwm=NULL, updated_at=? WHERE key_notif=?",
                   (sku, hoy, AUTOMATICA, now_iso(), c["key_notif"]))
        audit(conn, user, "reserva", c["key_notif"], {"sku": sku, "origen": "automática"})
        reservados[n] = reservados.get(n, 0) + 1
        out["reservadas"].append(c["key_notif"])
    return out


def confirmar_iwm(conn, user, key: str) -> None:
    """Logística confirma que reservó la pieza en IWM. Mientras no lo haga, la reserva del tablero la mantiene apartada."""
    row = conn.execute("SELECT reserva_sku FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not row:
        raise GestionError("Caso no encontrado.", 404)
    if not row["reserva_sku"]:
        raise GestionError("El caso no tiene una pieza reservada en el tablero.", 409)
    conn.defer("UPDATE cases SET reserva_iwm=?, updated_at=? WHERE key_notif=?", (ctx_hoy().isoformat(), now_iso(), key))
    audit(conn, user, "reserva_iwm", key, {"sku": row["reserva_sku"]})


def confirmar_liberada_iwm(conn, user, key: str) -> None:
    row = conn.execute("SELECT iwm_liberar FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not row or not row["iwm_liberar"]:
        raise GestionError("El caso no tiene una pieza pendiente de liberar en IWM.", 409)
    conn.defer("UPDATE cases SET iwm_liberar=NULL, updated_at=? WHERE key_notif=?", (now_iso(), key))
    audit(conn, user, "reserva_iwm_liberada", key, {"sku": row["iwm_liberar"]})


def panel_reservas(conn, ctx) -> dict:
    """Pestaña Reservas (logística): qué reservar o liberar en IWM, desde hace cuántos días y qué ya se puede despachar."""
    casos = [c for c in contexto.load_cases(conn, ctx) if c["pendiente"]]
    piden = {}                                   # casos abiertos que necesitan cada SKU
    for c in casos:
        sku = c.get("reserva_sku") or (_necesita_reserva(c) and c.get("sku_reemplazo"))
        if sku:
            piden.setdefault(norm_part(sku), []).append(c["key_notif"])
    out = {"reservar": [], "despachar": [], "esperando": [], "sin_unidades": [], "liberar": [], "inventario_fecha": ctx.inv_fecha}

    def fila(c, sku):
        n = norm_part(sku)
        desde = d(c.get("reserva_at")) if c.get("reserva_sku") else None
        return {"key": c["key_notif"], "notificacion": f"{c['notifctn']}-{int(c['line_item'] or 0):02d}",
                "tienda": c.get("list_name") or c.get("ship_to"), "original": c.get("assembly"), "sku": sku,
                "solucion": c.get("aprobacion_cliente"), "acm": c.get("aprobacion_kam"), "cliente": c.get("confirmacion_cliente"),
                "reservada_el": c.get("reserva_at"), "dias": (ctx.today - desde).days if desde else None,
                "iwm": c.get("reserva_iwm"), "respuesta_acm": c.get("kam_respuesta"),
                "casos_mismo_sku": len(piden.get(n, [])), "unidades": int(ctx.inv_por_parte.get(n, 0))}

    for c in casos:
        if c.get("iwm_liberar"):
            out["liberar"].append(fila(c, c["iwm_liberar"]))
        if c.get("reserva_sku"):
            grupo = ("despachar" if aprobado(c) and not falta_gsx(c)
                     else "reservar" if not c.get("reserva_iwm") else "esperando")
            out[grupo].append(fila(c, c["reserva_sku"]))
        elif _necesita_reserva(c):
            out["sin_unidades"].append(fila(c, c["sku_reemplazo"]))
    for k in ("reservar", "despachar", "esperando", "sin_unidades", "liberar"):
        out[k].sort(key=lambda f: (-(f["dias"] or 0), f["sku"], f["key"]))
    return out


def liberar_reserva(conn, user, key: str) -> None:
    row = conn.execute("SELECT reserva_sku FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not row:
        raise GestionError("Caso no encontrado.", 404)
    if not row["reserva_sku"]:
        return
    bloqueos.exigir(conn, user, key)
    conn.defer(f"UPDATE cases SET {A_LIBERAR}, {LIMPIAR}, reserva_por=?, updated_at=? WHERE key_notif=?",
               (LIBERADA, now_iso(), key))       # «Liberada»: el sistema no vuelve a reservar este caso hasta que cambie el SKU o la solución
    audit(conn, user, "reserva_liberada", key, {"sku": row["reserva_sku"]})


# ---------------------------------------------------------------- correos internos (ACM y logística)
def _ref(c):
    return f"Notificación {c['notifctn']}-{int(c['line_item'] or 0):02d}"


def falta_para_acm(ctx, c):
    """Por qué un reemplazo todavía no se le puede pedir a la ACM (None si ya se puede). La pieza que está en inventario
    debe estar reservada en IWM, para que otra orden no la consuma mientras aprueban."""
    if c.get("color_no_coincide"):
        return "el color no coincide con el del cliente"
    if c.get("reemplazo_tipo") == "Cambio de color" and not es_unidad_completa(
            ctx.descripcion(c["sku_reemplazo"]) or (ctx.fg.get(c["sku_reemplazo"].strip().upper()) or {}).get("descripcion")):
        return "un cambio de color solo aplica a una unidad completa y el SKU no lo es"
    if c.get("reserva_sku"):
        return None if c.get("reserva_iwm") else "falta reservarla en IWM"
    if ctx.inv_por_parte.get(norm_part(c["sku_reemplazo"]), 0) > 0:
        return "no quedan unidades libres para reservar"
    if c.get("aprobacion_cliente") != "FG" and correos_apple.eta_reemplazo(ctx, c["sku_reemplazo"])[0] is None:
        return "no hay unidades ni fecha de llegada"
    return None


def correos_internos(conn, ctx, firma: str) -> dict:
    """Borradores para la ACM (aprobar reemplazos) y para el jefe de logística (reservar en IWM)."""
    t = ctx.today
    acm, logi, sin_sku, esperan = [], [], [], []
    for c in contexto.load_cases(conn, ctx):
        if not c["pendiente"]:
            continue
        if c.get("aprobacion_cliente") and c.get("aprobacion_kam") == "Pendiente" and not c.get("kam_enviado"):
            if not c.get("sku_reemplazo"):
                sin_sku.append(c)
            elif falta := falta_para_acm(ctx, c):
                esperan.append({"key": c["key_notif"], "sku": c["sku_reemplazo"], "falta": falta})
            else:
                acm.append(c)
        if c.get("reserva_sku") and not c.get("reserva_correo"):
            logi.append(c)
    out = {}
    if acm:      # formato de Apple (Template_Subs): tabla en el cuerpo y Excel adjunto (application/correos_apple.py)
        out["acm"] = correos_apple.solicitud_acm(conn, ctx, acm, "; ".join(_lista(ctx.settings.get("acm_email"))), firma)
    if logi:
        lineas = [f"- {c['reserva_sku']} | 1 unidad | {_ref(c)} | {c.get('list_name') or c['ship_to']} | "
                  f"Reemplazo de {c.get('assembly') or '—'} ({c.get('aprobacion_cliente') or 'reemplazo'})"
                  for c in sorted(logi, key=lambda c: (c["notifctn"] or "", c["line_item"] or 0))]
        out["logistica"] = {"para": "; ".join(_lista(ctx.settings.get("logistica_email"))), "casos": [c["key_notif"] for c in logi],
                            "subject": f"Reserva en IWM de SKU para reemplazos – {fmt(t)}",
                            "body": "Hola,\n\nPor favor reserve en IWM los siguientes SKU. Cada reserva espera la aprobación de la ACM "
                                    "y, si es Upgrade, la confirmación del cliente:\n\n" + "\n".join(lineas)
                                    + "\n\nGracias.\n\nSaludos,\n" + firma}
    if sin_sku:                  # sin SKU no se puede pedir la aprobación: se avisan aparte
        out["sin_sku"] = [c["key_notif"] for c in sin_sku]
    if esperan:
        out["no_listos"] = esperan
    return out


def marcar_enviado(conn, user, tipo: str, grupo: dict) -> None:
    campo = "kam_enviado" if tipo == "acm" else "reserva_correo"
    for key in grupo["casos"]:
        conn.defer(f"UPDATE cases SET {campo}=? WHERE key_notif=?", (now_iso()[:10], key))
        if tipo == "acm":                         # ya se le pidió a la ACM: la nueva solución está en marcha
            conn.defer("UPDATE cases SET estado=? WHERE key_notif=? AND estado=?", (EN_AUTORIZACION, key, NUEVA_SOLUCION))
    audit(conn, user, "email_interno", tipo, {"casos": len(grupo["casos"])})


def eml(grupo: dict) -> bytes:
    msg = EmailMessage()
    if grupo["para"]:
        msg["To"] = grupo["para"]
    msg["Subject"] = grupo["subject"]
    msg["X-Unsent"] = "1"
    msg.set_content(grupo["body"])
    return bytes(msg)
