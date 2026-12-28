"""Soldto de cada tienda: el cliente de Ingram (con su SAP ID de cuentas por cobrar) al que pertenece cada ship-to.

El reporte a Apple y el correo diario salen por soldto (uno para Mac Center, uno para iShop...), no por ship-to.
Un ship-to se asigna al soldto así:
1. la asignación manual (pantalla Contactos) manda siempre;
2. si no hay, el nombre de la tienda debe traer las palabras clave de UN solo soldto (ISHOP, MAC CENTER, NEXUS...);
3. si el nombre calza con dos soldto o con ninguno, la tienda queda sin soldto: nunca se adivina, porque un correo
   con las reparaciones de otro cliente es peor que un correo que falta.
"""
from .tiendas import _limpias

# (número, nombre, SAP ID (AR), palabras clave, sin casos). Las claves se separan con «|»: cada alternativa pide TODAS sus
# palabras. «Sin casos» = no debe existir ninguna tienda con casos abiertos en ese soldto (PowerMac): si aparece, se avisa.
# Es la semilla de la tabla soldto: lo que se edite en la pantalla ya no lo pisa la semilla.
MAESTRO = [
    (1, "PUNTO DE SERVICIOS SA", "231081", "PUNTO SERVICIO|PUNTO SERVICIOS", 0),
    (2, "ISHOP COLOMBIA SAS", "231042", "ISHOP", 0),
    (3, "POWERMAC", None, "POWERMAC|POWER MAC", 1),
    (4, "MAC CENTER COLOMBIA SAS", "230838", "MAC CENTER|MACCENTER", 0),
    (5, "CARLOS ANDRES PINILLA MONTOYA", "231040", "COMPUDEMANO|COMPU MANO|PINILLA", 0),     # sus tiendas son Compudemano
    (6, "WODEN COLOMBIA SAS", "318634", "WODEN", 0),
    (7, "PCMAC SERVICIOS Y VENTAS SA", "230523", "PCMAC|PC MAC", 0),
    (8, "NEXUS HUMBERTO BECERRA Y CIA LTDA", "231041", "NEXUS", 0),
    (12, "APPLE COLOMBIA S.A.S.", "231083-283253", "APPLE", 0),
    (13, "ANOVO COLOMBIA", "238186", "ANOVO", 0),
]


def coincidencias(nombre, soldtos) -> list:
    """Números de los soldto cuyas palabras clave aparecen completas en el nombre de la tienda."""
    palabras = set(_limpias(nombre))
    if not palabras:
        return []
    out = []
    for s in soldtos:
        for alternativa in str(s.get("claves") or "").split("|"):
            clave = _limpias(alternativa)
            if clave and all(w in palabras for w in clave):
                out.append(s["numero"])
                break
    return out


def resolver(nombres, soldtos, manual=None) -> int | None:
    """Número del soldto de una tienda o None. `nombres` son los nombres que se conocen de esa tienda (el del backlog y
    el del archivo de tiendas): todos deben apuntar al mismo soldto, o a ninguno."""
    if manual is not None:
        return manual
    halladas = {n for nombre in nombres for n in coincidencias(nombre, soldtos)}
    return next(iter(halladas)) if len(halladas) == 1 else None
