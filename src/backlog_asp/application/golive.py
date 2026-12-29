"""Go live: archiva lo cargado y gestionado hasta hoy y deja el tablero vacío para empezar con los datos de Ingram.

Se hace una sola vez (queda `golive_at` en los parámetros). Antes de borrar se escribe un .zip con un CSV por tabla.
Se conservan usuarios, parámetros, festivos, precios, sustitutos, tiendas y contactos. La bitácora y los comentarios
no se borran (son de solo lectura): quedan en la base, pero la pantalla solo muestra los posteriores al go live.
"""
import csv
import io
import json
import zipfile

from .. import config
from ..domain.errores import GestionError
from .auditoria import audit, get_settings, now_iso
from .casos_csv import celda

CONFIRMACION = "ARCHIVAR"
TABLAS = ("cases", "case_history", "snapshots", "kgb", "kgb_ceva", "guide_arrivals", "emails_log", "open_orders", "open_order_history",
          "inventario", "inventario_history", "ceva_onhand", "miami_purchases", "solicitudes_fecha", "notas_leidas", "lotes",
          "caso_calculado", "case_locks", "correos_guardados", "zros", "reporte_previo", "seguimiento")
CARGAS_DIARIAS = ("backlog", "kgb", "openorders", "inventario", "ceva", "zros", "reporteapple", "seguimiento")
SOLO_COPIA = ("comments", "audit_log", "loads")


def estado(conn) -> dict:
    s = get_settings(conn)
    return {"hecho": s.get("golive_at"), "por": s.get("golive_por"), "archivo": s.get("golive_archivo"),
            "casos": conn.execute("SELECT COUNT(*) n FROM cases").fetchone()["n"]}


def ruta_archivo(conn):
    nombre = get_settings(conn).get("golive_archivo")
    ruta = config.ARCHIVE_DIR / nombre if nombre else None
    if not ruta or not ruta.is_file():
        raise GestionError("No hay archivo del go live en el servidor.", 404)
    return ruta


def ejecutar(conn, user, confirmacion: str) -> dict:
    if (confirmacion or "").strip() != CONFIRMACION:
        raise GestionError(f"Para confirmar escriba {CONFIRMACION}.", 422)
    if get_settings(conn).get("golive_at"):
        raise GestionError("El go live ya se hizo y solo se hace una vez.", 409)
    ahora = now_iso()
    nombre = f"antes_golive_{ahora.replace(':', '').replace('-', '')}.zip"
    # La llave única impide que dos personas lo ejecuten a la vez
    conn.execute("INSERT INTO settings([key], value) VALUES(?,?)", ("golive_at", ahora))
    conn.execute("INSERT INTO settings([key], value) VALUES(?,?)", ("golive_por", user["username"]))
    conn.execute("INSERT INTO settings([key], value) VALUES(?,?)", ("golive_archivo", nombre))
    filas = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for tabla in (*TABLAS, *SOLO_COPIA):
            datos = [dict(r) for r in conn.execute(f"SELECT * FROM {tabla}")]
            filas[tabla] = len(datos)
            out = io.StringIO()
            if datos:
                w = csv.writer(out)
                w.writerow(list(datos[0]))
                w.writerows([celda(v) for v in r.values()] for r in datos)
            zf.writestr(f"{tabla}.csv", "\ufeff" + out.getvalue())
        zf.writestr("resumen.json", json.dumps({"fecha": ahora, "por": user["username"], "filas": filas}, ensure_ascii=False))
    config.ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    (config.ARCHIVE_DIR / nombre).write_bytes(buf.getvalue())      # primero la copia; si falla, no se borra nada
    for tabla in TABLAS:
        conn.execute(f"DELETE FROM {tabla}")
    conn.execute(f"DELETE FROM loads WHERE kind IN ({','.join('?' * len(CARGAS_DIARIAS))})", CARGAS_DIARIAS)
    audit(conn, user, "golive", nombre, filas)
    return {"fecha": ahora, "archivo": nombre, "casos": filas["cases"]}
