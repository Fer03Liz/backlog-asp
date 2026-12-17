"""Soldto de las tiendas: el maestro (nombre y SAP ID), la asignación de cada ship-to y la pantalla que la revisa."""
from ..domain import soldto as regla
from .auditoria import audit, now_iso

_BACKLOG = """SELECT ship_to, MAX(list_name) nombre, SUM(CASE WHEN source_status='abierto' THEN 1 ELSE 0 END) abiertos
              FROM cases WHERE ship_to IS NOT NULL GROUP BY ship_to ORDER BY nombre"""


def maestro(conn) -> list:
    return [dict(r) for r in conn.execute("SELECT numero, nombre, sap_id, claves FROM soldto ORDER BY numero")]


def guardar(conn, user, numero: int, nombre: str, sap_id: str | None, claves: str | None) -> None:
    """Crea o corrige un soldto. Las palabras clave deciden a qué soldto va cada tienda por su nombre."""
    nombre = (nombre or "").strip()
    if not nombre:
        raise ValueError("El soldto necesita un nombre.")
    conn.upsert("soldto", {"numero": numero, "nombre": nombre, "sap_id": (sap_id or "").strip() or None,
                           "claves": (claves or "").strip() or None, "updated_at": now_iso()}, ("numero",), defer=True)
    audit(conn, user, "soldto_guardado", numero, {"nombre": nombre, "sap_id": sap_id, "claves": claves})


def asignar(conn, user, ship_to: str, numero: int) -> None:
    if not conn.execute("SELECT 1 x FROM soldto WHERE numero=?", (numero,)).fetchone():
        raise ValueError("Ese soldto no existe.")
    conn.upsert("shipto_soldto", {"ship_to": ship_to, "soldto": numero, "username": user["username"] if user else None,
                                  "at": now_iso()}, ("ship_to",), defer=True)
    audit(conn, user, "soldto_asignado", ship_to, {"soldto": numero})


def quitar(conn, user, ship_to: str) -> None:
    conn.execute("DELETE FROM shipto_soldto WHERE ship_to=?", (ship_to,))
    audit(conn, user, "soldto_desasignado", ship_to)


def panel(conn) -> dict:
    """Cada tienda del backlog con su soldto y de dónde sale (manual, por el nombre o ninguno), para revisarlo."""
    soldtos = maestro(conn)
    manual = {r["ship_to"]: r["soldto"] for r in conn.execute("SELECT ship_to, soldto FROM shipto_soldto")}
    archivo = {r["ship_to"]: r["name"] for r in conn.execute("SELECT ship_to, name FROM shipto")}
    por_numero = {s["numero"]: s for s in soldtos}
    tiendas = []
    for r in conn.execute(_BACKLOG):
        nombres = [n for n in (r["nombre"], archivo.get(r["ship_to"])) if n]
        hallados = {n for nombre in nombres for n in regla.coincidencias(nombre, soldtos)}
        numero = regla.resolver(nombres, soldtos, manual.get(r["ship_to"]))
        origen = "manual" if r["ship_to"] in manual else ("nombre" if numero is not None else ("ambiguo" if hallados else "sin"))
        tiendas.append({"ship_to": r["ship_to"], "nombre": r["nombre"], "abiertos": r["abiertos"] or 0, "soldto": numero,
                        "origen": origen, "soldto_nombre": (por_numero.get(numero) or {}).get("nombre")})
    tiendas.sort(key=lambda t: (t["soldto"] is not None, -t["abiertos"], t["nombre"] or ""))
    cuenta = {s["numero"]: 0 for s in soldtos}
    for t in tiendas:
        if t["soldto"] in cuenta:
            cuenta[t["soldto"]] += 1
    return {"soldtos": [{**s, "tiendas": cuenta[s["numero"]]} for s in soldtos], "tiendas": tiendas,
            "sin_soldto": sum(1 for t in tiendas if t["soldto"] is None)}
