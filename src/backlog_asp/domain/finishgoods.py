"""VPN de Finished Good (equipo comercial nuevo) que se le parece al equipo del cliente, para cotizarlo.

El equipo sale de «Product Description» del backlog (formato SAP: «IPHONE 18 PRO,ROW,256GB,GLA») y se compara con la
columna «Descripción» de la lista de precios de Apple («iPhone 18 Pro 256GB Glacier»). Solo sugiere: la persona confirma.
El modelo debe ser el mismo; en iPhone, si ya no está en la lista, se muestra el siguiente de la misma gama como Upgrade.
"""
import re

from .partes import CODIGOS_COLOR

# Escrituras de un mismo color, sin espacios
ALIAS = {**CODIGOS_COLOR, "mdn": "midnight", "mdngt": "midnight", "midngt": "midnight", "midnght": "midnight",
         "mdnght": "midnight", "strlgt": "starlight", "sky": "skyblue", "sb": "spaceblack", "spb": "spaceblack",
         "sl": "silver", "spg": "spacegray", "spacegrey": "spacegray", "grey": "gray", "jetbk": "jetblack",
         "prlwht": "pearlwhite", "whtttnm": "whitetitanium"}
COLORES = sorted({"black", "white", "silver", "gold", "blue", "pink", "green", "purple", "yellow", "teal", "sage",
                  "lavender", "orange", "cosmicorange", "deeppurple", "deepblue", "mistblue", "skyblue", "softpink",
                  "sierrablue", "ultramarine", "midnight", "starlight", "spacegray", "spaceblack", "starwhite",
                  "nightsky", "glacier", "burgundy", "blush", "citrus", "indigo", "graphite", "gray", "jetblack",
                  "pearlwhite", "cloudwhite", "nightblue", "lightgold", "blacktitanium", "whitetitanium", "naturaltitanium",
                  "deserttitanium", "bluetitanium", "darkbronze"}, key=len, reverse=True)
NOMBRES = {"model": "modelo", "capacidad": "capacidad", "color": "color", "ram": "memoria", "gpu": "GPU", "tam": "tamaño",
           "chip": "chip", "red": "conectividad",
           "material": "material"}


def _limpio(texto) -> str:
    t = str(texto or "").lower().replace("‑", "-").replace(" ", " ").replace("grey", "gray")
    t = re.sub(r"\b(space|sky|jet|star|mist|deep|cosmic|soft|night|sierra|pearl|prl|light|dark)\s+(?=[a-z])", r"\1", t)
    t = re.sub(r"\b(black|white|natural|desert|blue|wht)\s+(titanium|ttnm)\b", r"\1\2", t)
    return t.replace("wi-fi", "wifi")


def _color(texto):
    for trozo in re.split(r"[^a-z]+", texto):
        trozo = ALIAS.get(trozo, trozo)
        if trozo in COLORES:
            return trozo
    return None


def _gigas(texto) -> list:
    """Capacidades en GB, en el orden en que aparecen («16GB/512GB», «16G/512G», «2T», «1TB»)."""
    gigas = [int(n) * (1024 if u.startswith("t") else 1) for n, u in re.findall(r"\b(\d+)\s?(tb|gb|t|g)\b", texto)]
    return [g for g in gigas if g >= 8]                    # «5G» es la red, no la capacidad


