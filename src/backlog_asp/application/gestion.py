"""Gestión del equipo: cambios de un caso, fechas protegidas, solicitudes de cambio, avisos y selección múltiple.

- Fechas de recepción y despacho: quien gestiona casos las fija una sola vez. Para cambiarlas o borrarlas pide una
  solicitud con justificación y un supervisor o administrador la aprueba o la rechaza. Ellos sí pueden cambiarlas.
- Avisos: solicitudes pendientes (para quien aprueba) y respuestas recientes a las propias.
- Selección múltiple: aplicar los mismos cambios a varios casos, con vista previa, en una tanda que queda en la
  bitácora y que el mismo usuario (un supervisor o un administrador) puede deshacer el mismo día.
"""
import json
from datetime import timedelta

from ..domain.calendario import today
from ..domain.casos import POSIBLE_MISS
from ..domain.catalogos import CAUSAS_ETA
from ..domain.errores import GestionError
from ..domain.gestion import CAMPOS_LOTE, CON_DESPACHO, DEL_LETRERO, NOMBRE, PROTEGIDAS, SUGERIDO, calcular, fecha, normalizar, protegidas_bloqueadas
from ..domain import sustitutos as sustitutos_oficiales
from ..domain.partes import PART_RE, color_distinto, es_logic_board, es_pieza, es_unidad_completa, leer_equipo, norm_part, solucion_con_aprobacion
from . import a_miami, bloqueos, contexto, correos_apple, eta, guias_reportar, notificaciones, reemplazos
from .acceso import APROBADORES, EDITORES, FINALIZAN, MOTIVO
from .auditoria import audit, get_settings, now_iso



CAMPOS_RESERVA = ("propuesta", "sku_reemplazo", "aprobacion_kam", "estado")


def guardar(conn, user, key: str, diff: dict, origen: str = None) -> None:
    if not diff:
        return
    sets = {k: v["ahora"] for k, v in diff.items()} | {"updated_at": now_iso()}
    conn.defer(f"UPDATE cases SET {', '.join(f'{k}=?' for k in sets)} WHERE key_notif=?", [*sets.values(), key])
    audit(conn, user, "case_update", key, {**diff, **({"origen": origen} if origen else {})})


# El «Miss» (responsabilidad de TSL, SOW 6.1.2) ya no es un motivo propio: Apple no lo tiene en su lista de Missed Reason.
# Un caso que el sistema marcó como Posible Miss y se clasifica «No inventory» es justo ese caso, así que ese cambio
# conserva la restricción de antes.
MOTIVO_MISS = "No inventory / No inventory"


def _exigir_motivo_fijo(user, old: dict, changes: dict) -> None:
    """El motivo se define una sola vez y nadie lo edita. Un formulario abierto desde antes lo envía vacío: no cuenta."""
    if "motivo" not in changes or not old.get("motivo"):
        return
    if changes["motivo"] in (None, old["motivo"]):
        del changes["motivo"]
        return
    if user["role"] not in MOTIVO:
        raise GestionError("Servicio al cliente no clasifica el motivo del backlog.", 403)
    raise GestionError(f"El motivo ya está definido («{old['motivo']}») y no se edita.", 409)


def _exigir_miss(conn, user, old: dict, changes: dict) -> None:
    """Clasificar (o desclasificar) un Posible Miss como «No inventory» solo lo hace el administrador o un usuario autorizado."""
    if "motivo" not in changes or (changes["motivo"] or "") == (old.get("motivo") or ""):
        return
    if user["role"] not in MOTIVO:
        raise GestionError("Servicio al cliente no clasifica el motivo del backlog.", 403)
    if old.get("motivo_auto") != POSIBLE_MISS or MOTIVO_MISS not in (changes["motivo"], old.get("motivo")):
        return
    autorizados = {u.strip().lower() for u in get_settings(conn).get("miss_usuarios", "").split(";") if u.strip()}
    if user["role"] != "admin" and user["username"].lower() not in autorizados:
        raise GestionError("Clasificar un Posible Miss como «No inventory» solo lo hace el administrador o un usuario autorizado "
                           "en Parámetros.", 403)


