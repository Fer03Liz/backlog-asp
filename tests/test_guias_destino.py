"""Guías: cada una dice si viaja a Ingram o a CEVA Colombia (según el cliente con el que aparece en el KGB)."""
import json
import uuid

import pytest

from backlog_asp import config
from backlog_asp.application import casos
from backlog_asp.infrastructure import database, esquema

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea y borra su propio esquema: solo en una base de prueba")


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", "2026-12-15")          # martes
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def kgb(conn, trk, parte, cust, edd, tabla="kgb", evento=None, status="In Transit", sla=None):
    conn.execute(f"""INSERT INTO {tabla}(tracking, poso, poso_item, prod_id, prod_norm, status, current_event, edd, qty, cust_id, ship_country, sla_ind)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (trk, "AFK1", "10", parte, parte, status, evento, edd, 1, cust, "CO", sla))


def caso(conn, n, parte, guias, eta="2026-12-22", extra=None):
    c = {"key_notif": f"{n:08d}|01", "notifctn": str(n), "line_item": 1, "assembly": parte, "created_on": "2026-12-10", "ship_to": "1923001",
         "list_name": "TIENDA UNO", "option_jenny": "In Transit", "eta_jenny": eta, "tracking": json.dumps(guias), "subs": "[]",
         "first_seen": "2026-12-14", "last_seen": "2026-12-14", "source_status": "abierto", "estado": "Nuevo",
         "aprobacion_kam": "No requiere", "warranty": "LP", **(extra or {})}
    conn.execute(f"INSERT INTO cases({','.join(c)}) VALUES({','.join('?' * len(c))})", list(c.values()))


def por_guia(conn):
    return {g["guia"]: g for g in casos.guias(conn)["guias"]}


def test_cada_guia_dice_si_es_para_ingram_o_para_ceva(conn):
    caso(conn, 1, "661-10001", ["ACSP1"])
    caso(conn, 2, "661-10002", ["ACSP2"])
    caso(conn, 3, "661-10003", ["ACSP3"])
    kgb(conn, "ACSP1", "661-10001", "0001919847", "2026-12-18")                         # cliente Ingram
    kgb(conn, "ACSP2", "661-10002", "0000460241", "2026-12-19", tabla="kgb_ceva", evento="Customs Clearance")   # cliente CEVA
    conn.commit()
    g = por_guia(conn)
    assert g["ACSP1"]["destino"] == "Ingram" and g["ACSP1"]["en_kgb"] and g["ACSP1"]["kgb_edd"] == "2026-12-18"
    # la guía de CEVA muestra su EDD y su evento, y se puede buscar por «ceva»
    assert g["ACSP2"]["destino"] == "CEVA" and g["ACSP2"]["en_kgb"] and g["ACSP2"]["kgb_edd"] == "2026-12-19"
    assert g["ACSP2"]["kgb_evento"] == "Customs Clearance" and "ceva" in g["ACSP2"]["buscar"]
    assert g["ACSP3"]["destino"] is None and not g["ACSP3"]["en_kgb"]                 # no está en el KGB: no se sabe a quién va


def test_si_la_guia_esta_en_los_dos_gana_ingram(conn):
    caso(conn, 1, "661-10001", ["ACSP1"])
    kgb(conn, "ACSP1", "661-10001", "0001919847", "2026-12-18")
    kgb(conn, "ACSP1", "661-10001", "0000460241", "2026-12-21", tabla="kgb_ceva")
    conn.commit()
    assert por_guia(conn)["ACSP1"]["destino"] == "Ingram" and por_guia(conn)["ACSP1"]["kgb_edd"] == "2026-12-18"


def test_guia_con_edd_y_estado_no_oportuno_se_reporta(conn):
    for n, trk in enumerate(["OK1", "NOPICK", "FUERASLA", "SINEDD", "CEVAOUT", "CERRADA"], start=1):
        caso(conn, n, f"661-1000{n}", [trk], extra={"finalizado": "2026-12-14"} if trk == "CERRADA" else None)
    kgb(conn, "OK1", "661-10001", "0001919847", "2026-12-18", sla="In SLA")
    kgb(conn, "NOPICK", "661-10002", "0001919847", "2026-12-18", status="Ship No Pickup")
    kgb(conn, "FUERASLA", "661-10003", "0001919847", "2026-12-18", sla="Out of SLA")
    kgb(conn, "SINEDD", "661-10004", "0001919847", None, status="Ship No Pickup")            # sin EDD: no se reporta
    kgb(conn, "CEVAOUT", "661-10005", "0000460241", "2026-12-19", tabla="kgb_ceva", status="Ship No Pickup")
    kgb(conn, "CERRADA", "661-10006", "0001919847", "2026-12-18", status="Ship No Pickup")  # ya no hay casos esperándola
    conn.commit()
    r = casos.guias(conn)
    g = {x["guia"]: x for x in r["guias"]}
    assert {k: v["reportar"] for k, v in g.items()} == {"OK1": None, "NOPICK": "Ship No Pickup", "FUERASLA": "Fuera de SLA",
                                                         "SINEDD": None, "CEVAOUT": "Ship No Pickup", "CERRADA": None}
    assert g["CEVAOUT"]["destino"] == "CEVA" and g["NOPICK"]["destino"] == "Ingram" and g["NOPICK"]["kgb_estado"] == "Ship No Pickup"
    assert r["por_reportar"] == 3