def leer(texto):
    """Rasgos de un equipo (del backlog o de la lista) o None si no es un equipo completo reconocible."""
    t = re.sub(r"^vin\s*,\s*", "", _limpio(texto))
    r = {}
    if m := re.match(r"(?:apple )?(iphone) ?(duo|air|se|\d+e?)(?: ?(pro ?max|pro|plus|mini))?\b", t):
        r["model"] = " ".join(x for x in (m[1], m[2], m[3] and m[3].replace("promax", "pro max")) if x)
        resto = t[m.end():]
        if not _gigas(resto):
            return None
        r["capacidad"], r["color"] = _gigas(resto)[0], _color(resto)
    elif m := re.match(r"(?:(\d+)-inch )?ipad(?: ?(air|pro|mini))?", t):
        r["model"] = " ".join(x for x in ("ipad", m[2]) if x)
        if not _gigas(t):
            return None
        r["capacidad"], r["color"] = _gigas(t)[-1], _color(t[m.end():])
        tam = m[1] or (re.search(r"\b(11|13)\b", t[m.end():]) or [None, None])[1]
        r["tam"] = int(tam) if tam else None
        r["red"] = "cellular" if re.search(r"cellular|\bcel\b|\(c\)|\bcl\b", t) else "wifi"
    elif m := re.match(r"(?:(\d+)-inch )?(mac ?book (?:air|pro|neo)|mbair|mba|mbp|mbn|imac|mac mini|mac studio)", t):
        nombre = {"mba": "macbook air", "mbair": "macbook air", "mbp": "macbook pro", "mbn": "macbook neo"}
        r["model"] = nombre.get(m[2], m[2].replace("mac book", "macbook"))
        g = _gigas(t)
        if not g:
            return None
        r["capacidad"], r["ram"], r["color"] = g[-1], g[-2] if len(g) > 1 else None, _color(t[m.end():])
        tam = m[1] or (re.match(r'\D{0,6}(1[3-6]|24)', t[m.end():]) or [None, None])[1]
        r["tam"] = int(tam) if tam else None
        chip = re.search(r"\b(m\d(?: pro(?!/)| max)?|a\d\d(?: pro)?)\b", t)
        r["chip"] = chip[1] if chip else None
        gpu = re.search(r"(\d+)c gpu|(\d+).core gpu", t)
        r["gpu"] = int(gpu[1] or gpu[2]) if gpu else None
    elif m := re.match(r"(?:apple )?watch[ ,]+(?:series ?|s)?(se ?\d?|ultra ?\d?|\d+)", t):
        r["model"] = "watch " + m[1].replace(" ", "")
        tam = re.search(r"(\d\d)\s?mm", t)
        r["tam"] = int(tam[1]) if tam else None
        r["color"] = _color(re.split(r"case|\bwith\b", t[tam.end():] if tam else t[m.end():])[0])
        r["red"] = "cellular" if re.search(r"cellular|\bcell?\b|5g|lte", t) else "gps"
        mat = re.search(r"\b(alum|titanium|ttnm|ceramic|crmc)", t)
        r["material"] = {"alum": "aluminio", "titanium": "titanio", "ttnm": "titanio", "ceramic": "cerámica", "crmc": "cerámica"}[mat[1]] if mat else None
    elif t.startswith("airpods"):
        if re.search(r"\b(case for|ear tips|strap)\b", t):
            return None
        base = re.match(r"airpods(?: pro| max)?(?: ?,?\s?(\d))?", t)
        r["model"] = " ".join(base[0].replace(",", " ").split())
        if "max" in r["model"]:
            r["color"] = _color(t[base.end():])
        if re.search(r"\banc\b|noise cancel", t):
            r["model"] += " anc"
        elif re.search(r"wireless", t):
            r["model"] += " wireless"
    else:
        return None
    return r


def _siguiente_iphone(modelo: str, referencias: list, capacidad: int):
    """El iPhone más cercano por encima, de la misma gama, que se venda con esa capacidad o más."""
    disponibles = {r["rasgos"]["model"] for r in referencias if r["rasgos"].get("capacidad", 0) >= capacidad}
    m = re.fullmatch(r"iphone (\d+)e?( .+)?", modelo)
    if not m:
        return None
    mayores = sorted((int(x[1]), x[0]) for d in disponibles
                     if (x := re.fullmatch(r"iphone (\d+)( .+)?", d)) and (x[2] or "") == (m[2] or "") and int(x[1]) > int(m[1]))
    return mayores[0][1] if mayores else None


