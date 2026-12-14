"""A qué cuenta (cliente) pertenece cada tienda, para el reporte diario por cuenta.

La cuenta es el dominio del correo de la tienda. Una tienda sin correo (o con correo personal) se une a la cuenta
de su marca solo si esa marca tiene un único dominio; si no, queda en una cuenta con el nombre de la marca.
Ante la duda no se agrupa: una cuenta nunca debe recibir casos de otra.
"""
from collections import Counter, defaultdict

from .tiendas import _limpias

# Dominios que no identifican a una empresa: dos tiendas con gmail.com no son la misma cuenta
NO_IDENTIFICAN = {"gmail.com", "hotmail.com", "outlook.com", "outlook.es", "hotmail.es", "yahoo.com", "yahoo.es",
                  "live.com", "icloud.com", "ingrammicro.com"}


def marca(nombre) -> str:
    p = _limpias(nombre)
    if p[:2] == ["MAC", "CENTER"]:
        return "MAC CENTER"
    return p[0] if p else ""


def cuentas(tiendas: dict, dominios: dict) -> dict:
    """tiendas: {ship_to: nombre en el backlog}; dominios: {ship_to: dominio}. Devuelve {ship_to: nombre de la cuenta}."""
    propio = {s: (dominios.get(s) or "").strip().lower() for s in tiendas}
    propio = {s: "" if v in NO_IDENTIFICAN else v for s, v in propio.items()}
    por_marca = defaultdict(set)
    for s, nombre in tiendas.items():
        if propio[s] and marca(nombre):
            por_marca[marca(nombre)].add(propio[s])

    clave = {}
    for s, nombre in tiendas.items():
        m = marca(nombre)
        dom = propio[s] or (next(iter(por_marca[m])) if len(por_marca.get(m, ())) == 1 else "")
        clave[s] = ("dominio", dom) if dom else ("marca", m or s)

    marcas = defaultdict(Counter)
    for s, k in clave.items():
        marcas[k][marca(tiendas[s]) or s] += 1
    rotulo = {k: sorted(c.items(), key=lambda x: (-x[1], x[0]))[0][0] for k, c in marcas.items()}
    repetidos = {r for r, n in Counter(rotulo.values()).items() if n > 1}
    rotulo = {k: f"{r} ({k[1]})" if r in repetidos and k[0] == "dominio" else r for k, r in rotulo.items()}
    return {s: rotulo[k] for s, k in clave.items()}
