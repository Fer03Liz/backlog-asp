"""Inventario: del informe BOH de SAP (CO_ASP_BOH) se toma Available Quantity, no Unrestricted Stock ni Total on hand."""
import io
import uuid

import openpyxl
import pytest

from backlog_asp import config
from backlog_asp.application import inventario
from backlog_asp.infrastructure import database, esquema

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea y borra su propio esquema: solo en una base de prueba")
USUARIO = {"id": None, "username": "prueba"}
ENCABEZADO = ["Plant", "Material Number", "Manufacturer Part Number (MPN)", "Material Description", "Total Quantity on Hand",
              "Available Quantity", "Committed Quantity", "Unrestricted Stock", "OH received"]


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def libro(filas, encabezado=ENCABEZADO) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(encabezado)
    for f in filas:
        ws.append(f)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_toma_available_quantity_y_no_lo_comprometido(conn):
    data = libro([
        ["CO30", "2774317", "661-6403", "SVC,ADAPTER", "                  5", "                  3", "                  2", "                  5", "5"],
        ["CO30", "2774502", "661-7481", "SVC,CARD", "                  4", "                  4", "                  0", "                  4", "4"],
        ["CO30", "2774999", "661-21991", "SVC,TODO COMPROMETIDO", "                  2", "                  0", "                  2", "                  2", "2"],
    ])
    res = inventario.load_inventario(conn, data, "INVETARY_REPORT.XLSX", "2026-12-14", USUARIO)
    conn.commit()
    assert res["columnas"]["cantidad"] == "Available Quantity"
    assert res["unidades"] == 7 and res["partes"] == 2                       # 3 + 4; lo comprometido (2 + 0 + 2) no cuenta
    por_parte = {r["part"]: r["cantidad"] for r in conn.execute("SELECT part, cantidad FROM inventario")}
    assert por_parte == {"661-6403": 3, "661-7481": 4}


def test_sin_available_quantity_usa_unrestricted(conn):
    """Un BOH más simple, solo con Unrestricted Stock o Libre utilización, se sigue leyendo como antes."""
    cab = ["Material", "Manufacturer Part Number (MPN)", "Unrestricted Stock"]
    res = inventario.load_inventario(conn, libro([["1", "661-6403", 3], ["2", "661-7481", 4]], cab), "boh.xlsx", "2026-12-14", USUARIO)
    assert res["columnas"]["cantidad"] == "Unrestricted Stock" and res["unidades"] == 7
