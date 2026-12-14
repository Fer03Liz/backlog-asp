"""Lista de precios de Finished Good de Apple: carga y sugerencia de VPN para cotizar (ver domain/finishgoods.py)."""
import hashlib
import re
from datetime import date

from ..domain import finishgoods
from ..domain.abastecimiento import date_from_name
from ..domain.errores import GestionError, LoadError
from .archivos import read_raw, to_num, to_str
from .auditoria import audit
from .cargas import check_order, register_load

COLUMNAS = {"part": "part number", "descripcion": "descripción", "precio": "dac ex vat", "lob": "lob"}


def load_precios_fg(conn, data: bytes, name: str, user) -> dict:
    file_hash = hashlib.sha256(data).hexdigest()
    m = re.search(r"(20\d{2})(\d{2})(\d{2})", name)                          # PriceList_20261203_0513
    file_date = date_from_name("-".join(m.groups()) if m else name) or date.today().isoformat()
    check_order(conn, "preciosfg", file_date, file_hash)
    raw = read_raw(data, name)
    encabezados = [str(v or "").strip().lower().replace("descripcion", "descripción") for v in raw.iloc[0].tolist()]
    if any(c not in encabezados for c in COLUMNAS.values()):
        raise LoadError("No reconozco la lista de Finished Good: necesito las columnas Part Number, Descripción, DAC Ex VAT y LoB.")
    idx = {k: encabezados.index(c) for k, c in COLUMNAS.items()}
    filas = {}
    for row in raw.iloc[1:].itertuples(index=False):
        part = (to_str(row[idx["part"]]) or "").upper()
        if part:
            filas.setdefault(part, (part, to_str(row[idx["descripcion"]]), to_num(row[idx["precio"]]), to_str(row[idx["lob"]]), file_date))
    if not filas:
        raise LoadError("La lista de Finished Good no trae referencias.")
    conn.execute("DELETE FROM fg_precios")
    conn.executemany("INSERT INTO fg_precios(part, descripcion, precio, lob, file_date) VALUES(?,?,?,?,?)", list(filas.values()))
    equipos = len(finishgoods.preparar([{"part": f[0], "descripcion": f[1], "precio": f[2]} for f in filas.values()]))
    stats = {"referencias": len(filas), "equipos": equipos}
    register_load(conn, "preciosfg", name, file_hash, file_date, user, len(filas), stats)
    audit(conn, user, "load_preciosfg", name, {"fecha": file_date, **stats})
    return {"fecha": file_date, **stats}


def sugerir_para_caso(conn, ctx, key: str) -> dict:
    c = conn.execute("SELECT product_description, material_desc FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not c:
        raise GestionError("Caso no encontrado.", 404)
    lista = [dict(r) for r in conn.execute("SELECT part, descripcion, precio, file_date FROM fg_precios")]
    if not lista:
        return {"cargada": False}
    salida = finishgoods.sugerir(c["product_description"] or c["material_desc"], finishgoods.preparar(lista))
    return {"cargada": True, "fecha": lista[0]["file_date"], "moneda": ctx.currency, **salida}
