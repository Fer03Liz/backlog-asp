"""28-dic-2026: el reporte a Apple sale del último enviado, el ZROS, el inventario y el KGB del día."""
import io
import json
import uuid
from datetime import date

import openpyxl
import pytest

from backlog_asp import config
from backlog_asp.application import cargas_reporte, contexto, inventario, reporte_ingram
from backlog_asp.application.cargas import load_tsl
from backlog_asp.domain.errores import LoadError
from backlog_asp.domain.partes import norm_part
from backlog_asp.infrastructure import database, esquema

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea su propio esquema: solo en una base de prueba")
U = {"id": None, "username": "prueba", "role": "admin"}
HOY, AYER = "2026-12-28", "2026-12-24"
COLUMNAS_ZROS = cargas_reporte.ZROS_REQUIRED + ["Name of ship-to party"]


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", HOY)
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def libro(**hojas) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for nombre, filas in hojas.items():
        ws = wb.create_sheet(nombre.replace("_", " "))
        for f in filas:
            ws.append(f)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def caso(conn, key, parte, opcion="In Transit", **x):
    notif, linea = key.split("|")
    fila = {"key_notif": key, "notifctn": notif, "line_item": int(linea), "assembly": parte, "option_jenny": opcion, "eta_jenny": "2026-12-24",
            "created_on": "2026-12-15", "first_seen": AYER, "last_seen": HOY, "ship_to": "1", "list_name": "MAC CENTER", "tracking": "[]",
            "subs": "[]", "source_status": "abierto", "estado": "Nuevo", "updated_at": HOY, **x}
    conn.execute(f"INSERT INTO cases({','.join(fila)}) VALUES({','.join('?' * len(fila))})", list(fila.values()))


def enviado(conn, *lineas, fecha=AYER):
    """lineas = (key, estado, eta, razón, motivo, observación[, soldto])"""
    filas = [cargas_reporte.REPORTE_REQUIRED] + [[k, (r or [1919847])[0], e, date.fromisoformat(eta), raz, mot, obs] for k, e, eta, raz, mot, obs, *r in lineas]
    return cargas_reporte.load_reporte(conn, libro(Backlog=filas), f"Backlog_Ingram_{fecha.replace('-', '_')}.xlsx", None, U)


def zros(conn, *lineas):
    """lineas = (orden, notificación, material, parte, entrega, fecha de entrega, salida contable, rechazo)"""
    filas = [COLUMNAS_ZROS] + [[o, "10", f"0{n}", rech, m, p, 1, gi, ent, date.fromisoformat(f) if f else None, "TIENDA"]
                               for o, n, m, p, ent, f, gi, rech in lineas]
    return cargas_reporte.load_zros(conn, libro(Sheet1=filas), "consolidado_Zros.xlsx", HOY, U)


def existencias(conn, *lineas):
    filas = [["External Long Material Number", "Plant", "Storage Location", "Unrestricted"]] + [[m, "CO30", b, q] for m, b, q in lineas]
    return inventario.load_inventario(conn, libro(Sheet1=filas), "Inventario 28-12-2026.xlsx", None, U)


def guia(conn, trk, parte, edd, tabla="kgb", qty=1):
    conn.execute(f"INSERT INTO {tabla}(tracking, prod_id, prod_norm, status, edd, qty) VALUES(?,?,?,'In Transit',?,?)", (trk, parte, norm_part(parte), edd, qty))


def reporte(conn) -> tuple:
    conn.commit()
    filas, avisos = reporte_ingram.filas_y_avisos(conn, contexto.Context(conn))
    return {f["Key_Notif"]: f for f in filas}, avisos


def ver(f) -> tuple:
    return f["Ingram Status"], f["New ETA Ingram"], f["ETA Delay Reason"], f["Observations / Action Plan"]


def ajustar(conn, **valores):
    for k, v in valores.items():
        conn.execute("UPDATE settings SET value=? WHERE [key]=?", (v, k))


def test_sin_reporte_enviado_sale_como_antes_y_avisa(conn):
    caso(conn, "300|01", "661-1000")
    filas, avisos = reporte(conn)
    assert filas["300|01"]["Ingram Status"] == "Waiting Intransit AWB" and "último reporte enviado" in avisos[0]


