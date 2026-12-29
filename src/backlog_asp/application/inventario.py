"""Inventario propio (on hand de Ingram): carga, asignación a casos y resumen.

Todavía no hay un formato oficial, así que la carga reconoce columnas por nombre:
parte (MPN del informe BOH de SAP, Material, Part Number, Número de pieza, SKU…), cantidad (Available Quantity del BOH, Libre utilización, Unrestricted, On hand,
Cantidad, Qty…) y, si vienen, bodega y descripción. El encabezado puede estar en cualquiera de las 10 primeras filas.

Con el inventario cargado, las unidades se reparten entre los casos pendientes por prioridad
(OH primero, luego Super ASP, luego la ETA más cercana; si la parte se acaba, se usa el sustituto oficial):
- caso con unidad asignada: "se puede despachar con inventario propio" y su llegada pasa a ser la fecha del archivo;
- caso que la ACM marca OH y no tiene unidad asignada: alerta "OH sin inventario";
- la vista de Abastecimiento muestra desde cuándo había inventario (para ver lo que se debió despachar).
"""
import hashlib
import re
import unicodedata
from collections import defaultdict

from ..domain.abastecimiento import fecha_archivo
from ..domain.calendario import d, today
from ..domain.errores import LoadError
from ..domain.partes import norm_part
from . import contexto
from .archivos import read_raw, to_num, to_str
from .auditoria import audit
from .cargas import check_order, register_load

COL_PARTE = ("manufacturer part number (mpn)", "manufacturer part number", "mpn", "material", "material num", "material number", "numero de material", "material no", "part", "part number",
             "parte", "numero de parte", "numero de pieza", "sku", "assembly", "prod_id", "item", "codigo", "referencia")
# El informe BOH de SAP trae varias cantidades a la vez (Total Quantity on Hand, Available Quantity, Committed Quantity,
# Unrestricted Stock): se toma Available Quantity porque ya descuenta lo comprometido (Available = Unrestricted - Committed).
COL_CANT = ("available quantity", "libre utilizacion", "unrestricted", "unrestricted stock", "unrestr. use", "on hand", "onhand", "oh",
            "disponible", "available", "cantidad", "qty", "quantity", "stock", "existencia", "inventario", "saldo",
            "onhand-real")      # Colombia_OnHand: el inventario de Ingram con los encabezados del ONHAND
COL_BODEGA = ("almacen", "storage location", "sloc", "bodega", "location", "ubicacion", "centro", "plant")
COL_DESC = ("descripcion", "texto breve de material", "material description", "description", "part description")


