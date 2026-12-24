"""Reglas de la gestión del equipo sobre un caso: validación, fechas protegidas y cambios automáticos entre campos."""
from datetime import date

from .calendario import Calendar, iso, today
from .catalogos import APROBACION_KAM, CAUSAS_ETA, ESTADOS, ESTADOS_FG, ETA_ADELANTADA, ETA_OTRA, MOTIVOS, PROPUESTAS, TIPOS_UPGRADE
from .partes import APRUEBA_CLIENTE as REEMPLAZOS, solucion_con_aprobacion
from .errores import GestionError

PROTEGIDAS = ("fecha_recepcion", "fecha_despacho")
NOMBRE = {"fecha_recepcion": "fecha de recepción", "fecha_despacho": "fecha de despacho"}
CAMPOS_LOTE = ("estado", "responsable", "fecha_recepcion", "fecha_despacho", "novedad_despacho", "propuesta", "aprobacion_kam", "motivo",
               "eta_causa", "eta_detalle")
SUGERIDO = "__sugerido__"             # en la selección múltiple: a cada caso, su motivo sugerido
# En la selección múltiple: a cada caso, la solución de su letrero (con su propia parte)
DEL_LETRERO = {"__sustituto__": "Sustituto de cada caso", "__color__": "WUR con el color libre de cada caso",
               "__ceva__": "CEVA Colombia (donde CEVA la tiene)"}
# Estados en los que el caso aún no llegó: al registrar la recepción pasan a "Recibido".
PRE_RECEPCION = ("Nuevo", "En gestión", "Aprobado", *ESTADOS_FG, "En tránsito por Miami")
APROBADO = "Aprobado"                 # la ACM aprobó el WUR, Upgrade o FG; va siempre a la par de aprobacion_kam
# Estados que suponen que el repuesto ya salió: elegirlos finaliza el caso (igual que el botón «Finalizar caso»).
CON_DESPACHO = ("Despachado", "Entregado")


def fecha(valor, campo):
    if valor in (None, ""):
        return None
    try:
        return date.fromisoformat(str(valor)[:10]).isoformat()
    except ValueError:
        raise GestionError(f"Fecha no válida en {campo}.", 422)


def normalizar(changes: dict) -> dict:
    out = dict(changes)
    if "estado" in out and out["estado"] not in ESTADOS:
        raise GestionError("Estado no válido.", 422)
    if "aprobacion_kam" in out and out["aprobacion_kam"] not in APROBACION_KAM:
        raise GestionError("Valor de aprobación no válido.", 422)
    if "propuesta" in out and (out["propuesta"] or "") not in PROPUESTAS:
        raise GestionError("Propuesta no válida.", 422)
    for f in ("fecha_recepcion", "fecha_despacho"):
        if f in out:
            out[f] = fecha(out[f], f)
    if "responsable" in out:
        out["responsable"] = (out["responsable"] or "").strip()[:80] or None
    if "novedad_despacho" in out:
        out["novedad_despacho"] = (out["novedad_despacho"] or "").strip()[:500] or None
    if "propuesta" in out:
        out["propuesta"] = out["propuesta"] or None
    if "reemplazo_tipo" in out and (out["reemplazo_tipo"] or "") not in ["", *TIPOS_UPGRADE]:
        raise GestionError("Tipo de reemplazo no válido.", 422)
    if "reemplazo_tipo" in out:
        out["reemplazo_tipo"] = out["reemplazo_tipo"] or None
    if "motivo" in out and (out["motivo"] or "") not in ["", *MOTIVOS]:
        raise GestionError("Motivo no válido.", 422)
    if "motivo" in out:
        out["motivo"] = out["motivo"] or None
    if "confirmacion_cliente" in out and out["confirmacion_cliente"] not in APROBACION_KAM:
        raise GestionError("Valor de confirmación no válido.", 422)
    if "sku_reemplazo" in out:
        out["sku_reemplazo"] = (out["sku_reemplazo"] or "").strip().upper()[:60] or None
    for f in ("css_linea", "pns", "sap_editado"):
        if f in out:
            out[f] = fecha(out[f], f)
    if "justificacion_subs" in out:
        out["justificacion_subs"] = (out["justificacion_subs"] or "").strip()[:500] or None
    if "eta_causa" in out:
        out["eta_causa"] = out["eta_causa"] or None
        if out["eta_causa"] and out["eta_causa"] not in CAUSAS_ETA:
            raise GestionError("Causa del cambio de ETA no válida.", 422)
    if "eta_detalle" in out:
        out["eta_detalle"] = (out["eta_detalle"] or "").strip()[:500] or None
    if "dispatch_id" in out:
        out["dispatch_id"] = (out["dispatch_id"] or "").strip().upper()[:40] or None
    return out