def preparar(lista) -> list:
    """[{part, descripcion, precio}] -> las referencias que son equipos de venta (sin demos ni repetidas), ya leídas."""
    vistas, out = set(), []
    for x in lista:
        if x["part"] in vistas or x["part"].startswith("3P") or "(demo)" in (x["descripcion"] or "").lower():
            continue
        rasgos = leer(x["descripcion"])
        if rasgos:
            vistas.add(x["part"])
            out.append({**x, "rasgos": rasgos})
    return out


def sugerir(equipo: str, referencias: list, maximo: int = 3) -> dict:
    """{equipo, upgrade, opciones: [{vpn, descripcion, precio, difiere: [...]}], motivo}."""
    yo = leer(equipo)
    salida = {"equipo": equipo, "upgrade": False, "opciones": [], "motivo": None, "avisos": []}
    if not yo:
        salida["motivo"] = "No reconozco el equipo en la descripción del backlog."
        return salida
    modelo, minimo = yo["model"], yo.get("capacidad") or 0
    propias = [r["rasgos"].get("capacidad", 0) for r in referencias if r["rasgos"]["model"] == modelo]
    if not propias or max(propias) < minimo:
        modelo = _siguiente_iphone(modelo, referencias, minimo)
        if not modelo:
            salida["motivo"] = ("La lista no tiene ese modelo con esa capacidad o una mayor." if propias
                                else "Ese modelo no está en la lista de precios de Finished Good.")
            return salida
        salida["upgrade"] = True
    # «BLU» u «ORG» del backlog es «Deep Blue», «Mist Blue» o «Cosmic Orange» si el modelo solo tiene uno así
    colores = {r["rasgos"].get("color") for r in referencias if r["rasgos"]["model"] == modelo} - {None}
    if yo.get("color") and yo["color"] not in colores:
        parecidos = [c for c in colores if c.endswith(yo["color"])]
        if len(parecidos) == 1:
            yo["color"] = parecidos[0]
    puntuadas = []
    for ref in referencias:
        r = ref["rasgos"]
        if r["model"] != modelo or (yo.get("capacidad") and r.get("capacidad", 0) < yo["capacidad"]):
            continue                                       # nunca se ofrece menos capacidad
        difiere, puntos = [], 0
        for campo, peso in (("tam", 40), ("material", 35), ("red", 30), ("chip", 20), ("ram", 15), ("capacidad", 10), ("gpu", 5), ("color", 3)):
            a, b = yo.get(campo), r.get(campo)
            if a and b and a != b:
                difiere.append("más capacidad" if campo == "capacidad" else NOMBRES[campo])
                puntos += peso
            elif campo == "color" and a and not b:
                difiere.append("color por confirmar")
                puntos += peso
        if yo.get("color") is None and r.get("color"):
            difiere.append("color sin dato")
        puntuadas.append((puntos, r.get("capacidad") or 0, ref["precio"] or 0, ref["part"], ref, difiere))
    puntuadas.sort(key=lambda x: x[:4])
    if puntuadas and not puntuadas[0][5]:
        puntuadas = [x for x in puntuadas if not x[5]]     # hay coincidencia completa: no se muestran las demás
    salida["opciones"] = [{"vpn": x[4]["part"], "descripcion": x[4]["descripcion"], "precio": x[4]["precio"], "difiere": x[5]}
                          for x in puntuadas[:maximo]]
    # Lo que el backlog no dice y hay que confirmar antes de cotizar
    if salida["opciones"]:
        region = re.search(r",\s*(naus|namm|najp|china)\b", str(equipo).lower())
        if region:
            salida["avisos"].append(f"El equipo es de región {region[1].upper()} y la lista es la de Colombia.")
        if yo["model"].startswith(("macbook", "imac")) and not yo.get("chip"):
            salida["avisos"].append("El backlog no dice el chip: la opción puede ser de una generación más nueva.")
        if yo["model"] == "ipad" and re.search(r"\d+th gen", str(equipo).lower()):
            salida["avisos"].append("El equipo es de una generación anterior de iPad.")
    if not salida["opciones"]:
        salida["motivo"] = "La lista no tiene ese modelo con esa capacidad o una mayor."
    return salida
