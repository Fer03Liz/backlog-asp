"""Soldto de las tiendas: el maestro (nombre y SAP ID), la asignación de cada ship-to y la pantalla que la revisa."""
from ..domain import soldto as regla
from .auditoria import audit, now_iso

_BACKLOG = """SELECT ship_to, MAX(list_name) nombre, SUM(CASE WHEN source_status='abierto' AND finalizado IS NULL THEN 1 ELSE 0 END) abiertos
              FROM cases WHERE ship_to IS NOT NULL GROUP BY ship_to ORDER BY nombre"""


def maestro(conn) -> list:
    return [{**dict(r), "sin_casos": bool(r["sin_casos"])}
            for r in conn.execute("SELECT numero, nombre, sap_id, claves, sin_casos FROM soldto ORDER BY numero")]


def guardar(conn, user, numero: int, nombre: str, sap_id: str | None, claves: str | None, sin_casos: bool = False) -> None:
    """Crea o corrige un soldto. Las palabras clave deciden a qué soldto va cada tienda por su nombre; «sin casos» marca
    el soldto que no debe tener tiendas con casos abiertos (la validación diaria avisa si aparece alguna)."""
    nombre = (nombre or "").strip()
    if not nombre:
        raise ValueError("El soldto necesita un nombre.")
    conn.upsert("soldto", {"numero": numero, "nombre": nombre, "sap_id": (sap_id or "").strip() or None,
                           "claves": (claves or "").strip() or None, "sin_casos": 1 if sin_casos else 0,
                           "updated_at": now_iso()}, ("numero",), defer=True)
    audit(conn, user, "soldto_guardado", numero, {"nombre": nombre, "sap_id": sap_id, "claves": claves, "sin_casos": bool(sin_casos)})


def asignar(conn, user, ship_to: str, numero: int) -> None:
    if not conn.execute("SELECT 1 x FROM soldto WHERE numero=?", (numero,)).fetchone():
        raise ValueError("Ese soldto no existe.")
    conn.upsert("shipto_soldto", {"ship_to": ship_to, "soldto": numero, "username": user["username"] if user else None,
                                  "at": now_iso()}, ("ship_to",), defer=True)
    audit(conn, user, "soldto_asignado", ship_to, {"soldto": numero})


def quitar(conn, user, ship_to: str) -> None:
    conn.execute("DELETE FROM shipto_soldto WHERE ship_to=?", (ship_to,))
    audit(conn, user, "soldto_desasignado", ship_to)


def _tiendas(conn) -> tuple:
    """(soldtos, tiendas del backlog, tiendas del archivo de Ingram): cada tienda con su soldto y de dónde sale
    (manual, por el nombre, ambiguo o ninguno)."""
    soldtos = maestro(conn)
    filas, manual, archivo = conn.select_many([(_BACKLOG, ()), ("SELECT ship_to, soldto FROM shipto_soldto", ()),
                                               ("SELECT ship_to, name FROM shipto", ())])
    manual = {r["ship_to"]: r["soldto"] for r in manual}
    nombre_archivo = {r["ship_to"]: r["name"] for r in archivo}
    por_numero = {s["numero"]: s for s in soldtos}

    def decidir(ship_to, *nombres):
        nombres = [n for n in nombres if n]
        hallados = {n for nombre in nombres for n in regla.coincidencias(nombre, soldtos)}
        numero = regla.resolver(nombres, soldtos, manual.get(ship_to))
        origen = "manual" if ship_to in manual else ("nombre" if numero is not None else ("ambiguo" if hallados else "sin"))
        return {"soldto": numero, "origen": origen, "soldto_nombre": (por_numero.get(numero) or {}).get("nombre")}

    tiendas = [{"ship_to": r["ship_to"], "nombre": r["nombre"], "abiertos": r["abiertos"] or 0,
                **decidir(r["ship_to"], r["nombre"], nombre_archivo.get(r["ship_to"]))} for r in filas]
    en_archivo = [{"ship_to": s, "nombre": n, "abiertos": 0, **decidir(s, n)} for s, n in nombre_archivo.items()]
    return soldtos, tiendas, en_archivo


def _validar(soldtos, tiendas, en_archivo) -> list:
    vigilados = {s["numero"] for s in soldtos if s["sin_casos"]}
    out = [{**t, "fuente": "backlog"} for t in tiendas if t["soldto"] in vigilados and t["abiertos"] > 0]
    en_backlog = {t["ship_to"] for t in out}
    out += [{**t, "fuente": "archivo de tiendas"} for t in en_archivo if t["soldto"] in vigilados and t["ship_to"] not in en_backlog]
    return sorted(out, key=lambda t: (-t["abiertos"], t["nombre"] or ""))


def validar(conn) -> list:
    """Validación diaria: tiendas en un soldto que no debe tener ninguna (PowerMac). Se mira el backlog (casos abiertos) y el
    archivo de tiendas de Ingram. Se calcula cada vez que se pide —con cada carga del backlog y cada vez que se abre el
    panel de avisos—, así que nunca queda desactualizada."""
    return _validar(*_tiendas(conn))


def panel(conn) -> dict:
    """Cada tienda del backlog con su soldto y de dónde sale (manual, por el nombre o ninguno), para revisarlo."""
    soldtos, tiendas, en_archivo = _tiendas(conn)
    validacion = _validar(soldtos, tiendas, en_archivo)
    tiendas.sort(key=lambda t: (t["soldto"] is not None, -t["abiertos"], t["nombre"] or ""))
    cuenta = {s["numero"]: 0 for s in soldtos}
    for t in tiendas:
        if t["soldto"] in cuenta:
            cuenta[t["soldto"]] += 1
    return {"soldtos": [{**s, "tiendas": cuenta[s["numero"]]} for s in soldtos], "tiendas": tiendas,
            "sin_soldto": sum(1 for t in tiendas if t["soldto"] is None), "validacion": validacion}