def protegidas_bloqueadas(user, old: dict, changes: dict) -> list:
    """Fechas que este usuario no puede cambiar porque ya estaban registradas (admin y supervisor sí pueden)."""
    if user["role"] in ("admin", "supervisor"):
        return []
    return [f for f in PROTEGIDAS if f in changes and old[f] and changes[f] != old[f]]


def _eta_ingram(old: dict, changes: dict) -> None:
    """La fecha de despacho que pone una persona es la nueva ETA Ingram: no puede ser pasada y, si la atrasa, lleva su causa."""
    causa, detalle = changes.pop("eta_causa", None), changes.pop("eta_detalle", None)
    if causa == ETA_OTRA and not detalle:
        raise GestionError("Explique en el detalle por qué cambió la ETA.", 422)
    nueva = changes.get("fecha_despacho")
    if nueva and nueva != old.get("fecha_despacho") and not (changes.get("finalizado") or old.get("finalizado")):
        if nueva < today().isoformat():
            raise GestionError("La fecha de despacho no puede quedar en el pasado. Si la pieza ya salió, finalice el caso.", 422)
        nueva = iso(Calendar().first_business_from(date.fromisoformat(nueva)))
        actual = old.get("eta_ingram") or old.get("fecha_despacho")
        if actual and nueva > actual and not causa:
            raise GestionError(f"La ETA Ingram pasa del {actual} al {nueva}: indique la causa del cambio.", 422)
        if actual and nueva != actual:
            changes.update(eta_anterior=actual, eta_causa=causa if nueva > actual else ETA_ADELANTADA, eta_detalle=detalle,
                           eta_cambio_at=today().isoformat())
        changes.update(eta_ingram=nueva, eta_manual=1)
    elif causa and old.get("eta_anterior"):                 # solo corrige la justificación del último cambio
        changes.update(eta_causa=causa, eta_detalle=detalle)


