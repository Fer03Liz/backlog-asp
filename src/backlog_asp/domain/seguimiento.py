"""Seguimiento de la solución de un caso: en qué paso va un WUR, Upgrade o FG y qué pasa cuando la solución cambia.

ACM aprueba -> se le pregunta al cliente -> el cliente aprueba -> se monta en ALAC -> ALAC agrega la línea en GSX.
El paso sale de los datos registrados (no se escribe a mano), así el estado nunca dice algo distinto a lo que pasó.
"""
from .catalogos import (APROBADO_ACM, CIERRE_AUTO, CIERRE_MIAMI, EN_AUTORIZACION, EN_GSX, ESPERA_GSX, FLUJO, NUEVA_SOLUCION,
                        POR_ALAC, POR_CLIENTE)
from .partes import OPTION_SHORT, solucion_con_aprobacion

# Lo que se hizo para la solución anterior: con otra solución u otro SKU hay que volver a hacerlo
DE_LA_SOLUCION = ("cliente_enviado", "apple_enviado", "css_linea", "pns", "sap_editado", "compra_fg")
# Estados desde los que el sistema mueve el caso al paso que corresponde
MOVIBLES = ("Nuevo", "En gestión", NUEVA_SOLUCION, "En cotización", *FLUJO)


def solucion_efectiva(option_jenny, propuesta):
    """La solución por la que va el caso: la del equipo manda sobre la de Apple. None si está por definir."""
    if propuesta and propuesta != "Mantener":
        return propuesta
    corta = OPTION_SHORT.get(option_jenny or "", option_jenny)
    return corta if corta and corta != "Por definir" else None


def paso(c: dict):
    """Estado que le corresponde a un WUR, Upgrade o FG según lo registrado. None si la solución no pide aprobación."""
    if not solucion_con_aprobacion(c.get("option_jenny"), c.get("propuesta")):
        return None
    if "Rechazada" in (c.get("aprobacion_kam"), c.get("confirmacion_cliente")):
        return "En gestión"
    if c.get("aprobacion_kam") != "Aprobada":
        return EN_AUTORIZACION
    if c.get("css_linea"):
        return "Recibido" if c.get("fecha_recepcion") else EN_GSX
    if c.get("apple_enviado"):
        return ESPERA_GSX
    if c.get("confirmacion_cliente") == "Aprobada":
        return POR_ALAC
    return POR_CLIENTE if c.get("cliente_enviado") else APROBADO_ACM


def estado_sin_cierre(c: dict) -> str:
    """Estado de un caso que se había dado por despachado y volvió a aparecer."""
    return paso(c) or ("Recibido" if c.get("fecha_recepcion") else "En gestión")


def cambio_de_apple(old: dict, option, dia: str) -> dict:
    """Lo que cambia en el caso cuando el backlog trae otra solución ({} si la que vale sigue siendo la misma)."""
    antes, ahora = solucion_efectiva(old.get("option_jenny"), old.get("propuesta")), solucion_efectiva(option, old.get("propuesta"))
    if antes == ahora:
        return {}
    out = {}
    if ahora == "Miami":
        out.update(miami_desde=dia, venta_cancelada=None, venta_cancelada_por=None)
    pedia, pide = solucion_con_aprobacion(old.get("option_jenny"), old.get("propuesta")), solucion_con_aprobacion(option, old.get("propuesta"))
    if pedia:                                  # lo aprobado y lo enviado era para la solución anterior
        out.update({f: None for f in (*DE_LA_SOLUCION, "kam_enviado", "kam_respuesta") if old.get(f)})
        out.update(aprobacion_kam="Pendiente" if pide else "No requiere", confirmacion_cliente="Pendiente" if pide else "No requiere")
        if pide:
            out["kam_solicitado"] = dia
        if old.get("estado") in FLUJO:
            out["estado"] = EN_AUTORIZACION if pide else "En gestión"
    if antes and ahora and not old.get("fecha_recepcion"):
        out.update(estado=NUEVA_SOLUCION, solucion_anterior=antes, solucion_cambio_at=dia)
    return {k: v for k, v in out.items() if old.get(k) != v}


def al_salir(old: dict, dia: str) -> dict:
    """El caso dejó de aparecer en el backlog: queda despachado. Los de Miami los despachó Miami, no Ingram."""
    if old.get("finalizado"):
        return {}
    miami = solucion_efectiva(old.get("option_jenny"), old.get("propuesta")) == "Miami"
    return {"finalizado": dia, "finalizado_por": CIERRE_MIAMI if miami else CIERRE_AUTO, "estado": "Despachado"}


def al_volver(old: dict) -> dict:
    """Volvió a aparecer en el backlog: si lo había cerrado el sistema, se reabre donde iba. Lo que finalizó una persona se
    respeta (queda para revisar)."""
    if old.get("finalizado_por") not in (CIERRE_AUTO, CIERRE_MIAMI):
        return {}
    return {"finalizado": None, "finalizado_por": None, "estado": estado_sin_cierre({**old, "finalizado": None})}
