"""CEVA Colombia como solución: su ONHAND es lo que nos puede vender (no es inventario propio).

- Carga: el archivo diario ONHAND de CEVA (SKU, Description, ONHAND-REAL, Qty On Hand, Qty Allocated...). Lo disponible es
  ONHAND-REAL; si no viene, Qty On Hand menos Qty Allocated. Reemplaza al ONHAND anterior.
- Reparto: las unidades de CEVA (de la parte o de un sustituto oficial) se reparten entre los casos pendientes que no tienen
  otra salida cerca: sin inventario propio, sin compra activa, que no son OH y cuya guía del KGB no trae la parte. Primero
  los casos más antiguos. Las compras a CEVA hechas desde la fecha del archivo ya no cuentan como disponibles.
- Comprar a CEVA no requiere aprobación de Apple: la compra se registra en el detalle del caso, como las de Miami.
"""
import hashlib
import re
import unicodedata
from collections import defaultdict

from ..domain.abastecimiento import fecha_archivo
from ..domain.calendario import today
from ..domain.errores import LoadError
from ..domain.partes import norm_part
from .archivos import read_raw, to_num, to_str
from .auditoria import audit
from .cargas import check_order, register_load

PROVEEDOR = "CEVA Colombia"
COL_PARTE = ("sku", "material", "part number", "parte", "numero de parte", "mpn", "item")
COL_DISPONIBLE = ("onhand-real", "onhand real", "disponible", "available")
COL_EN_MANO = ("qty on hand", "on hand", "onhand")
COL_ASIGNADO = ("qty allocated", "allocated", "asignado")
COL_DESC = ("description", "descripcion", "material description")


def _norm(h) -> str:
    s = unicodedata.normalize("NFKD", str(h or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s.replace("\n", " ")).strip()


def _col(headers, opciones):
    for op in opciones:
        if op in headers:
            return headers.index(op)
    return None


def load_ceva(conn, data: bytes, name: str, fecha, user) -> dict:
    file_hash = hashlib.sha256(data).hexdigest()
    file_date = fecha or fecha_archivo(name, today()) or today().isoformat()
    check_order(conn, "ceva", file_date, file_hash)
    raw = read_raw(data, name)
    fila = cols = None
    for i in range(min(10, len(raw))):
        headers = [_norm(v) for v in raw.iloc[i].tolist()]
        if "receiving process" in headers:
            raise LoadError("Este archivo es el inventario propio (Colombia_OnHand), no el ONHAND de CEVA. Cárguelo en Inventario propio.")
        p = _col(headers, COL_PARTE)
        disp, mano, asig = _col(headers, COL_DISPONIBLE), _col(headers, COL_EN_MANO), _col(headers, COL_ASIGNADO)
        if p is not None and (disp is not None or mano is not None):
            fila, cols = i, {"parte": p, "disponible": disp, "en_mano": mano, "asignado": asig, "desc": _col(headers, COL_DESC)}
            break
    if fila is None:
        raise LoadError("No reconozco el ONHAND de CEVA: necesito las columnas SKU y ONHAND-REAL "
                        "(o Qty On Hand y Qty Allocated).")
    total, filas = defaultdict(float), []
    for row in raw.iloc[fila + 1:].itertuples(index=False):
        part = (to_str(row[cols["parte"]]) or "").upper()
        if not part or not re.search(r"\d", part):
            continue
        en_mano = to_num(row[cols["en_mano"]]) if cols["en_mano"] is not None else None
        asignado = to_num(row[cols["asignado"]]) if cols["asignado"] is not None else None
        disponible = to_num(row[cols["disponible"]]) if cols["disponible"] is not None else None
        if disponible is None and en_mano is not None:
            disponible = en_mano - (asignado or 0)
        if not disponible or disponible <= 0:
            continue
        desc = to_str(row[cols["desc"]]) if cols["desc"] is not None else None
        filas.append((part, norm_part(part), disponible, en_mano, asignado, desc, file_date))
        total[norm_part(part)] += disponible
    if not filas:
        raise LoadError("El ONHAND de CEVA no trae partes con unidades disponibles.")
    conn.execute("DELETE FROM ceva_onhand")
    conn.executemany("INSERT INTO ceva_onhand(part, part_norm, disponible, en_mano, asignado, descripcion, file_date) "
                     "VALUES(?,?,?,?,?,?,?)", filas)
    stats = {"filas": len(filas), "partes": len(total), "unidades": int(sum(total.values()))}
    register_load(conn, "ceva", name, file_hash, file_date, user, len(filas), stats)
    audit(conn, user, "load_ceva", name, {"fecha": file_date, **stats})
    return {"fecha": file_date, **stats}


def disponible_por_parte(filas_onhand, compras_activas, fecha_archivo) -> dict:
    """Unidades de CEVA por parte (norm), descontando lo que ya se le compró desde la fecha del archivo."""
    out = {r["part_norm"]: float(r["q"] or 0) for r in filas_onhand}
    for c in compras_activas:
        if c.get("proveedor") == PROVEEDOR and fecha_archivo and (c.get("fecha_compra") or "") >= fecha_archivo:
            n = c.get("part_norm")
            if n in out:
                out[n] = max(0.0, out[n] - float(c.get("cantidad") or 1))
    return {k: v for k, v in out.items() if v > 0}


def asignar(ctx, pendientes: list) -> dict:
    """Reparte lo disponible en CEVA entre los casos sin otra salida. Devuelve {key_notif: {parte, via, qty}}."""
    libre = dict(ctx.ceva_por_parte)
    if not libre:
        return {}
    out = {}
    candidatos = []
    for c in pendientes:
        k = c["key_notif"]
        if k in ctx.inv_asignado or k in ctx.miami or c.get("option_jenny") == "OH":
            continue
        p = norm_part(c.get("assembly"))
        sust = [x["norm"] for x in ctx.sustitutos(p)]
        if c.get("option_jenny") == "In Transit":     # la guía del KGB ya trae la parte o un sustituto: no hace falta comprar
            guias = re.findall(r"\b[A-Z]{3,6}\d{5,}\b", c.get("tracking") or "")
            if any(r["prod_norm"] in {p, *sust} for tk in guias for r in ctx.kgb_by_trk.get(tk, [])):
                continue
        candidatos.append((c, p, sust))
    candidatos.sort(key=lambda x: (x[0].get("created_on") or "9999", x[0].get("eta_jenny") or "9999", x[0]["key_notif"]))
    for c, p, sust in candidatos:
        for parte, via in [(p, "parte"), *((s, "sustituto") for s in sust)]:
            if parte and libre.get(parte, 0) >= 1:
                out[c["key_notif"]] = {"parte": parte, "via": via, "qty": int(ctx.ceva_por_parte.get(parte, 0))}
                libre[parte] -= 1
                break
    return out