def calcular(old: dict, changes: dict) -> dict:
    """Reglas automáticas entre campos. Devuelve el diff {campo: {antes, ahora}}."""
    changes = dict(changes)
    hoy = today().isoformat()
    # Elegir «Aprobado» registra la aprobación de la ACM (el formulario siempre envía la aprobación, aunque no se toque)
    if changes.get("estado") == APROBADO and old["estado"] != APROBADO:
        if not solucion_con_aprobacion(changes.get("option_jenny", old.get("option_jenny")), changes.get("propuesta", old["propuesta"])):
            raise GestionError("«Aprobado» solo aplica a WUR, Upgrade o FG.", 422)
        if changes.get("aprobacion_kam", old["aprobacion_kam"]) == old["aprobacion_kam"]:
            changes["aprobacion_kam"] = "Aprobada"
    # «Esperando compra» y «Compra enviada»: solo un FG que la ACM ya aprobó
    if changes.get("estado") in ESTADOS_FG and changes["estado"] != old["estado"]:
        if solucion_con_aprobacion(changes.get("option_jenny", old.get("option_jenny")), changes.get("propuesta", old["propuesta"])) != "FG":
            raise GestionError(f"«{changes['estado']}» solo aplica a FG.", 422)
        if changes.get("aprobacion_kam", old["aprobacion_kam"]) != "Aprobada":
            raise GestionError(f"«{changes['estado']}» requiere que la ACM haya aprobado el FG.", 422)
    if changes.get("estado") in CON_DESPACHO and not (changes.get("finalizado") or old.get("finalizado")):
        changes["finalizado"] = hoy
    if changes.get("finalizado") and not (changes.get("fecha_despacho") or old["fecha_despacho"]):
        changes["fecha_despacho"] = changes["finalizado"]
    if changes.get("estado") == "Recibido" and not (changes.get("fecha_recepcion") or old["fecha_recepcion"]):
        changes["fecha_recepcion"] = hoy
    sin_cambio_estado = changes.get("estado", old["estado"]) == old["estado"]   # el formulario siempre envía el estado
    if changes.get("fecha_recepcion") and not old["fecha_recepcion"] and sin_cambio_estado and old["estado"] in PRE_RECEPCION:
        changes["estado"] = "Recibido"
    # El formulario envía todos los campos: una confirmación sin tocar no cuenta como decisión de quien edita
    if "confirmacion_cliente" in changes and changes["confirmacion_cliente"] == (old.get("confirmacion_cliente") or "No requiere"):
        del changes["confirmacion_cliente"]
    nueva = changes.get("propuesta")
    if nueva in REEMPLAZOS and nueva != old["propuesta"]:      # proponer un reemplazo pide la aprobación de la ACM
        if changes.get("aprobacion_kam", old["aprobacion_kam"]) == old["aprobacion_kam"] and old["aprobacion_kam"] in (None, "No requiere", "Rechazada"):
            changes["aprobacion_kam"] = "Pendiente"
        if changes.get("estado", old["estado"]) in ("Nuevo", "En gestión"):
            changes["estado"] = "En autorización"
        if "confirmacion_cliente" not in changes and (old.get("confirmacion_cliente") or "No requiere") in ("No requiere", "Rechazada"):
            changes["confirmacion_cliente"] = "Pendiente"      # el cliente de la tienda también debe aceptarlo
    if "propuesta" in changes and nueva != old["propuesta"]:
        antes = solucion_con_aprobacion(old.get("option_jenny"), old["propuesta"])
        ahora = solucion_con_aprobacion(old.get("option_jenny"), nueva)
        if antes != ahora and "confirmacion_cliente" not in changes and (ahora or old.get("confirmacion_cliente")):
            changes["confirmacion_cliente"] = "Pendiente" if ahora else "No requiere"   # lo que dijo era sobre la anterior
        if antes and not ahora:        # la solución ya no necesita aprobación (p. ej. sustituto oficial o Miami)
            if changes.get("aprobacion_kam", old["aprobacion_kam"]) == "Pendiente":
                changes["aprobacion_kam"] = "No requiere"
            if changes.get("estado", old["estado"]) in ("En autorización", APROBADO, *ESTADOS_FG):
                changes["estado"] = "En gestión"
        if ahora and ahora != "FG" and changes.get("estado", old["estado"]) in ESTADOS_FG:
            changes["estado"] = APROBADO      # dejó de ser FG: ya no hay equipo por comprar
    if changes.get("estado") == "En autorización" and "aprobacion_kam" not in changes:
        changes["aprobacion_kam"] = "Pendiente"
    if "aprobacion_kam" in changes and changes["aprobacion_kam"] != old["aprobacion_kam"]:
        if changes["aprobacion_kam"] == "Pendiente":
            changes["kam_solicitado"], changes["kam_respuesta"], changes["kam_enviado"] = hoy, None, None
        elif changes["aprobacion_kam"] in ("Aprobada", "Rechazada"):
            changes["kam_respuesta"] = hoy
    # Cambiar el SKU mientras se espera a la ACM obliga a pedirle de nuevo la aprobación
    if ("sku_reemplazo" in changes and changes["sku_reemplazo"] != old.get("sku_reemplazo")
            and changes.get("aprobacion_kam", old["aprobacion_kam"]) == "Pendiente"):
        changes["kam_enviado"] = None
    # Otro SKU después de aprobado: la ACM y el cliente aprobaron otra pieza, hay que pedirlo de nuevo
    if old.get("sku_reemplazo") and "sku_reemplazo" in changes and changes["sku_reemplazo"] != old["sku_reemplazo"]:
        if (changes.get("propuesta", old.get("propuesta")) in REEMPLAZOS and old["aprobacion_kam"] == "Aprobada"
                and changes.get("aprobacion_kam", "Aprobada") == "Aprobada"):
            changes.update(aprobacion_kam="Pendiente", kam_solicitado=hoy, kam_respuesta=None, kam_enviado=None,
                           confirmacion_cliente="Pendiente")
    # El estado sigue a la respuesta de la ACM, salvo que en el mismo cambio se haya elegido otro estado
    acm, estado = changes.get("aprobacion_kam", old["aprobacion_kam"]), changes.get("estado", old["estado"])
    if acm != old["aprobacion_kam"]:
        if acm == "Aprobada" and estado == old["estado"] and estado in ("Nuevo", "En gestión", "En cotización", "En autorización"):
            changes["estado"] = APROBADO
        elif acm != "Aprobada" and estado in (APROBADO, *ESTADOS_FG):
            changes["estado"] = "En autorización" if acm == "Pendiente" else "En gestión"
    if changes.get("estado") == "En cotización" and old["estado"] != "En cotización":
        changes["cotizacion_desde"] = hoy
    _eta_ingram(old, changes)
    # Otro SKU u otra solución: lo enviado a ALAC, lo hecho en GSX y en SAP era para el reemplazo anterior
    if any(k in changes and changes[k] != old.get(k) for k in ("sku_reemplazo", "propuesta")):
        for f in ("apple_enviado", "css_linea", "pns", "sap_editado"):
            if old.get(f):
                changes[f] = None
    return {k: {"antes": old.get(k), "ahora": v} for k, v in changes.items() if old.get(k) != v}


def recepcion(case: dict, fecha_llegada: str) -> dict:
    """Diff que deja un caso recibido (llegada de guía o compra en Miami), sin pisar una recepción ya registrada."""
    diff = {}
    if not case["fecha_recepcion"]:
        diff["fecha_recepcion"] = {"antes": None, "ahora": fecha_llegada}
    if case["estado"] in PRE_RECEPCION:
        diff["estado"] = {"antes": case["estado"], "ahora": "Recibido"}
    return diff
