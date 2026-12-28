"""Deshacer la última carga del backlog (por ejemplo, si se subió un archivo que no era).

- Cargas nuevas: cada una guarda en `loads.antes` lo que cambió; deshacerla devuelve exactamente eso. Lo que el equipo
  cambió después en esos mismos campos se respeta.
- Cargas hechas antes de existir esa copia: se reconstruye con `case_history` (solución, ETA, comentarios, notas y
  abierto/cerrado). Los demás datos de Apple de un caso que ya existía los corrige la siguiente carga del archivo bueno.
En los dos casos se quitan los casos que creó la carga y su registro, así que el archivo correcto se puede subir.
Solo la última; para ir más atrás se deshace una y después la anterior. Los comentarios y la bitácora no se borran.
"""
import json

from ..domain import seguimiento
from ..domain.errores import LoadError
from ..domain.partes import solucion_con_aprobacion
from .auditoria import audit, now_iso

_CAMPO_HIST = {"Option": "option_jenny", "ETA": "eta_jenny", "Comments": "comments_jenny", "Notes": "notes_jenny"}
_ESTADO_REPORTE = "Estado del reporte"


def foto(conn, antes: dict, file_date: str, snapshots_antes: list) -> str:
    """Lo que cambió una carga: {casos: {clave: {campo: [antes, después]}}, nuevas: [...], snapshots: [...]}."""
    casos, nuevas = {}, []
    for r in conn.execute("SELECT * FROM cases"):
        old = antes.get(r["key_notif"])
        if old is None:
            nuevas.append(r["key_notif"])
            continue
        dif = {k: [v, r[k]] for k, v in old.items() if r[k] != v}
        if dif:
            casos[r["key_notif"]] = dif
    return json.dumps({"casos": casos, "nuevas": nuevas, "snapshots": snapshots_antes}, ensure_ascii=False)


def _ultima(conn) -> dict:
    r = conn.execute("SELECT TOP 1 * FROM loads WHERE kind='backlog' ORDER BY id DESC").fetchone()
    if not r:
        raise LoadError("No hay ninguna carga de backlog para deshacer.", 404)
    return dict(r)


def _plan(conn, carga: dict):
    """(cambios por caso, casos que se quitan, fotos diarias a restaurar o None, exacto)."""
    casos = {r["key_notif"]: dict(r) for r in conn.execute("SELECT * FROM cases")}
    if carga.get("antes"):
        copia = json.loads(carga["antes"])
        cambios = {}
        for key, dif in copia["casos"].items():
            actual = casos.get(key)
            if actual:
                cambios[key] = {k: a for k, (a, d) in dif.items() if actual[k] == d}   # no pisar lo cambiado después
        return {k: v for k, v in cambios.items() if v}, [k for k in copia["nuevas"] if k in casos], copia["snapshots"], True

    dia = carga["file_date"]
    hist = [dict(r) for r in conn.execute("SELECT * FROM case_history WHERE load_id=? ORDER BY id", (carga["id"],))]
    previa = conn.execute("SELECT TOP 1 file_date FROM loads WHERE kind='backlog' AND id<? ORDER BY id DESC",
                          (carga["id"],)).fetchone()
    previa = previa["file_date"] if previa else None
    con_historia = {h["key_notif"] for h in hist}
    nuevas = [k for k, c in casos.items() if c["first_seen"] == dia and c["last_seen"] == dia and k not in con_historia]
    cambios = {}
    for key, c in casos.items():
        if key not in nuevas and c["last_seen"] == dia and previa:
            cambios[key] = {"last_seen": previa}
    for h in hist:
        c = casos.get(h["key_notif"])
        if not c:
            continue
        x = cambios.setdefault(h["key_notif"], {})
        if h["field"] == _ESTADO_REPORTE:
            if h["new"] == "reabierto":
                x.update(source_status="cerrado", closed_on=previa, close_reason="Salió del reporte", reopened=0)
            else:
                x.update(source_status="abierto", closed_on=None, close_reason=None, **seguimiento.al_volver(c))
            continue
        campo = _CAMPO_HIST.get(h["field"])
        if not campo:
            continue
        x[campo] = h["old"]
        if campo == "eta_jenny" and h["old"] and h["new"] and c["eta_changes"]:
            x["eta_changes"] = c["eta_changes"] - 1
        if campo == "option_jenny":
            x["oh_since"] = previa if h["old"] == "OH" else None
            # La carga quitó un WUR, Upgrade o FG y con él la aprobación pendiente: vuelve
            if (solucion_con_aprobacion(h["old"], c["propuesta"]) and not solucion_con_aprobacion(h["new"], c["propuesta"])
                    and c["aprobacion_kam"] == "No requiere"):
                x.update(aprobacion_kam="Pendiente")
                if c["estado"] == "En gestión":
                    x["estado"] = "En autorización"
    return {k: v for k, v in cambios.items() if v}, nuevas, None, False


def _resumen(carga, cambios, nuevas, exacto, conn) -> dict:
    gestion = set()
    if nuevas:
        marcas = ",".join("?" * len(nuevas))
        for tabla in ("comments", "miami_purchases"):
            gestion |= {r["key_notif"] for r in conn.execute(f"SELECT key_notif FROM {tabla} WHERE key_notif IN ({marcas})", nuevas)}
    return {"id": carga["id"], "archivo": carga["file_name"], "fecha": carga["file_date"], "cargado": carga["loaded_at"],
            "se_quitan": len(nuevas), "vuelven_a_abrir": sum(1 for v in cambios.values() if v.get("source_status") == "abierto"),
            "se_restauran": len(cambios), "con_gestion": len(gestion), "exacto": exacto}


def vista_previa(conn) -> dict:
    carga = _ultima(conn)
    cambios, nuevas, _, exacto = _plan(conn, carga)
    return _resumen(carga, cambios, nuevas, exacto, conn)


def deshacer(conn, user, carga_id: int) -> dict:
    carga = _ultima(conn)
    if carga["id"] != carga_id:
        raise LoadError("Mientras tanto se cargó otro backlog. Revise de nuevo qué se va a deshacer.", 409)
    cambios, nuevas, fotos, exacto = _plan(conn, carga)
    out = _resumen(carga, cambios, nuevas, exacto, conn)
    now = now_iso()
    for key, campos in cambios.items():
        sets = {**campos, "updated_at": campos.get("updated_at", now)}
        conn.defer(f"UPDATE cases SET {', '.join(f'{k}=?' for k in sets)} WHERE key_notif=?", [*sets.values(), key])
    for key in nuevas:
        conn.defer("DELETE FROM cases WHERE key_notif=?", (key,))
        conn.defer("DELETE FROM snapshots WHERE file_date=? AND key_notif=?", (carga["file_date"], key))
    otra_del_dia = conn.execute("SELECT TOP 1 1 x FROM loads WHERE kind='backlog' AND file_date=? AND id<>?",
                                (carga["file_date"], carga["id"])).fetchone()
    if fotos is not None or not otra_del_dia:
        conn.defer("DELETE FROM snapshots WHERE file_date=?", (carga["file_date"],))
        for s in fotos or []:
            conn.upsert("snapshots", {"file_date": carga["file_date"], **s}, ("file_date", "key_notif"), defer=True)
    conn.defer("DELETE FROM case_history WHERE load_id=?", (carga["id"],))
    conn.defer("DELETE FROM loads WHERE id=?", (carga["id"],))
    audit(conn, user, "carga_deshecha", carga["file_name"], {**out, "casos_quitados": nuevas[:500]})
    return out
