"""Cargas que alimentan el reporte a Apple (application/reporte_apple.py):

- zros: consolidado de órdenes de venta de SAP. Dice qué tiene entrega (solo eso es «Dispatched») y qué unidades siguen
  contadas en el on hand aunque ya salieron (entrega sin salida contable).
- reporteapple: el último reporte que se envió a Apple. Es la base del siguiente: el motivo no cambia y la ETA prometida se
  respeta mientras sirva. Al cargarlo, los casos toman el motivo y la ETA que se enviaron.
- seguimiento: el Excel SEGUIMIENTO BACKLOG (proveedor de cada FG, compras a CEVA, WUR y Upgrade).
"""
import hashlib
import re

from ..domain.abastecimiento import fecha_archivo
from ..domain.calendario import today
from ..domain.catalogos import CAUSAS_ETA, MOTIVOS
from ..domain.errores import LoadError
from ..domain.partes import norm_part
from .archivos import _empty, columns, read_table, require, to_date, to_num, to_str
from .auditoria import audit
from .cargas import check_order, register_load

ZROS_REQUIRED = ["Sales Document", "Sales Document Item", "Purchase Order Number", "Reason for rejection", "Material",
                 "Vendor Part Number", "Order Quantity", "G/I Qty", "Delivery", "Delivery document date"]
REPORTE_REQUIRED = ["Key_Notif", "Soldto", "Ingram Status", "New ETA Ingram", "ETA Delay Reason", "Missed Reason",
                    "Observations / Action Plan"]


def _inicio(conn, kind, data, name, fecha):
    file_hash = hashlib.sha256(data).hexdigest()
    file_date = fecha or fecha_archivo(name, today()) or today().isoformat()
    check_order(conn, kind, file_date, file_hash)
    return file_hash, file_date


def _notif(v) -> str | None:
    """Notificación sin ceros a la izquierda: SAP la escribe 030582… y Apple 30582…"""
    return (to_str(v) or "").lstrip("0") or None


def _fin(conn, kind, name, file_hash, file_date, user, n, stats) -> dict:
    register_load(conn, kind, name, file_hash, file_date, user, n, stats)
    audit(conn, user, f"load_{kind}", name, {"fecha": file_date, **stats})
    return {"fecha": file_date, **stats}


def load_zros(conn, data: bytes, name: str, fecha, user) -> dict:
    file_hash, file_date = _inicio(conn, "zros", data, name, fecha)
    df = columns(next(iter(read_table(data, name).values())))
    require(df, ZROS_REQUIRED, "ZROS")
    filas = []
    for r in df.to_dict("records"):
        part = (to_str(r["Vendor Part Number"]) or "").upper()
        orden = to_str(r["Sales Document"])
        if not orden or not part:
            continue
        filas.append((orden, to_str(r["Sales Document Item"]) or "", _notif(r["Purchase Order Number"]),
                      (to_str(r["Material"]) or "").lstrip("0") or None, part, norm_part(part), to_num(r["Order Quantity"]) or 0,
                      to_str(r["Reason for rejection"]), to_str(r["Delivery"]), to_date(r["Delivery document date"]),
                      to_num(r["G/I Qty"]) or 0, to_str(r.get("Name of ship-to party")), file_date))
    if not filas:
        raise LoadError("El ZROS no trae órdenes con número de parte.")
    conn.execute("DELETE FROM zros")
    conn.executemany("INSERT INTO zros(orden, item, notif, material, part, part_norm, cantidad, rechazo, entrega, entrega_fecha, gi, tienda, "
                     "file_date) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", filas)
    stats = {"lineas": len(filas), "con_entrega": sum(1 for f in filas if f[8]), "rechazadas": sum(1 for f in filas if f[7]),
             "sin_salida": sum(1 for f in filas if f[8] and not f[10] and not f[7]),
             "ultima_entrega": max((f[9] for f in filas if f[8] and f[9]), default=None)}
    return _fin(conn, "zros", name, file_hash, file_date, user, len(filas), stats)