def _oficiales(conn, parte: str):
    """(hay_listado, {norm de los sustitutos oficiales de la parte}): el listado vale en los dos sentidos y se encadena."""
    filas = conn.execute("SELECT part_norm, sustituto, sustituto_norm, prioridad FROM sustitutos ORDER BY prioridad").fetchall()
    if not filas:
        return False, set()
    cadena = sustitutos_oficiales.encadenar(sustitutos_oficiales.vecinos(
        (r["part_norm"], r["sustituto"], r["sustituto_norm"], r["prioridad"]) for r in filas), parte)
    return True, {x["norm"] for x in cadena}


def _exigir_sustituto_oficial(conn, old: dict, changes: dict) -> None:
    """SOW 6.1.8: un sustituto (misma parte, fit y función; no lo aprueba Apple) solo sale del listado oficial. Cualquier
    otro SKU es un reemplazo (WUR, Upgrade o FG) y lo aprueba la ACM. Y al revés: un SKU del listado oficial no se manda a
    aprobar como reemplazo."""
    propuesta = changes.get("propuesta", old.get("propuesta"))
    sku = changes.get("sku_reemplazo", old.get("sku_reemplazo"))
    cambia = propuesta != old.get("propuesta") or sku != old.get("sku_reemplazo")
    if not sku or not cambia:
        return
    if propuesta in reemplazos.APRUEBA_CLIENTE:
        if norm_part(sku) in _oficiales(conn, norm_part(old.get("assembly")))[1]:
            raise GestionError(f"{sku} es un sustituto oficial de {old.get('assembly')}: no necesita aprobación de Apple. "
                               "Propóngalo como «Sustituto».", 422)
        return
    if propuesta != "Sustituto":
        return
    parte, sn = norm_part(old.get("assembly")), norm_part(sku)
    if sn == parte:
        return
    listado, oficiales = _oficiales(conn, parte)
    oficial = sn in oficiales
    if not listado:
        raise GestionError("Cargue el listado oficial de sustitutos (pestaña Cargas) antes de proponer un sustituto.", 409)
    if not oficial:
        raise GestionError(f"{sku} no está en el listado oficial de sustitutos de {old.get('assembly')}: es un reemplazo "
                           "(WUR, Upgrade o FG) y lo aprueba la ACM.", 422)


def _exigir_reemplazo_valido(conn, old: dict, changes: dict) -> None:
    """Reglas de la ACM sobre el SKU elegido: FG no es una parte de servicio y, en Logic Board, el WUR es del mismo color."""
    if not any(k in changes and changes[k] != old.get(k) for k in ("sku_reemplazo", "propuesta", "reemplazo_tipo")):
        return
    nuevo = {**old, **changes}
    sku = nuevo.get("sku_reemplazo")
    solucion = solucion_con_aprobacion(nuevo.get("option_jenny"), nuevo.get("propuesta"))
    if not sku or not solucion:
        return
    ctx = contexto.Context(conn)
    cliente = next((e for e in (leer_equipo(old.get(k), cortable=k == "material_desc")
                                for k in ("product_description", "material_desc", "description")) if e), None)
    desc_sku = correos_apple._descripcion(conn, ctx, sku) or (ctx.fg.get(sku.strip().upper()) or {}).get("descripcion")
    mal = color_distinto(cliente, leer_equipo(desc_sku))
    cambia_color = (solucion == "Upgrade" and nuevo.get("reemplazo_tipo") == "Cambio de color") or bool(mal and solucion != "FG")
    if cambia_color and not es_unidad_completa(desc_sku):
        detalle = f"«{desc_sku}» es una pieza" if desc_sku else "no hay descripción para confirmarlo"
        raise GestionError(f"Un cambio de color solo aplica a una unidad completa, y en {sku} {detalle}.", 422)
    # Lo que no está en la lista de sustitutos es un reemplazo: una unidad completa, nunca otra pieza.
    fg_de_lista = solucion == "FG" and sku.strip().upper() in ctx.fg
    if not fg_de_lista and es_pieza(desc_sku):
        raise GestionError(f"«{desc_sku}» es una pieza. Un reemplazo debe ser una unidad completa; una pieza solo sirve "
                           "si está en la lista de sustitutos.", 422)
    if not es_logic_board(ctx.descripcion(old.get("assembly")), old.get("description")):
        return
    if solucion == "FG" and PART_RE.fullmatch(sku):
        raise GestionError(f"{sku} es una parte de servicio, no un FG: propóngalo como WUR.", 422)
    if solucion == "FG":
        return
    if mal:
        raise GestionError(f"El equipo del cliente es {mal[0]} y {sku} es {mal[1]}. En Logic Board el WUR debe ser "
                           "del mismo color.", 422)