def test_el_motivo_no_cambia_y_el_caso_toma_lo_enviado(conn):
    caso(conn, "300|01", "661-1000", "Miami", motivo="Demand_Increased / TSL=0")
    r = enviado(conn, ("300|01", "In Transit Miami", "2027-01-14", "No Inventory", "No inventory / No inventory", "No stock in Miami or Colombia.", 460239))
    assert (r["motivos"], r["etas"]) == (1, 1)
    c = conn.execute("SELECT * FROM cases").fetchone()
    assert (c["motivo"], c["eta_ingram"], c["soldto_apple"]) == ("No inventory / No inventory", "2027-01-14", "460239")
    f = reporte(conn)[0]["300|01"]
    assert ver(f) == ("In Transit Miami", "2027-01-14", "No Inventory", "No stock in Miami or Colombia.")      # la fecha prometida se respeta
    assert f["Missed Reason"] == "No inventory / No inventory" and str(f["Soldto"]) == "460239"


def test_dispatched_solo_con_entrega_en_el_zros(conn):
    for n in ("300", "400", "500"):
        caso(conn, f"{n}|01", "661-1000", "OH", finalizado="2026-12-23", estado="Despachado")
    enviado(conn, *[(f"{n}|01", "Prepare to Ship", "2026-12-28", "Delay Execution Ingram", "No inventory / No inventory",
                     "Purchased from CEVA (661-1000); delivery pending.") for n in ("300", "400", "500")])
    zros(conn, ("71", "300", "10", "661-1000", "8111", HOY, 0, None), ("72", "400", "10", "661-1000", None, None, 0, None),
         ("73", "500", "10", "661-1000", "8000", "2026-12-10", 1, None))                     # la entrega vieja fue de otra unidad del caso
    filas, avisos = reporte(conn)
    assert ver(filas["300|01"])[0] == "Dispatched" and "delivery 8111" in ver(filas["300|01"])[3]
    assert ver(filas["400|01"]) == ("Prepare to Ship", "2027-01-06", "Delay Execution Ingram",
                                    "Purchased from CEVA (661-1000); delivery pending. ETA moved from 12/28 to 1/6.")
    assert filas["500|01"]["Ingram Status"] == "Prepare to Ship"
    assert any("no tienen entrega en el ZROS" in a and "400|01, 500|01" in a for a in avisos)


def test_el_stock_descuenta_lo_entregado_sin_salida_contable(conn):
    zros(conn, ("71", "900", "10", "661-1000", "8111", "2026-12-23", 0, None), ("72", "300", "10", "661-1000", None, None, 0, None),
         ("73", "400", "20", "661-2000", None, None, 0, "10"))
    r = existencias(conn, ("0010", "1000", 1), ("0020", "1000", 1), ("0099", "1000", 5))
    assert r["partes"] == 2 and r["sin_parte"] == 1
    caso(conn, "300|01", "661-1000", None, first_seen=HOY, eta_jenny=None)
    caso(conn, "400|01", "661-2000", None, first_seen=HOY, eta_jenny=None)
    enviado(conn, ("1|01", "Quoting", "2027-01-05", None, None, None))
    filas, avisos = reporte(conn)
    assert filas["300|01"]["Observations / Action Plan"].startswith("To be defined") and filas["300|01"]["New ETA Ingram"] == "2027-01-20"   # 15 hábiles
    assert ver(filas["400|01"]) == ("Prepare to Ship", "2027-01-05", "Delay Shipping Ingram", "661-2000 in Ingram stock; not dispatched due to system issue (IWM outage).")
    assert filas["400|01"]["Missed Reason"] == "Systems / Shipment pending"
    assert any("orden de SAP rechazada" in a and "400|01" in a for a in avisos) and any("IWM figura como caído" in a for a in avisos)
    assert contexto.Context(conn).inv_por_parte["661-1000"] == 0                              # y tampoco se ofrece en la pantalla
    ajustar(conn, iwm_caido="0", eta_desde="")
    f = reporte(conn)[0]["400|01"]
    assert (f["New ETA Ingram"], f["Observations / Action Plan"]) == ("2026-12-30", "661-2000 in Ingram stock; pending dispatch.")


def test_la_bodega_1200_es_solo_del_reemplazo(conn):
    zros(conn, ("71", "300", "10", "LZ661-2000", None, None, 0, None))
    existencias(conn, ("10", "1200", 1))
    cargas_reporte.load_seguimiento(conn, libro(WUR=[["ListName", "Notifctn", "PartNumberSubstitute", "status"], ["T", 300, "LZ661-2000", "GSX"]]), "SEGUIMIENTO.xlsx", HOY, U)
    caso(conn, "200|01", "LZ661-2000", None, created_on="2026-12-01", first_seen=HOY)         # más antiguo, pero no es suya
    caso(conn, "300|01", "LL661-1000", "WUR")
    caso(conn, "300|02", "LZ661-2000", None, first_seen=HOY)
    enviado(conn, ("300|01", "Prepare to Ship", "2026-12-28", None, "Demand_Increased / TSL=0", "Approved; LZ661-2000 in Ingram stock, pending dispatch."))
    filas, _ = reporte(conn)
    assert "(reserved)" in filas["300|02"]["Observations / Action Plan"] and filas["300|02"]["Ingram Status"] == "Prepare to Ship"
    assert "added on line 02; PNS to be processed" in filas["300|01"]["Observations / Action Plan"]
    assert filas["200|01"]["Observations / Action Plan"].startswith("To be defined")


