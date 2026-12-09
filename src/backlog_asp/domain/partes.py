"""Números de parte, guías y soluciones de Apple."""
import re

TRACKING_RE = re.compile(r"\b([A-Z]{3,6}\d{5,})\b")          # ACSP005752, GEOPA21555
PART_RE = re.compile(r"\b[A-Z]{0,3}\d{3}-\d{4,5}\b")         # 661-43656, LZ661-45268
PREFIX_RE = re.compile(r"^[A-Z]{1,3}(?=\d{3}-)")

OPTION_SHORT = {
    "In Transit": "In Transit",
    "Miami": "Miami",
    "OH": "OH",
    "FG": "FG",
    "WUR": "WUR",
    "To be Defined": "Por definir",
    "Substitute Upgrade or/and Color change": "Upgrade",
}


APRUEBA_CLIENTE = ("WUR", "Upgrade", "FG")     # soluciones que necesitan aprobación (ACM), vengan de Apple o del equipo


def cliente_conforme(solucion, confirmacion_cliente) -> bool:
    """El Upgrade exige que el cliente confirme; en FG (y WUR) solo si el equipo se lo pidió."""
    return confirmacion_cliente == "Aprobada" or (solucion != "Upgrade" and confirmacion_cliente in (None, "", "No requiere"))


def reemplazo_en_aprobacion(propuesta, aprobacion_kam, confirmacion_cliente) -> bool:
    """Reemplazo (WUR, Upgrade o FG) que aún espera a la ACM o a la confirmación del cliente: no se despacha ni se promete fecha."""
    return propuesta in APRUEBA_CLIENTE and (aprobacion_kam in ("Pendiente", "Rechazada")
                                             or confirmacion_cliente in ("Pendiente", "Rechazada")
                                             or (aprobacion_kam == "Aprobada" and not cliente_conforme(propuesta, confirmacion_cliente)))


def solucion_con_aprobacion(option_jenny, propuesta):
    """WUR, Upgrade o FG si el caso va por una de esas soluciones (la propuesta del equipo manda sobre la de Apple)."""
    if propuesta and propuesta != "Mantener":
        return propuesta if propuesta in APRUEBA_CLIENTE else None
    corta = OPTION_SHORT.get(option_jenny or "", option_jenny)
    return corta if corta in APRUEBA_CLIENTE else None


def norm_part(part) -> str:
    return PREFIX_RE.sub("", (part or "").strip().upper())


def parse_tracking(*texts) -> list:
    found = []
    for t in texts:
        for tok in TRACKING_RE.findall(t or ""):
            if tok not in found:
                found.append(tok)
    return found


def parse_parts(text, exclude=None) -> list:
    out = []
    for p in PART_RE.findall(text or ""):
        if p != exclude and p not in out:
            out.append(p)
    return out
