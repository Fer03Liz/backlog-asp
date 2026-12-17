"""El motivo del backlog es el «Missed Reason» de la plantilla de Apple; lo clasificado con el catálogo anterior se traduce."""
import json
import sqlite3

from backlog_asp.domain import catalogos
from backlog_asp.infrastructure import esquema

MISSED_REASON_APPLE = ["Demand_Increased / TSL < Demand", "Demand_Increased / TSL=0", "Logistics / Apple transportation",
                       "Logistics / DC Apple", "No inventory / No inventory", "Systems / Parts substitution",
                       "Systems / Shipment pending"]


def _base():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE cases(key_notif TEXT PRIMARY KEY, motivo TEXT, motivo_auto TEXT, option_jenny TEXT)")
    db.execute("CREATE TABLE audit_log(id INTEGER PRIMARY KEY, at TEXT, user_id INT, username TEXT, action TEXT, target TEXT, detail TEXT)")
    return db


def test_el_catalogo_es_la_lista_de_apple():
    assert catalogos.MOTIVOS == MISSED_REASON_APPLE


def test_migracion_de_los_motivos_anteriores():
    db = _base()
    filas = [("1", "Pico de demanda", "Pico de demanda", "OH"), ("2", "Demanda de un obsoleto", None, "OH"),
             ("3", "Sin TSL", "Sin TSL", "Miami"), ("4", "Miss (estaba en el TSL y no se pidió)", None, "Miami"),
             ("5", "Supply chain", "Supply chain", "In Transit"), ("6", "Supply chain", None, "Miami"),
             ("7", "Novedad de recepción", None, "OH"), ("8", "Crédito (cuenta retenida)", None, "OH"),
             ("9", "Logistics / DC Apple", "Posible Miss", "OH"), ("10", None, "Sin faltante", "OH")]
    db.executemany("INSERT INTO cases VALUES(?,?,?,?)", filas)
    esquema.migrar_motivos(db.execute, "2026-12-17T13:00:00")
    caso = {r["key_notif"]: (r["motivo"], r["motivo_auto"]) for r in db.execute("SELECT * FROM cases")}
    assert caso["1"] == ("Demand_Increased / TSL < Demand",) * 2
    assert caso["2"] == ("Demand_Increased / TSL=0", None)
    assert caso["3"] == ("Demand_Increased / TSL=0",) * 2
    assert caso["4"] == ("No inventory / No inventory", None)
    assert caso["5"] == ("Logistics / Apple transportation",) * 2          # ya venía en camino
    assert caso["6"] == ("No inventory / No inventory", None)
    assert caso["7"] == caso["8"] == (None, None)                           # sin equivalente: quedan por clasificar
    assert caso["9"] == ("Logistics / DC Apple", "Posible Miss") and caso["10"] == (None, "Sin faltante")   # lo nuevo no se toca
    # lo que no tiene equivalente deja el valor anterior en la bitácora
    log = {r["target"]: json.loads(r["detail"]) for r in db.execute("SELECT * FROM audit_log WHERE action='motivo_migrado'")}
    assert log == {"7": {"antes": "Novedad de recepción", "ahora": None}, "8": {"antes": "Crédito (cuenta retenida)", "ahora": None}}
    assert all(m in catalogos.MOTIVOS for (m, _) in caso.values() if m)


def test_la_migracion_se_puede_repetir():
    db = _base()
    db.executemany("INSERT INTO cases VALUES(?,?,?,?)", [("1", "Pico de demanda", "Pico de demanda", "OH"),
                                                         ("2", "Crédito (cuenta retenida)", None, "OH")])
    esquema.migrar_motivos(db.execute, "2026-12-17T13:00:00")
    antes = [tuple(r) for r in db.execute("SELECT * FROM cases ORDER BY key_notif")]
    esquema.migrar_motivos(db.execute, "2026-12-18T08:00:00")
    assert [tuple(r) for r in db.execute("SELECT * FROM cases ORDER BY key_notif")] == antes
    assert db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 1