def _problema_gsx(old: dict, changes: dict):
    """No se finaliza un WUR o Upgrade sin la línea de CSS en GSX y la original en PNS."""
    sale = changes.get("finalizado") or changes.get("estado") in CON_DESPACHO
    if not sale or old.get("finalizado"):
        return None
    falta = reemplazos.falta_gsx({**old, **changes})
    return f"No se puede despachar el reemplazo: {falta}." if falta else None


def _problema_cierre(user, old: dict, changes: dict):
    """Por qué este cambio de estado no se puede hacer, según el caso esté finalizado o no."""
    estado = changes.get("estado")
    if not estado or estado == old["estado"]:
        return None
    if old.get("finalizado"):
        return None if estado in CON_DESPACHO else "El caso está finalizado: use «Reabrir caso»."
    if estado in CON_DESPACHO and user["role"] not in FINALIZAN:
        return "Solo atención al cliente, un supervisor o un administrador finaliza casos."
    return None


def _firmar(user, diff: dict) -> dict:
    if "finalizado" in diff:
        diff["finalizado_por"] = {"antes": None, "ahora": bloqueos.nombre_de(user)}
    return diff


# Clasificar el motivo o mover la ETA (casi siempre en lote) no es empezar a resolver el caso
NO_EMPIEZAN = {"motivo", "fecha_despacho", "eta_ingram", "eta_manual", "eta_anterior", "eta_causa", "eta_detalle", "eta_cambio_at"}


def _con_responsable(user, old: dict, diff: dict) -> dict:
    """El responsable es quien empezó a resolver el caso: lo pone el sistema con la primera edición y nadie lo escribe. Para
    pasarlo a otra persona, ella lo toma (`tomar`)."""
    if set(diff) - NO_EMPIEZAN and not old.get("responsable") and old["source_status"] == "abierto" and not old.get("finalizado"):
        diff = {**diff, "responsable": {"antes": None, "ahora": bloqueos.nombre_de(user)},
                "responsable_user": {"antes": old.get("responsable_user"), "ahora": user["username"]}}
    return diff


def registrar_pregunta(conn, user, key: str) -> None:
    """Se le preguntó al cliente si acepta el reemplazo: el caso pasa a «Por aprobar cliente»."""
    old = dict(conn.execute("SELECT * FROM cases WHERE key_notif=?", (key,)).fetchone())
    diff = calcular(old, {"cliente_enviado": today().isoformat()})
    guardar(conn, user, key, _con_responsable(user, old, diff), "pregunta al cliente")


