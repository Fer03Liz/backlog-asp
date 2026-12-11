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


# ---------------------------------------------------------------- mismo equipo en otro color
# Apple describe «Burgundy, 256GB, iPhone 18 Pro Max, ROW, CI/AR»; SAP, «SVC,IPHONE18PROMAX,ROW,256GB,BUR,CI/AR» y
# además corta la descripción a 40 caracteres.
LARGO_SAP = 39                       # desde aquí la descripción puede venir cortada (SAP quita el espacio final)
CODIGOS_COLOR = {"blk": "black", "slv": "silver", "bur": "burgundy", "blu": "blue", "pnk": "pink", "mnt": "midnight",
                 "stl": "starlight", "orn": "cosmicorange", "wht": "white", "grn": "green", "pur": "purple",
                 "yel": "yellow", "gla": "glacier",
                 "swht": "starwhite", "umrn": "ultramarine", "lvndr": "lavender", "org": "cosmicorange",
                 "blackttnm": "blacktitanium", "whitettnm": "whitetitanium", "naturalttnm": "naturaltitanium",
                 "desertttnm": "deserttitanium", "bluettnm": "bluetitanium"}
COLORES = set(CODIGOS_COLOR.values()) | {
    "gold", "lightgold", "graphite", "red", "(product)red", "coral", "teal", "ultramarine", "lavender", "sage", "orange",
    "spacegray", "spaceblack", "skyblue", "mistblue", "deepblue", "sierrablue", "alpineblue", "alpinegreen", "deeppurple",
    "jetblack", "cloudwhite", "rosegold", "blacktitanium", "whitetitanium", "naturaltitanium", "deserttitanium", "bluetitanium"}
_MODELO = re.compile(r"^(iphone|ipad|applewatch|watch)")
_TAMANO = re.compile(r"^\d+(gb|tb|mm)$")


def leer_equipo(descripcion, cortable=True):
    """{color, nombre, rasgos, parcial, cortada} si la descripción es de un equipo con color; si no, None.
    `cortable`: viene de SAP y puede estar cortada (las de Apple vienen completas)."""
    texto = (descripcion or "").strip()
    trozos = [re.sub(r"\s+", "", t).lower() for t in texto.split(",")]
    cortada = cortable and len(texto) >= LARGO_SAP
    parcial = trozos.pop() if cortada and not texto.endswith(",") else None
    trozos = [CODIGOS_COLOR.get(t, t) for t in trozos if t and t != "svc"]
    colores = [t for t in trozos if t in COLORES]
    if len(colores) != 1:
        return None
    rasgos = frozenset(t for t in trozos if t not in COLORES)
    nombre = next(t.strip() for t in texto.split(",")
                  if CODIGOS_COLOR.get(k := re.sub(r"\s+", "", t).lower(), k) == colores[0])
    return {"color": colores[0], "nombre": nombre, "rasgos": rasgos, "parcial": parcial, "cortada": cortada}


def mismo_equipo_otro_color(pedido, otro, precio_pedido=None, precio_otro=None) -> bool:
    """`otro` (de `leer_equipo`) es el mismo equipo que `pedido` en otro color. Ante la duda, no.

    Los colores de un mismo equipo cuestan lo mismo: un precio distinto descarta. Con la descripción cortada (un
    «iPhone 16 Pr…» puede ser Pro o Pro Max) se exige además conocer los dos precios y que coincidan."""
    if not pedido or not otro or pedido["color"] == otro["color"]:
        return False
    if precio_pedido and precio_otro and precio_pedido != precio_otro:
        return False
    if not any(_TAMANO.match(t) for t in otro["rasgos"]) or not otro["rasgos"] <= pedido["rasgos"]:
        return False
    if not any(_MODELO.match(t) for t in [*otro["rasgos"], otro["parcial"] or ""]):
        return False
    if not otro["cortada"]:
        return otro["rasgos"] == pedido["rasgos"]
    if not (precio_pedido and precio_otro):
        return False
    return not otro["parcial"] or any(t.startswith(otro["parcial"]) for t in pedido["rasgos"] - otro["rasgos"])


# ---------------------------------------------------------------- reglas de la ACM para los reemplazos (11-dic-2026)
REQUIERE_CSS = ("WUR", "Upgrade")      # CSS agrega la línea nueva en GSX y la original se marca PNS antes de despachar


def es_logic_board(*descripciones) -> bool:
    return any("logicboard" in re.sub(r"[\s_-]+", "", d or "").lower() for d in descripciones)


def color_distinto(equipo_cliente, equipo_sku):
    """(color del cliente, color del SKU) si ambos se conocen y no coinciden; None si coinciden o no se puede saber."""
    if equipo_cliente and equipo_sku and equipo_cliente["color"] != equipo_sku["color"]:
        return equipo_cliente["nombre"], equipo_sku["nombre"]
    return None
