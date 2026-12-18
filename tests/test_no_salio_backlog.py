"""Un caso que ya se había cerrado o finalizado y Apple vuelve a listar no salió del backlog: se avisa para revisarlo."""
import io
import uuid

import pandas as pd
import pytest

from backlog_asp import config
from backlog_asp.application import cargas, contexto
from backlog_asp.infrastructure import database, esquema

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea y borra su propio esquema: solo en una base de prueba")


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", "2026-12-18")
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def archivo(notifs, nota=""):
    filas = [{"Key_Notif": f"{n}|01", "Notifctn": n, "Line_item": 1, "Assembly": "661-1", "Description_Assembly": "Battery",
              "Created_on": "2026-12-01", "PO_Number": "P", "Ship_to": "1923001", "List_Name": "ISHOP UNO", "Warranty_coverage": "LP",
              "Report_date": "2026-12-01", "Repair Strategy": "Z1.1", "Option": "Miami", "Initial ETA Resolution": "2026-12-30",
              "Comments": "", "Notes": nota} for n in notifs]
    buf = io.BytesIO()
    pd.DataFrame(filas).to_excel(buf, sheet_name="Backlog", index=False)
    return buf.getvalue()


def alertas(conn, key):
    c = next(x for x in contexto.load_cases(conn, contexto.Context(conn), include_closed=True) if x["key_notif"] == key)
    return {a["code"] for a in c["alerts"]}


def test_finalizado_que_apple_sigue_listando_y_cerrado_que_vuelve(conn):
    cargas.load_backlog(conn, archivo(["1", "2", "3"]), "backlog_2026_12_16.xlsx", "2026-12-16", None)
    conn.execute("UPDATE cases SET finalizado='2026-12-16' WHERE key_notif='1|01'")
    conn.commit()
    r = cargas.load_backlog(conn, archivo(["1", "3"]), "backlog_2026_12_17.xlsx", "2026-12-17", None)     # el 2 sale del reporte
    assert r["cerradas"] == 1 and r["revisar"] == ["1|01"] and r["finalizadas_siguen"] == 1
    r = cargas.load_backlog(conn, archivo(["1", "2", "3"], "otro"), "backlog_2026_12_18.xlsx", "2026-12-18", None)  # el 2 vuelve
    assert r["reabiertas"] == 1 and sorted(r["revisar"]) == ["1|01", "2|01"]
    conn.commit()
    assert "NO_SALIO_BACKLOG" in alertas(conn, "1|01")
    assert "REABIERTO" in alertas(conn, "2|01")
    assert not {"NO_SALIO_BACKLOG", "REABIERTO"} & alertas(conn, "3|01")


def test_finalizado_el_mismo_dia_de_la_carga_no_avisa(conn):
    cargas.load_backlog(conn, archivo(["1"]), "backlog_2026_12_17.xlsx", "2026-12-17", None)
    conn.execute("UPDATE cases SET finalizado='2026-12-17' WHERE key_notif='1|01'")
    conn.commit()
    assert "NO_SALIO_BACKLOG" not in alertas(conn, "1|01")