def tomar(conn, user, key: str) -> None:
    """La persona pasa a ser la responsable del caso (por ejemplo, si quien lo empezó no está)."""
    row = conn.execute("SELECT * FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not row:
        raise GestionError("Caso no encontrado.", 404)
    if row["source_status"] != "abierto" or row["finalizado"]:
        raise GestionError("El caso ya no está pendiente.", 409)
    bloqueos.exigir(conn, user, key)
    nuevo = {"responsable": bloqueos.nombre_de(user), "responsable_user": user["username"]}
    guardar(conn, user, key, {k: {"antes": row[k], "ahora": v} for k, v in nuevo.items() if row[k] != v}, "tomó el caso")


def cambiar_caso(conn, user, key: str, body: dict) -> int:
    row = conn.execute("SELECT * FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not row:
        raise GestionError("Caso no encontrado.", 404)
    bloqueos.exigir(conn, user, key)
    old = dict(row)
    changes = normalizar(body)
    _exigir_motivo_fijo(user, old, changes)
    _exigir_miss(conn, user, old, changes)
    _exigir_sustituto_oficial(conn, old, changes)
    _exigir_reemplazo_valido(conn, old, changes)
    bloq = protegidas_bloqueadas(user, old, changes)
    if bloq:
        nombres = " y ".join(NOMBRE[f] for f in bloq)
        raise GestionError(f"La {nombres} ya está registrada. Para cambiarla, use «Solicitar cambio» y justifique; "
                           "un supervisor o administrador la aprueba.", 403)
    problema = _problema_cierre(user, old, changes)
    if problema:
        raise GestionError(problema, 403)
    problema = _problema_gsx(old, changes)
    if problema:
        raise GestionError(problema, 409)
    diff = _con_responsable(user, old, calcular(old, changes))
    guardar(conn, user, key, _firmar(user, diff))
    if any(k in diff for k in CAMPOS_RESERVA):
        if "sku_reemplazo" in diff or "propuesta" in diff:   # cambió el SKU o la solución: vale de nuevo la reserva automática
            conn.defer("UPDATE cases SET reserva_por=NULL WHERE key_notif=? AND reserva_por IN (?, ?)",
                       (key, reemplazos.LIBERADA, reemplazos.VENCIDA))
        reemplazos.sincronizar_reservas(conn, user)
    return len(diff)


# ---------------------------------------------------------------- finalizar y reabrir
def finalizar(conn, user, keys: list, dia: str = None) -> dict:
    """La pieza salió de verdad: guarda ese día y quién lo registró. Queda como tanda, así que se puede deshacer hoy."""
    hoy = today().isoformat()
    dia = fecha(dia, "fecha de salida") or hoy
    if dia > hoy:
        raise GestionError("La fecha de salida no puede ser futura. La fecha comprometida va en «Fecha de despacho».", 422)
    unicas = list(dict.fromkeys(keys))
    if not unicas:
        raise GestionError("No hay casos seleccionados.", 422)
    if len(unicas) > 2000:
        raise GestionError("Máximo 2.000 casos por tanda.", 422)
    en_uso = bloqueos.de_otros(conn, user, unicas)
    hechos, omitidos = [], []
    for key in unicas:
        row = conn.execute("SELECT * FROM cases WHERE key_notif=?", (key,)).fetchone()
        old = dict(row) if row else None
        motivo = ("no existe" if not old else f"lo tiene abierto {en_uso[key]}" if key in en_uso
                  else f"ya estaba finalizado ({old['finalizado']})" if old.get("finalizado")
                  else _problema_gsx(old, {"finalizado": dia}))
        if motivo:
            omitidos.append({"key": key, "motivo": motivo})
            continue
        cambios = {"finalizado": dia}
        if old["estado"] not in CON_DESPACHO:
            cambios["estado"] = "Despachado"
        diff = _firmar(user, calcular(old, cambios))
        hechos.append({"key": key, "diff": diff})
    lid = None
    if hechos:
        cur = conn.execute("INSERT INTO lotes(at, user_id, username, cambios, casos) VALUES(?,?,?,?,?)",
                           (now_iso(), user["id"], user["username"], json.dumps({"finalizado": dia}), json.dumps(hechos, ensure_ascii=False)))
        lid = cur.lastrowid
        for h in hechos:
            guardar(conn, user, h["key"], h["diff"], f"finalizar #{lid}")
        reemplazos.sincronizar_reservas(conn, user)
    return {"id": lid, "finalizados": len(hechos), "omitidos": omitidos}


def reabrir(conn, user, key: str) -> None:
    row = conn.execute("SELECT * FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not row:
        raise GestionError("Caso no encontrado.", 404)
    old = dict(row)
    if not old.get("finalizado"):
        raise GestionError("El caso no está finalizado.", 409)
    bloqueos.exigir(conn, user, key)
    ahora = {"finalizado": None, "finalizado_por": None, "estado": "Recibido" if old["fecha_recepcion"] else "En gestión"}
    guardar(conn, user, key, {k: {"antes": old[k], "ahora": v} for k, v in ahora.items() if old[k] != v}, "reabrir caso")
    reemplazos.sincronizar_reservas(conn, user)


# ---------------------------------------------------------------- solicitudes de cambio de fecha
def _causa_del_caso(conn, key: str) -> str:
    """Causa que sugiere el punto en que va el caso: para las solicitudes que se pidieron sin elegir una."""
    ctx = contexto.Context(conn)
    row = conn.execute("SELECT * FROM cases WHERE key_notif=?", (key,)).fetchone()
    return eta.causa_sugerida(contexto.enrich(dict(row), ctx), ctx)[0]


def solicitar(conn, user, key: str, campo: str, valor_nuevo, motivo: str, causa: str = None) -> int:
    if causa and causa not in CAUSAS_ETA:
        raise GestionError("Causa del cambio de ETA no válida.", 422)
    if campo not in PROTEGIDAS:
        raise GestionError("Solo se solicitan cambios de la fecha de recepción o de despacho.", 422)
    row, pendiente = conn.select_many([
        ("SELECT * FROM cases WHERE key_notif=?", (key,)),
        ("SELECT 1 x FROM solicitudes_fecha WHERE key_notif=? AND campo=? AND estado='Pendiente'", (key, campo)),
    ])
    if not row:
        raise GestionError("Caso no encontrado.", 404)
    actual = row[0][campo]
    nuevo = fecha(valor_nuevo, campo)
    motivo = (motivo or "").strip()
    if not actual:
        raise GestionError(f"El caso no tiene {NOMBRE[campo]}: regístrela directamente.", 409)
    if nuevo == actual:
        raise GestionError("La fecha nueva es igual a la actual.", 422)
    if len(motivo) < 10:
        raise GestionError("Explique el motivo del cambio (al menos 10 caracteres).", 422)
    if campo == "fecha_despacho" and nuevo and nuevo > (row[0]["eta_ingram"] or actual) and not causa:
        raise GestionError("Indique la causa del cambio de la ETA.", 422)
    bloqueos.exigir(conn, user, key)
    if pendiente:
        raise GestionError("Ya hay una solicitud pendiente para esta fecha.", 409)
    cur = conn.execute(
        """INSERT INTO solicitudes_fecha(key_notif, campo, valor_actual, valor_nuevo, motivo, solicitado_por, solicitado_at, causa)
           VALUES(?,?,?,?,?,?,?,?)""", (key, campo, actual, nuevo, motivo[:500], user["username"], now_iso(), causa))
    audit(conn, user, "solicitud_fecha", key, {"id": cur.lastrowid, "campo": campo, "antes": actual, "ahora": nuevo, "motivo": motivo[:200]})
    return cur.lastrowid


def _consulta_solicitudes(estado: str = None, key: str = None, dias: int = 30):
    sql, args = "SELECT s.*, c.list_name, c.assembly FROM solicitudes_fecha s LEFT JOIN cases c ON c.key_notif=s.key_notif WHERE 1=1", []
    if estado:
        sql += " AND s.estado=?"
        args.append(estado)
    if key:
        sql += " AND s.key_notif=?"
        args.append(key)
    elif not estado or estado != "Pendiente":
        sql += " AND s.solicitado_at >= ?"
        args.append((today() - timedelta(days=dias)).isoformat())
    return sql + " ORDER BY s.id DESC", args


def solicitudes(conn, estado: str = None, key: str = None, dias: int = 30) -> list:
    return [dict(r) for r in conn.execute(*_consulta_solicitudes(estado, key, dias))]


def resolver(conn, admin, sid: int, aprobar: bool, respuesta: str) -> None:
    s = conn.execute("SELECT * FROM solicitudes_fecha WHERE id=?", (sid,)).fetchone()
    if not s:
        raise GestionError("Solicitud no encontrada.", 404)
    if s["estado"] != "Pendiente":
        raise GestionError(f"La solicitud ya está {s['estado'].lower()}.", 409)
    respuesta = (respuesta or "").strip()[:500] or None
    if not aprobar and not respuesta:
        raise GestionError("Indique por qué se rechaza.", 422)
    if aprobar:
        old = dict(conn.execute("SELECT * FROM cases WHERE key_notif=?", (s["key_notif"],)).fetchone())
        diff = {s["campo"]: {"antes": old[s["campo"]], "ahora": s["valor_nuevo"]}} if old[s["campo"]] != s["valor_nuevo"] else {}
        if diff and s["campo"] == "fecha_despacho" and s["valor_nuevo"]:       # la ETA Ingram cambia con su justificación
            causa = s["causa"] if s["causa"] in CAUSAS_ETA else _causa_del_caso(conn, s["key_notif"])   # solicitudes sin causa
            diff = calcular(old, {"fecha_despacho": s["valor_nuevo"], "eta_causa": causa, "eta_detalle": s["motivo"]})
        guardar(conn, admin, s["key_notif"], diff, f"solicitud #{sid} de {s['solicitado_por']}: {s['motivo'][:120]}")
    conn.defer("UPDATE solicitudes_fecha SET estado=?, resuelto_por=?, resuelto_at=?, respuesta=? WHERE id=?",
               ("Aprobada" if aprobar else "Rechazada", admin["username"], now_iso(), respuesta, sid))
    audit(conn, admin, "solicitud_resuelta", s["key_notif"], {"id": sid, "aprobada": aprobar, "respuesta": respuesta})


# ---------------------------------------------------------------- avisos
def avisos(conn, user) -> dict:
    consultas = [_consulta_solicitudes(dias=7)]
    if user["role"] in APROBADORES:
        consultas.append(_consulta_solicitudes("Pendiente"))
    filas = conn.select_many(consultas)
    out = {"solicitudes": [dict(r) for r in filas[1]] if len(filas) > 1 else [],
           "mis_solicitudes": [dict(s) for s in filas[0] if s["solicitado_por"] == user["username"] and s["estado"] != "Pendiente"]}
    out["guias_reportar"] = guias_reportar.listar(conn)       # guías con EDD y estado no oportuno: hay que reportarlas
    out["seguimiento"] = notificaciones.listar(conn, user)    # los pasos que le tocan a quien empezó cada caso
    if user["role"] in EDITORES:
        r = a_miami.listar(conn)
        out["a_miami"] = len(r["por_cancelar"]) + len(r["volver_a_crear"])      # contador de la pestaña, no suma en la campana
    out["total"] = len(out["solicitudes"]) + len(out["guias_reportar"]) + len(out["seguimiento"])
    return out


# ---------------------------------------------------------------- selección múltiple
def _del_letrero(conn, tipo: str, keys: list) -> dict:
    """La solución del letrero para cada caso: {caso: (cambios, None)} o {caso: (None, por qué no)}. Las unidades se
    reparten entre los casos elegidos, los más antiguos primero, para no proponer la misma pieza dos veces."""
    ctx = contexto.Context(conn)
    casos = {c["key_notif"]: c for c in contexto.load_cases(conn, ctx)}
    usadas = {}
    for r in conn.execute("SELECT reserva_sku FROM cases WHERE reserva_sku IS NOT NULL AND source_status='abierto'"):
        k = ("inventario", norm_part(r["reserva_sku"]))
        usadas[k] = usadas.get(k, 0) + 1
    libres_color = {x["parte"]: x["libres"] for x in ctx.equipos_libres}

    def tomar(fuente, parte, hay):
        k = (fuente, norm_part(parte))
        if usadas.get(k, 0) >= hay:
            return False
        usadas[k] = usadas.get(k, 0) + 1
        return True

    out = {}
    for key in sorted(keys, key=lambda k: ((casos.get(k) or {}).get("created_on") or "9999", k)):
        c = casos.get(key)
        if not c or not c["pendiente"]:
            out[key] = (None, "no está pendiente")
        elif c.get("sku_reemplazo") or c.get("propuesta") not in (None, "", "Mantener"):
            out[key] = (None, f"ya tiene cambio de solución ({c.get('propuesta') or c.get('sku_reemplazo')})")
        elif tipo == "__ceva__":
            ok = c.get("ceva") and not c.get("fecha_recepcion")
            out[key] = ({"propuesta": "CEVA Colombia"}, None) if ok else (None, "CEVA no tiene unidades para este caso")
        elif tipo == "__color__":
            parte = next((p for p in c.get("cambio_color") or [] if tomar("color", p, libres_color.get(p, 0))), None)
            out[key] = ({"propuesta": "WUR", "sku_reemplazo": parte}, None) if parte else (None, "sin otro color libre")
        elif c.get("inventario") and c["inventario"].get("via") == "sustituto":
            # La unidad que se le asignó es de un sustituto oficial: ya es suya, no se reparte con los demás casos elegidos
            out[key] = ({"propuesta": "Sustituto", "sku_reemplazo": c["sustituto_asignado"]}, None)
        elif c.get("inventario"):
            out[key] = (None, "ya tiene unidad propia de la parte pedida")
        else:
            subs = c.get("sustitutos_disponibles") or []
            parte = None
            for fuente in ("inventario", "ceva", "transito", "open_orders"):      # primero lo que está más cerca
                parte = next((x["parte"] for x in subs
                              if x[fuente] and tomar(fuente, x["parte"], len(keys) if fuente == "open_orders" else x[fuente])), None)
                if parte:
                    break
            out[key] = ({"propuesta": "Sustituto", "sku_reemplazo": parte}, None) if parte else (None, "sin sustituto disponible")
    return out


def _plan(conn, user, keys: list, cambios: dict):
    sugerido = cambios.get("motivo") == SUGERIDO
    letrero = cambios.get("propuesta") if cambios.get("propuesta") in DEL_LETRERO else None
    cambios = normalizar({k: v for k, v in cambios.items() if k in CAMPOS_LOTE
                          and not (sugerido and k == "motivo") and not (letrero and k == "propuesta")})
    sugeridos = ({c["key_notif"]: c["motivo_sugerido"] for c in contexto.load_cases(conn, contexto.Context(conn))}
                 if sugerido else {})
    unicas = list(dict.fromkeys(keys))
    existentes = {}
    for i in range(0, len(unicas), 500):
        parte = unicas[i:i + 500]
        for r in conn.execute(f"SELECT * FROM cases WHERE key_notif IN ({','.join('?' * len(parte))})", parte):
            existentes[r["key_notif"]] = dict(r)
    soluciones = _del_letrero(conn, letrero, unicas) if letrero else {}
    plan, omitidos = [], []
    en_uso = bloqueos.de_otros(conn, user, unicas)
    for key in unicas:
        old = existentes.get(key)
        if old is None:
            omitidos.append({"key": key, "motivo": "no existe"})
            continue
        if key in en_uso:
            omitidos.append({"key": key, "motivo": f"lo tiene abierto {en_uso[key]}"})
            continue
        propios = dict(cambios)
        bloq = protegidas_bloqueadas(user, old, propios)
        for f in bloq:
            propios.pop(f)
            omitidos.append({"key": key, "motivo": f"{NOMBRE[f]} ya registrada ({old[f]}); requiere solicitud"})
        problema = _problema_cierre(user, old, propios) or _problema_gsx(old, propios)
        if problema:
            propios.pop("estado")
            omitidos.append({"key": key, "motivo": problema})
        if sugerido:
            if sugeridos.get(key):
                propios["motivo"] = sugeridos[key]
            else:
                omitidos.append({"key": key, "motivo": "no tiene motivo sugerido"})
        if letrero:
            solucion, por_que = soluciones[key]
            if solucion:
                propios.update(normalizar(solucion))
            else:
                omitidos.append({"key": key, "motivo": por_que})
        try:
            _exigir_reemplazo_valido(conn, old, propios)
        except GestionError as exc:
            propios.pop("propuesta", None)
            propios.pop("sku_reemplazo", None)
            omitidos.append({"key": key, "motivo": str(exc)})
        try:
            _exigir_motivo_fijo(user, old, propios)
            _exigir_miss(conn, user, old, propios)
        except GestionError as exc:
            propios.pop("motivo")
            omitidos.append({"key": key, "motivo": str(exc)})
        try:
            diff = _firmar(user, calcular(old, propios))
        except GestionError as exc:                      # «Aprobado» en un caso que no es WUR, Upgrade ni FG, o ETA sin causa
            omitidos.append({"key": key, "motivo": str(exc)})
            diff = {}
            for quitar in (("estado",), ("fecha_despacho", "eta_causa", "eta_detalle"), ("estado", "fecha_despacho", "eta_causa", "eta_detalle")):
                try:
                    diff = _firmar(user, calcular(old, {k: v for k, v in propios.items() if k not in quitar}))
                    break
                except GestionError:
                    continue
        diff = _con_responsable(user, old, diff)
        plan.append({"key": key, "tienda": old["list_name"], "parte": old["assembly"], "diff": diff})
    if sugerido:
        cambios["motivo"] = "el sugerido"
    if letrero:
        cambios["propuesta"] = DEL_LETRERO[letrero]
    return cambios, plan, omitidos


def lote_vista_previa(conn, user, keys: list, cambios: dict, comentario: str = None) -> dict:
    if not keys:
        raise GestionError("No hay casos seleccionados.", 422)
    if len(keys) > 2000:
        raise GestionError("Máximo 2.000 casos por tanda.", 422)
    cambios, plan, omitidos = _plan(conn, user, keys, cambios)
    if not cambios and not (comentario or "").strip():
        raise GestionError("Indique al menos un cambio o un comentario.", 422)
    return {"casos": len(plan), "con_cambios": sum(1 for p in plan if p["diff"]),
            "sin_cambios": sum(1 for p in plan if not p["diff"]), "omitidos": omitidos,
            "detalle": plan[:300], "comentario": bool((comentario or "").strip())}


def lote_aplicar(conn, user, keys: list, cambios: dict, comentario: str = None, visibilidad: str = "interno") -> dict:
    cambios, plan, omitidos = _plan(conn, user, keys, cambios)
    comentario = (comentario or "").strip()[:2000]
    if visibilidad not in ("interno", "compartido"):
        raise GestionError("Visibilidad no válida.", 422)
    now = now_iso()
    cur = conn.execute("INSERT INTO lotes(at, user_id, username, cambios, casos) VALUES(?,?,?,?,?)",
                       (now, user["id"], user["username"], json.dumps({**cambios, "comentario": comentario or None}, ensure_ascii=False), "[]"))
    lid = cur.lastrowid
    hechos = []
    for p in plan:
        if p["diff"]:
            guardar(conn, user, p["key"], p["diff"], f"selección múltiple #{lid}")
            hechos.append({"key": p["key"], "diff": p["diff"]})
        if comentario:
            conn.defer("INSERT INTO comments(key_notif, user_id, username, at, text, visibilidad) VALUES(?,?,?,?,?,?)",
                       (p["key"], user["id"], user["username"], now, f"{comentario} (selección múltiple #{lid})", visibilidad))
    coment_ids = []
    if comentario and plan:
        coment_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM comments WHERE user_id=? AND at=? AND text=? ORDER BY id",
            (user["id"], now, f"{comentario} (selección múltiple #{lid})"))]
    conn.defer("UPDATE lotes SET casos=?, comentarios=? WHERE id=?",
               (json.dumps(hechos, ensure_ascii=False), json.dumps(coment_ids), lid))
    audit(conn, user, "lote", str(lid), {"casos": len(plan), "con_cambios": len(hechos), "comentarios": len(coment_ids),
                                         "omitidos": len(omitidos)})
    if any(k in h["diff"] for h in hechos for k in CAMPOS_RESERVA):
        reemplazos.sincronizar_reservas(conn, user)
    return {"id": lid, "con_cambios": len(hechos), "comentarios": len(coment_ids), "omitidos": omitidos}


def lotes_del_dia(conn, user) -> list:
    hoy = today().isoformat()
    filas = conn.execute("SELECT * FROM lotes WHERE LEFT(at, 10)=? ORDER BY id DESC", (hoy,))
    out = []
    for r in filas:
        if user["role"] not in APROBADORES and r["user_id"] != user["id"]:
            continue
        out.append({"id": r["id"], "at": r["at"], "username": r["username"], "cambios": json.loads(r["cambios"]),
                    "casos": len(json.loads(r["casos"])), "comentarios": len(json.loads(r["comentarios"] or "[]")),
                    "deshecho_at": r["deshecho_at"], "deshecho_por": r["deshecho_por"]})
    return out


def lote_deshacer(conn, user, lid: int) -> dict:
    r = conn.execute("SELECT * FROM lotes WHERE id=?", (lid,)).fetchone()
    if not r:
        raise GestionError("Tanda no encontrada.", 404)
    if r["deshecho_at"]:
        raise GestionError("Esa tanda ya se deshizo.", 409)
    if user["role"] not in APROBADORES and r["user_id"] != user["id"]:
        raise GestionError("Solo quien aplicó la tanda, un supervisor o un administrador puede deshacerla.", 403)
    if r["at"][:10] != today().isoformat():
        raise GestionError("Solo se puede deshacer el mismo día.", 409)
    hechos = json.loads(r["casos"])
    actuales = {}
    claves = [h["key"] for h in hechos]
    for i in range(0, len(claves), 500):
        parte = claves[i:i + 500]
        for row in conn.execute(f"SELECT * FROM cases WHERE key_notif IN ({','.join('?' * len(parte))})", parte):
            actuales[row["key_notif"]] = dict(row)
    revertidos, saltados = 0, 0
    for h in hechos:
        cur = actuales.get(h["key"])
        if not cur:
            continue
        diff = {}
        for campo, v in h["diff"].items():
            if campo == "motivo":                     # el motivo no se edita: deshacer la tanda no lo quita
                continue
            if cur[campo] == v["ahora"]:              # no se toca lo que alguien cambió después
                diff[campo] = {"antes": v["ahora"], "ahora": v["antes"]}
            else:
                saltados += 1
        if diff:
            guardar(conn, user, h["key"], diff, f"deshacer selección múltiple #{lid}")
            revertidos += 1
    ids = json.loads(r["comentarios"] or "[]")       # los comentarios no se borran (bitácora): quedan
    conn.defer("UPDATE lotes SET deshecho_at=?, deshecho_por=? WHERE id=?", (now_iso(), user["username"], lid))
    audit(conn, user, "lote_deshecho", str(lid), {"casos": revertidos, "campos_saltados": saltados})
    reemplazos.sincronizar_reservas(conn, user)
    return {"casos": revertidos, "campos_saltados": saltados, "comentarios_quedan": len(ids)}