def load_reporte(conn, data: bytes, name: str, fecha, user) -> dict:
    from .reporte_ingram import ESTADOS, RAZONES_RETRASO
    file_hash, file_date = _inicio(conn, "reporteapple", data, name, fecha)
    hojas = {k.strip().lower(): columns(v) for k, v in read_table(data, name).items()}
    if "backlog" not in hojas:
        raise LoadError("No encontré la hoja «Backlog» del reporte a Apple.")
    df = hojas["backlog"]
    require(df, REPORTE_REQUIRED, "reporte a Apple")
    filas, raros = {}, set()
    for r in df.to_dict("records"):
        key, estado = to_str(r["Key_Notif"]), to_str(r["Ingram Status"])
        if not key or not estado:
            continue
        if estado not in ESTADOS:
            raros.add(estado)
        motivo, razon = to_str(r["Missed Reason"]), to_str(r["ETA Delay Reason"])
        filas[key] = (key, to_str(r["Soldto"]), estado, to_date(r["New ETA Ingram"]), razon if razon in RAZONES_RETRASO else None,
                      motivo if motivo in MOTIVOS else None, to_str(r["Observations / Action Plan"]), file_date)
    if raros:
        raise LoadError(f"El reporte trae estados que ya no se usan: {', '.join(sorted(raros))}. Cargue el último reporte enviado.")
    if not filas:
        raise LoadError("El reporte no tiene líneas con Ingram Status: cargue el que se le envió a Apple, ya diligenciado.")
    conn.execute("DELETE FROM reporte_previo")
    conn.executemany("INSERT INTO reporte_previo(key_notif, soldto, estado, eta, razon, motivo, observacion, file_date) VALUES(?,?,?,?,?,?,?,?)",
                     list(filas.values()))
    # Lo que se le dijo a Apple es lo que se le dice a la tienda: el caso toma el motivo y la ETA que se enviaron
    causas = {}
    for causa, (razon, _) in CAUSAS_ETA.items():
        causas.setdefault(razon, causa)
    motivos = etas = 0
    for c in conn.execute("SELECT key_notif, motivo, eta_ingram, soldto_apple FROM cases WHERE source_status='abierto' AND finalizado IS NULL").fetchall():
        f = filas.get(c["key_notif"])
        if not f:
            continue
        cambios = {}
        if f[5] and f[5] != c["motivo"]:
            cambios["motivo"] = f[5]
            motivos += 1
        if f[3] and f[2] != "Dispatched" and f[3] != (c["eta_ingram"] or "")[:10]:
            cambios.update(eta_ingram=f[3], eta_anterior=c["eta_ingram"], eta_causa=causas.get(f[4]), eta_detalle=f"Reporte a Apple del {file_date}.",
                           eta_cambio_at=today().isoformat(), eta_manual=1)
            etas += 1
        if f[1] and not c["soldto_apple"]:
            cambios["soldto_apple"] = f[1]
        if cambios:
            conn.defer(f"UPDATE cases SET {', '.join(f'{k}=?' for k in cambios)} WHERE key_notif=?", [*cambios.values(), c["key_notif"]])
    return _fin(conn, "reporteapple", name, file_hash, file_date, user, len(filas),
                {"lineas": len(filas), "motivos": motivos, "etas": etas, "despachadas": sum(1 for f in filas.values() if f[2] == "Dispatched")})


def _titulos(df, *necesarios):
    """Tabla cuyo encabezado puede no estar en la primera fila (la hoja de FG tiene dos). None si no aparece."""
    filas = [list(df.columns)] + df.head(5).values.tolist()
    for i, fila in enumerate(filas):
        titulos = [str(v).strip().lower() if not _empty(v) else "" for v in fila]
        if all(n in titulos for n in necesarios):
            return titulos, df.values.tolist()[i:]
    return None


def load_seguimiento(conn, data: bytes, name: str, fecha, user) -> dict:
    file_hash, file_date = _inicio(conn, "seguimiento", data, name, fecha)
    hojas = {re.sub(r"\s+", " ", k).strip().upper(): v for k, v in read_table(data, name).items()}
    filas = []
    fg = _titulos(hojas["SEGUIMIENTO FG"], "# de caso", "tienda", "estado") if "SEGUIMIENTO FG" in hojas else None
    if fg:
        titulos, datos = fg
        caso, estado = titulos.index("# de caso"), titulos.index("estado")
        proveedor = len(titulos) - 1 - titulos[::-1].index("tienda")          # la primera «Tienda» es la del caso; la última, quien vende
        if proveedor <= caso:
            raise LoadError("La hoja SEGUIMIENTO FG no trae la segunda columna «Tienda», que dice quién vende el FG.")
        for r in datos:
            if n := re.sub(r"\D", "", to_str(r[caso]) or ""):
                filas.append(("FG", n, None, (to_str(r[proveedor]) or "").upper() or None, to_str(r[estado]), file_date))
    ceva = _titulos(hojas["CASOS CON INVENTARIO EN CEVA"], "n. parte", "estado") if "CASOS CON INVENTARIO EN CEVA" in hojas else None
    if ceva:
        titulos, datos = ceva
        for r in datos:
            if n := re.sub(r"[^\d|]", "", to_str(r[1]) or ""):
                filas.append(("CEVA", n, (to_str(r[titulos.index("n. parte")]) or "").upper(), None, to_str(r[titulos.index("estado")]), file_date))
    for hoja in ("WUR", "UPGRADE"):
        t = _titulos(hojas[hoja], "notifctn", "partnumbersubstitute", "status") if hoja in hojas else None
        for r in t[1] if t else []:
            if n := re.sub(r"\D", "", to_str(r[t[0].index("notifctn")]) or ""):
                filas.append((hoja, n, (to_str(r[t[0].index("partnumbersubstitute")]) or "").upper(), None, to_str(r[t[0].index("status")]), file_date))
    if not filas:
        raise LoadError("No encontré las hojas del SEGUIMIENTO BACKLOG (SEGUIMIENTO FG, CASOS CON INVENTARIO EN CEVA, WUR y UPGRADE).")
    conn.execute("DELETE FROM seguimiento")
    conn.executemany("INSERT INTO seguimiento(tipo, caso, part, proveedor, estado, file_date) VALUES(?,?,?,?,?,?)", filas)
    stats = {t.lower(): sum(1 for f in filas if f[0] == t) for t in ("FG", "CEVA", "WUR", "UPGRADE")}
    return _fin(conn, "seguimiento", name, file_hash, file_date, user, len(filas), stats)