def test_guia_a_ingram_un_dia_y_a_ceva_tres(conn):
    guia(conn, "ACSP001111", "661-1000", "2027-01-08")
    guia(conn, "ACSP002222", "661-2000", "2027-01-08", tabla="kgb_ceva")
    for k, p, g in (("300|01", "661-1000", "ACSP001111"), ("400|01", "661-2000", "ACSP002222"), ("500|01", "661-3000", "ACSP009999")):
        caso(conn, k, p, comments_jenny=f"Tracking Number: {g}", tracking=json.dumps([g]))
    enviado(conn, *[(k, "Waiting Intransit AWB", "2026-12-31", "Delay Shipping Apple", "Logistics / Apple transportation", "In transit.") for k in ("300|01", "400|01", "500|01")])
    filas, _ = reporte(conn)
    assert ver(filas["300|01"]) == ("Waiting Intransit AWB", "2027-01-12", "Delay Shipping Apple", "In transit (ACSP001111), EDD 1/8. ETA moved from 12/31 to 1/12.")
    assert filas["400|01"]["New ETA Ingram"] == "2027-01-14" and "to CEVA" in filas["400|01"]["Observations / Action Plan"]
    assert "tracking ACSP009999 not in KGB; no stock" in filas["500|01"]["Observations / Action Plan"]


def test_fg_demorado_por_el_proveedor(conn):
    cargas_reporte.load_seguimiento(conn, libro(SEGUIMIENTO_FG=[["x"], ["TIENDA", "# De caso", "Tienda", "Estado"], ["MAC CENTER", 300, "ISHOP", "PNS"]]), "SEGUIMIENTO.xlsx", HOY, U)
    caso(conn, "300|02", "011-0057", "FG")
    enviado(conn, ("300|02", "FG in Transit", "2026-12-28", "Delay Execution Ingram", "No inventory / No inventory", "FG line added; PO uploaded."))
    f = reporte(conn)[0]["300|02"]
    assert ver(f)[1:3] == ("2027-01-08", "Delay Execution Ingram")                            # iShop es quien lo vende
    conn.execute("UPDATE cases SET eta_causa='El proveedor del FG no ha entregado'")
    assert ver(reporte(conn)[0]["300|02"]) == ("FG in Transit", "2027-01-08", "Delay Supplier FGs",
                                               "FG purchased; supplier iShop has not delivered it. ETA moved from 12/28 to 1/8.")


def test_el_mismo_dia_sale_igual_a_lo_enviado(conn):
    caso(conn, "300|01", "661-1000", "Refund")
    linea = ("300|01", "Waiting Customer Confirmation", "2027-01-07", "Delay Customer Confirmation", "Demand_Increased / TSL=0",
             "Refund option; no part required, pending closure with the customer. ETA moved from 12/28 to 1/7.")
    enviado(conn, linea, fecha=HOY)
    f = reporte(conn)[0]["300|01"]
    assert ver(f) == (linea[1], linea[2], linea[3], linea[5]) and f["Missed Reason"] == linea[4]


def test_descargar_una_seleccion_no_cambia_el_reparto(conn):
    zros(conn, ("71", "300", "10", "661-1000", None, None, 0, None))
    existencias(conn, ("10", "1000", 1))
    caso(conn, "300|01", "661-1000", None, created_on="2026-12-01", first_seen=HOY)
    caso(conn, "400|01", "661-1000", None, first_seen=HOY)
    enviado(conn, ("1|01", "Quoting", "2027-01-05", None, None, None))
    conn.commit()
    sola, _ = reporte_ingram.filas_y_avisos(conn, contexto.Context(conn), keys=["400|01"])
    assert len(sola) == 1 and "stock; not dispatched" not in sola[0]["Observations / Action Plan"]


def test_archivos_que_no_sirven(conn):
    with pytest.raises(LoadError, match="ZROS o el TSL"):
        existencias(conn, ("10", "1000", 1))
    with pytest.raises(LoadError, match="ya no se usan: Other"):
        enviado(conn, ("300|01", "Other", "2027-01-05", None, None, "x"))
    load_tsl(conn, libro(Sheet1=[["SAP Primary Apple", "MPN", "MARC-MABST"], ["0010", "661-1000", 3]]), "TSL.xlsx", U)
    assert existencias(conn, ("10", "1000", 1))["partes"] == 1                                # el TSL también traduce el número de SAP
