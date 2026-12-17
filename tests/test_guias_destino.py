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


def kgb(conn, trk, parte, cust, edd, tabla="kgb", evento=None):
    conn.execute(f"""INSERT INTO {tabla}(tracking, poso, poso_item, prod_id, prod_norm, status, current_event, edd, qty, cust_id, ship_country)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (trk, "AFK1", "10", parte, parte, "In Transit", evento, edd, 1, cust, "CO"))


def caso(conn, n, parte, guias, eta="2026-12-22"):
    c = {"key_notif": f"{n:08d}|01", "notifctn": str(n), "line_item": 1, "assembly": parte, "created_on": "2026-12-10", "ship_to": "1923001",
         "list_name": "TIENDA UNO", "option_jenny": "In Transit", "eta_jenny": eta, "tracking": json.dumps(guias), "subs": "[]",
         "first_seen": "2026-12-14", "last_seen": "2026-12-14", "source_status": "abierto", "estado": "Nuevo",
         "aprobacion_kam": "No requiere", "warranty": "LP"}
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
