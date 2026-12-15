"""Compras a CEVA: tránsito de Ingram (no se compra) frente a tránsito de CEVA (se compra el día que llega) y ONHAND de CEVA."""
import io
import json
import uuid

import pandas as pd
import pytest

from backlog_asp import config
from backlog_asp.application import abastecimiento, ceva, compras_ceva, contexto
from backlog_asp.infrastructure import database, esquema

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea y borra su propio esquema: solo en una base de prueba")
USUARIO = {"id": None, "username": "prueba"}


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", "2026-12-15")          # martes
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def kgb(conn, trk, parte, cust, edd, status="In Transit", qty=1, evento=None, tabla="kgb"):
    conn.execute(f"""INSERT INTO {tabla}(tracking, poso, poso_item, prod_id, prod_norm, status, current_event, edd, qty, cust_id, ship_country)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (trk, "AFK1", "10", parte, parte, status, evento, edd, qty, cust, "CO"))


def ingram(conn, trk, parte, edd, **kw):
    kgb(conn, trk, parte, "0001919847", edd, **kw)


def de_ceva(conn, trk, parte, edd, **kw):
    kgb(conn, trk, parte, "0000460241", edd, tabla="kgb_ceva", **kw)


def caso(conn, n, parte, guia=None, creado="2026-12-10", opcion="In Transit", extra=None):
    c = {"key_notif": f"{n:08d}|01", "notifctn": str(n), "line_item": 1, "assembly": parte, "created_on": creado, "ship_to": "1923001",
         "list_name": "TIENDA UNO", "option_jenny": opcion, "eta_jenny": "2026-12-22", "tracking": json.dumps([guia] if guia else []),
         "subs": "[]", "first_seen": "2026-12-14", "last_seen": "2026-12-14", "source_status": "abierto", "estado": "Nuevo",
         "aprobacion_kam": "No requiere", "warranty": "LP", **(extra or {})}
    conn.execute(f"INSERT INTO cases({','.join(c)}) VALUES({','.join('?' * len(c))})", list(c.values()))


def calcular(conn):
    conn.commit()
    return compras_ceva.calcular(conn, contexto.Context(conn))


def test_ingram_no_se_compra_y_ceva_si(conn):
    ingram(conn, "GI1", "661-10001", "2026-12-22")
    de_ceva(conn, "GC1", "661-10002", "2026-12-18")                    # viernes
    caso(conn, 1, "661-10001", "GI1")
    caso(conn, 2, "661-10002", "GC1")
    r = calcular(conn)
    assert r["resumen"]["casos_ingram"] == 1 and r["resumen"]["unidades_ceva"] == 1
    ln = r["lineas"][0]
    assert ln["parte"] == "661-10002" and ln["origen"] == "transito_ceva" and ln["comprar_el"] == "2026-12-18"
    assert ln["llega_ingram"] == "2026-12-22" and ln["despacho"] == "2026-12-23"      # +2 días hábiles; despacho al día siguiente
    assert ln["casos"][0]["key_notif"] == "00000002|01" and ln["guias"] == ["GC1"] and not ln["comprar_hoy"]


def test_compra_el_dia_habil_siguiente_si_llega_en_fin_de_semana(conn):
    de_ceva(conn, "GC1", "661-10002", "2026-12-19")                    # sábado
    caso(conn, 1, "661-10002", "GC1")
    assert calcular(conn)["lineas"][0]["comprar_el"] == "2026-12-21"


def test_edd_vencida_se_compra_hoy_con_aviso(conn):
    de_ceva(conn, "GC1", "661-10002", "2026-12-10")
    caso(conn, 1, "661-10002", "GC1")
    ln = calcular(conn)["lineas"][0]
    assert ln["comprar_el"] == "2026-12-15" and ln["comprar_hoy"]
    assert "EDD_VENCIDA" in {a["code"] for a in ln["alertas"]}


def test_llegada_tras_cierre_y_cambio_de_solucion(conn):
    de_ceva(conn, "GC1", "661-10002", "2027-01-30", evento="Delivery Not Completed")
    caso(conn, 1, "661-10002", "GC1", creado="2026-12-01")
    ln = calcular(conn)["lineas"][0]
    assert {"LLEGA_TRAS_CIERRE", "CAMBIAR_SOLUCION"} <= {a["code"] for a in ln["alertas"]} and ln["nivel"] == "rojo"
    assert ln["eventos"] == ["Delivery Not Completed"]


def test_una_unidad_no_cubre_dos_casos_y_ship_backlog_no_es_transito(conn):
    de_ceva(conn, "GC1", "661-10002", "2026-12-18")
    de_ceva(conn, "GC2", "661-10003", "2026-12-18", status="Ship Backlog")
    caso(conn, 1, "661-10002", "GC1", creado="2026-12-01")
    caso(conn, 2, "661-10002", None, creado="2026-12-12")           # el más nuevo se queda sin unidad
    caso(conn, 3, "661-10003", None)
    r = calcular(conn)
    assert r["resumen"]["unidades_ceva"] == 1 and r["lineas"][0]["casos"][0]["key_notif"] == "00000001|01"
    assert r["resumen"]["casos_sin_transito"] == 2 and r["resumen"]["ceva_sin_despachar"] == 1


def test_sin_guia_gana_el_transito_que_llega_primero_a_ingram(conn):
    de_ceva(conn, "GC1", "661-10002", "2026-12-17")                # CEVA: compra el 17, llega a Ingram el 21
    ingram(conn, "GI1", "661-10002", "2026-12-18")                 # Ingram llega antes, sin comprar
    caso(conn, 1, "661-10002", None)
    r = calcular(conn)
    assert r["resumen"]["casos_ingram"] == 1 and r["resumen"]["unidades_ceva"] == 0


def test_casos_que_no_esperan_la_parte_se_omiten(conn):
    de_ceva(conn, "GC1", "661-10002", "2026-12-18", qty=3)
    caso(conn, 1, "661-10002", "GC1", opcion="OH")
    caso(conn, 2, "661-10002", "GC1", extra={"fecha_recepcion": "2026-12-14"})
    r = calcular(conn)
    assert r["resumen"]["casos_evaluados"] == 0 and r["resumen"]["casos_omitidos"] == 2


def test_stock_de_ceva_se_compra_hoy(conn):
    buf = io.BytesIO()
    pd.DataFrame({"SKU": ["661-10009"], "Description": ["X"], "ONHAND-REAL": [2]}).to_excel(buf, index=False)
    ceva.load_ceva(conn, buf.getvalue(), "ONHAND_2026-12-15.xlsx", "2026-12-15", USUARIO)
    caso(conn, 1, "661-10009", None, opcion="To be Defined")
    r = calcular(conn)
    ln = r["lineas"][0]
    assert ln["origen"] == "stock_ceva" and ln["comprar_hoy"] and ln["comprar_el"] == "2026-12-15"
    assert ln["llega_ingram"] == "2026-12-17" and r["resumen"]["unidades_stock"] == 1


def test_la_carga_del_kgb_separa_ingram_de_ceva(conn):
    filas = [("GI1", "661-10001", "0001919847", "Out of SLA"), ("GC1", "661-10002", "0000460241", "Out of SLA"),
             ("GX1", "661-10003", "0000827475", "Within SLA")]
    df = pd.DataFrame({"TRACKING_NR": [f[0] for f in filas], "PROD_ID": [f[1] for f in filas], "EDD": ["2026-12-20"] * 3,
                       "CUST_ID": [f[2] for f in filas], "STATUS_DESC": ["In Transit"] * 3, "CURRENT_EVENT": ["Depart Terminal"] * 3,
                       "DELIVERY_ID": ["QBW1", "QBW2", "QBW3"], "DELIVERY_QTY": [1, 2, 1], "SHIP_TO_COUNTRY_CD": ["CO"] * 3,
                       "IN_OUT_SLA_IND": [f[3] for f in filas]})
    buf = io.BytesIO()
    df.to_excel(buf, index=False)
    res = abastecimiento.load_kgb(conn, buf.getvalue(), "KGB_12.15.2026.xlsx", None, USUARIO)
    conn.commit()
    assert [r["prod_id"] for r in conn.execute("SELECT prod_id FROM kgb")] == ["661-10001"]
    assert [(r["prod_id"], r["qty"]) for r in conn.execute("SELECT prod_id, qty FROM kgb_ceva")] == [("661-10002", 2.0)]
    assert res["filas_ceva"] == 1