def _norm(h) -> str:
    s = unicodedata.normalize("NFKD", str(h or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s.replace("\n", " ")).strip()


def _col(headers, opciones):
    for op in opciones:                       # el orden de la lista es la preferencia
        for i, h in enumerate(headers):
            if h == op:
                return i
    return None


def load_inventario(conn, data: bytes, name: str, fecha, user) -> dict:
    file_hash = hashlib.sha256(data).hexdigest()
    file_date = fecha or fecha_archivo(name, today()) or today().isoformat()
    check_order(conn, "inventario", file_date, file_hash)
    raw = read_raw(data, name)
    fila, cols, materiales = None, None, None
    for i in range(min(10, len(raw))):
        headers = [_norm(v) for v in raw.iloc[i].tolist()]
        p, q = _col(headers, COL_PARTE), _col(headers, COL_CANT)
        # El ONHAND de CEVA es el inventario disponible para comprar, no el propio: se rechaza para no inflar el on hand
        if ("onhand-real" in headers and "receiving process" not in headers) or ("qty on hand" in headers and "qty allocated" in headers):
            raise LoadError("Este archivo es el ONHAND de CEVA (inventario disponible para comprar), no el inventario propio. "
                            "Cargue el BOH de SAP (CO_ASP_BOH).")
        if p is None and "external long material number" in headers and q is not None:
            # Informe con el número interno de SAP: se traduce a la parte con el ZROS y el TSL, que traen los dos
            materiales = {r["material"]: r["part"] for r in conn.execute("SELECT material, part FROM tsl WHERE material IS NOT NULL UNION SELECT material, part FROM zros WHERE material IS NOT NULL")}
            if not materiales:
                raise LoadError("Este informe de SAP trae el número de material interno, no el número de parte (MPN). Cargue primero el "
                                "consolidado ZROS o el TSL (traen los dos números) o descargue el informe con «Manufacturer Part Number».")
            p = headers.index("external long material number")
        if p is not None and q is not None:
            fila, cols = i, {"parte": p, "cantidad": q, "bodega": _col(headers, COL_BODEGA), "desc": _col(headers, COL_DESC)}
            nombres = [str(v).replace("\n", " ").strip() for v in raw.iloc[i].tolist()]
            break
    if fila is None:
        raise LoadError("No encontré las columnas de parte y cantidad. Use encabezados como 'Parte' y 'Cantidad' "
                        "(o Material / Libre utilización, Part Number / On hand). Puede descargar la plantilla.")
    total = defaultdict(float)
    filas, desc, sin_parte = [], {}, 0
    for row in raw.iloc[fila + 1:].itertuples(index=False):
        part = (to_str(row[cols["parte"]]) or "").upper()
        qty = to_num(row[cols["cantidad"]])
        if not part or qty is None or qty <= 0 or not re.search(r"\d", part):
            continue
        if materiales is not None:
            part = materiales.get(part.lstrip("0"))
            if not part:
                sin_parte += 1
                continue
        bodega = to_str(row[cols["bodega"]]) if cols["bodega"] is not None else None
        ds = to_str(row[cols["desc"]]) if cols["desc"] is not None else None
        filas.append((part, norm_part(part), qty, bodega, ds, file_date))
        total[norm_part(part)] += qty
        if ds:
            desc.setdefault(norm_part(part), ds)
    if not filas:
        raise LoadError("El archivo no trae partes con cantidad mayor que cero.")
    conn.execute("DELETE FROM inventario")
    conn.executemany("INSERT INTO inventario(part, part_norm, cantidad, bodega, descripcion, file_date) VALUES(?,?,?,?,?,?)", filas)
    conn.execute("DELETE FROM inventario_history WHERE file_date=?", (file_date,))
    conn.executemany("INSERT INTO inventario_history(file_date, part_norm, cantidad) VALUES(?,?,?)",
                     [(file_date, p, q) for p, q in total.items()])
    usadas = {k: nombres[v] for k, v in cols.items() if v is not None}
    # «Available Quantity» ya descuenta lo comprometido; «Unrestricted» no, y hay que restarle las entregas sin salida contable
    sin_descontar = _norm(usadas["cantidad"]).startswith(("unrestr", "libre util"))
    stats = {"filas": len(filas), "partes": len(total), "unidades": int(sum(total.values())),
             "bodegas": len({f[3] for f in filas if f[3]}), "columnas": usadas, "sin_descontar": sin_descontar, "sin_parte": sin_parte}
    register_load(conn, "inventario", name, file_hash, file_date, user, len(filas), stats)
    audit(conn, user, "load_inventario", name, {"fecha": file_date, **stats})
    return {"fecha": file_date, **stats}


# ---------------------------------------------------------------- asignación y resumen
def asignar(ctx, pendientes: list) -> dict:
    """Reparte el inventario entre los casos pendientes por prioridad. Devuelve {key_notif: {parte, via}}."""
    libre, reservas = dict(ctx.inv_por_parte), dict(ctx.inv_reservas)      # reservas: bodega de reemplazos (1200)
    asignado = {}
    for c in [c for c in pendientes if c.get("reserva_sku")]:     # lo reservado para un reemplazo no se reparte a otros
        n = norm_part(c["reserva_sku"])
        origen = reservas if reservas.get(n, 0) >= 1 else libre
        if origen.get(n, 0) >= 1:
            origen[n] -= 1
            asignado[c["key_notif"]] = {"parte": n, "via": "reserva"}
    pendientes = [c for c in pendientes if c["key_notif"] not in asignado]
    pendientes.sort(key=lambda c: (c["option_jenny"] != "OH", (c["repair_strategy"] or "").upper() != "Z8.2",
                                   c["eta_jenny"] or "9999", c["created_on"] or "9999"))
    for c in pendientes:
        p = norm_part(c["assembly"])
        for parte, via in [(p, "parte"), *((x["norm"], "sustituto") for x in ctx.sustitutos(p))]:
            if parte and libre.get(parte, 0) >= 1:
                libre[parte] -= 1
                asignado[c["key_notif"]] = {"parte": parte, "via": via}
                break
    return asignado


def resumen(conn, ctx) -> dict:
    """Panel de Abastecimiento: lo que se puede (o se pudo) despachar con el inventario propio."""
    if not ctx.inv_fecha:
        return {"fecha": None}
    hist_rows, fechas_rows, tot_rows = conn.select_many([
        ("SELECT file_date, part_norm, cantidad FROM inventario_history", ()),
        ("SELECT DISTINCT file_date FROM inventario_history ORDER BY file_date", ()),
        ("SELECT COUNT(DISTINCT part_norm) p, COALESCE(SUM(cantidad),0) q FROM inventario", ()),
    ])
    hist = defaultdict(dict)
    for r in hist_rows:
        hist[r["part_norm"]][r["file_date"]] = r["cantidad"]
    fechas = [r["file_date"] for r in fechas_rows]
    casos, oh_sin = [], []
    for c in contexto.load_cases(conn, ctx):
        if not c["pendiente"]:
            continue
        inv = ctx.inv_asignado.get(c["key_notif"])
        if inv and c["option_jenny"] != "OH":
            desde = None
            for f in reversed(fechas):           # desde cuándo hay inventario sin interrupción
                if hist[inv["parte"]].get(f, 0) > 0 and f >= (c["first_seen"] or ""):
                    desde = f
                else:
                    break
            casos.append({"key_notif": c["key_notif"], "tienda": c["list_name"], "parte": c["assembly"],
                          "via": inv["via"], "opcion": c["option_short"], "eta": c["eta_jenny"], "limite": c["limite_fr"],
                          "desde": desde, "dias": ctx.cal.business_days_between(d(desde), ctx.today) if desde else None,
                          "nivel": c["nivel"]})
        elif c["option_jenny"] == "OH" and not inv and not c["fecha_recepcion"]:
            oh_sin.append({"key_notif": c["key_notif"], "tienda": c["list_name"], "parte": c["assembly"], "eta": c["eta_jenny"]})
    casos.sort(key=lambda x: (-(x["dias"] or 0), x["limite"] or "9999"))
    tot = tot_rows[0]
    return {"fecha": ctx.inv_fecha, "partes": tot["p"], "unidades": int(tot["q"]),
            "asignadas": len(ctx.inv_asignado), "casos": casos, "oh_sin_inventario": oh_sin}
