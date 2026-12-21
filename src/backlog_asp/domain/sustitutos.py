"""Cadena de sustitutos del listado oficial de Apple (SOW 6.1.8): quién sustituye a quién, pasando de sustituto en sustituto."""
from collections import defaultdict


def vecinos(filas) -> dict:
    """{parte: [{parte, norm, prioridad}]} con el listado en los dos sentidos. Las filas son (part_norm, sustituto,
    sustituto_norm, prioridad) en orden de prioridad. Primero van los sustitutos directos de cada parte (R1, R2...) y
    después las partes de las que es sustituto: el primario también sirve cuando el caso pide el sustituto."""
    filas = list(filas)
    out = defaultdict(list)
    for primario, sustituto, sust_norm, prioridad in filas:
        out[primario].append({"parte": sustituto, "norm": sust_norm, "prioridad": prioridad})
    for primario, _sustituto, sust_norm, prioridad in filas:
        inversos = out[sust_norm]
        if all(x["norm"] != primario for x in inversos):
            inversos.append({"parte": primario, "norm": primario, "prioridad": prioridad})
    return out


def encadenar(vecinos_por_parte: dict, origen: str) -> list:
    """Todos los sustitutos que se alcanzan desde una parte pasando de sustituto en sustituto: [{parte, norm, prioridad,
    nivel, via}]. El nivel 1 son los directos (R1 antes que R2) y el primario si es sustituto de otro; el nivel 2, los
    sustitutos de esos; y así hasta agotar la cadena. «via» es la parte por la que se llega (vacía en el nivel 1)."""
    visto, out, frente, nivel = {origen}, [], [(origen, None)], 0
    while frente:
        nivel += 1
        siguiente = []
        for parte, via in frente:
            for x in vecinos_por_parte.get(parte, []):
                if x["norm"] in visto:
                    continue
                visto.add(x["norm"])
                out.append({**x, "nivel": nivel, "via": via})
                siguiente.append((x["norm"], x["parte"]))
        frente = siguiente
    return out


def grupos(vecinos_por_parte: dict) -> list:
    """Tamaños de las familias de partes que se sustituyen entre sí (cada parte en una sola familia), de mayor a menor."""
    visto, tamanos = set(), []
    for parte in vecinos_por_parte:
        if parte not in visto:
            familia = {parte, *(x["norm"] for x in encadenar(vecinos_por_parte, parte))}
            visto |= familia
            tamanos.append(len(familia))
    return sorted(tamanos, reverse=True)
