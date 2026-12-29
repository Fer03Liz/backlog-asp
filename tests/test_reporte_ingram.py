"""Daily Backlog en la plantilla «Ingram Update Template» de Apple."""
import io
import json
import uuid
from datetime import date

import pytest

from backlog_asp import config
from backlog_asp.application import contexto, reporte_cuentas, reporte_ingram, reportes
from backlog_asp.domain.calendario import Calendar
from backlog_asp.domain import catalogos
from backlog_asp.infrastructure import database, esquema

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea y borra su propio esquema: solo en una base de prueba")
USUARIO = {"id": None, "username": "prueba", "full_name": "Prueba"}
TITULOS_APPLE = ["Soldto", "Notifctn", "Line_item", "Key_Notif", "Assembly", "Description_Assembly", "Created_on", "PO_Number",
                 "Ship_to", "List_Name", "Country", "Material_desc", "Serial_No", "Warranty_coverage", "Report_date",
                 "Product Family", "Age", "Repair Strategy", "Product Description", "Option", "Initial ETA Resolution",
                 "Comments", "Aging", "Notes", "FLAG Resolution (Initial)", "Ingram Status", "New ETA Ingram", "Diff ETA (Days)",
                 "ETA Delay Reason", "Missed Reason", "Aging Repair (Ingram)", "FLAG Resolution (Ingram)", "Last Updated",
                 "Observations / Action Plan"]


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", "2026-12-15")          # martes
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def caso(conn, n, parte, ship_to="1923001", nombre="ISHOP UNO", opcion="In Transit", eta="2026-12-18", creado="2026-12-09", extra=None):
    c = {"key_notif": f"{n:08d}|01", "notifctn": str(n), "line_item": 1, "assembly": parte, "created_on": creado, "ship_to": ship_to,
         "list_name": nombre, "option_jenny": opcion, "eta_jenny": eta, "tracking": "[]", "subs": "[]", "first_seen": "2026-12-14",
         "last_seen": "2026-12-14", "source_status": "abierto", "estado": "Nuevo", "aprobacion_kam": "No requiere", "warranty": "LP",
         "po_number": "20486104", "product_family": "iphone", "report_date": "2026-12-09", "repair_strategy": "Z1.1",
         "comments_jenny": "Tracking Number: ACSP006775", **(extra or {})}
    conn.execute(f"INSERT INTO cases({','.join(c)}) VALUES({','.join('?' * len(c))})", list(c.values()))


def libro(data):
    import openpyxl
    return openpyxl.load_workbook(io.BytesIO(data))


def test_columnas_son_las_de_la_plantilla_de_apple():
    assert reporte_ingram.TITULOS == TITULOS_APPLE and len(TITULOS_APPLE) == 34
    assert [reporte_ingram._letra(t) for t in ("Option", "Aging", "FLAG Resolution (Initial)", "New ETA Ingram", "Diff ETA (Days)",
                                               "Aging Repair (Ingram)", "FLAG Resolution (Ingram)", "Observations / Action Plan")] \
        == ["T", "W", "Y", "AA", "AB", "AE", "AF", "AH"]


def test_banderas_como_las_formulas_de_la_plantilla():
    b = reporte_ingram.BANDERA
    assert reporte_ingram.bandera(25, False) == b["amarillo"] and reporte_ingram.bandera(26, False) == b["rojo"]   # 25 no pasa de 25
    assert reporte_ingram.bandera(20, False) == b["verde"] and reporte_ingram.bandera(21, False) == b["amarillo"]
    assert reporte_ingram.bandera(3, True) == b["rojo"]                      # To be Defined siempre rojo
    assert reporte_ingram.bandera(None, False) == b["verde"]


def test_estado_de_ingram():
    e = reporte_ingram.estado_ingram
    assert e({"finalizado": "2026-12-16"}) == "Dispatched"
    assert e({"aprobacion_cliente": "FG", "aprobacion_kam": "Pendiente"}) == "Quoting"
    assert e({"aprobacion_cliente": "FG", "aprobacion_kam": "Aprobada", "confirmacion_cliente": "Pendiente"}) == "Waiting Customer Confirmation"
    assert e({"aprobacion_cliente": "FG", "aprobacion_kam": "Aprobada", "confirmacion_cliente": "Aprobada"}) == "FG in Transit"
    assert e({"aprobacion_cliente": "WUR", "aprobacion_kam": "Pendiente"}) == "Waiting Customer Confirmation"
    assert e({"aprobacion_cliente": "WUR", "aprobacion_kam": "Aprobada", "confirmacion_cliente": "Aprobada"}) == "Prepare to Ship"
    assert e({"llegada_fuente": "Inventario propio", "inventario": {"via": "parte"}}) == "Prepare to Ship"
    assert e({"option_jenny": "In Transit", "llegada_fuente": "Recibido", "estado": "En gestión"}) == "Waiting Intransit AWB"
    assert e({"compra_miami": {"proveedor": "CEVA Colombia"}}) == "Prepare to Ship"
    assert e({"compra_miami": {"proveedor": None}}) == "In Transit Miami"
    assert e({"option_jenny": "OH"}) == "Prepare to Ship"
    assert e({"option_jenny": "Refund"}) == "Waiting Customer Confirmation"
    assert e({"option_jenny": "In Transit", "kgb_match": "guia_no_kgb"}) == "Waiting Intransit AWB"
    assert e({"option_jenny": "In Transit", "kgb_match": "guia_parte"}) == "Waiting Intransit AWB"
    assert e({"option_jenny": "Miami"}) == "In Transit Miami"


def test_missed_reason_es_el_motivo_del_backlog():
    """El motivo del backlog es la lista de Missed Reason de Apple: sale tal cual, sin traducir."""
    r = reporte_ingram.razon_perdida
    assert reporte_ingram.RAZONES_PERDIDA == catalogos.MOTIVOS and len(catalogos.MOTIVOS) == 7
    assert r({"motivo": None}) is None
    for m in catalogos.MOTIVOS:
        assert r({"motivo": m, "option_jenny": "OH"}) == m
    assert r({"motivo": "Pico de demanda"}) is None                           # un nombre del catálogo anterior no sale en el reporte


def test_razon_del_retraso_es_una_lista_corta_y_sin_other():
    r = lambda c, estado="Prepare to Ship", nueva="2026-12-21", inicial="2026-12-18": reporte_ingram.razon_retraso(
        {"alerts": [], **c}, estado, nueva, inicial)
    assert reporte_ingram.RAZONES_RETRASO == ["Delay Shipping Apple", "Delay Execution Ingram", "Delay Shipping Ingram",
                                              "Delay Supplier FGs", "Delay Customer Confirmation", "No Inventory"]
    assert not {"Other", "New Line in Progress", "Purchasing AC", "In Transit to Miami"} & set(reporte_ingram.ESTADOS)
    assert r({}, nueva="2026-12-18") is None and r({}, nueva="2026-12-17") is None and r({}, "Dispatched") is None
    assert r({"aprobacion_cliente": "FG"}, "Quoting") == "Delay Customer Confirmation"
    assert r({"aprobacion_cliente": "WUR"}, "Waiting Customer Confirmation") == "Delay Customer Confirmation"
    assert r({"option_jenny": "Refund"}, "Waiting Customer Confirmation") == "Delay Customer Confirmation"
    assert r({"aprobacion_cliente": "FG"}, "FG in Transit") == "Delay Execution Ingram"
    assert r({"option_jenny": "Miami"}, "In Transit Miami") == "No Inventory"
    assert r({"option_jenny": "OH"}) == "No Inventory" and r({"option_jenny": "To be Defined"}, "Quoting") == "No Inventory"
    assert r({"option_jenny": "OH", "compra_miami": {"proveedor": "CEVA Colombia"}}) == "Delay Shipping Apple"
    assert r({"option_jenny": "In Transit"}, "Waiting Intransit AWB") == "Delay Shipping Apple"
    assert r({"estado": "Recibido"}) == "Delay Shipping Ingram"
    # una ETA que se corrió lleva su razón aunque siga dentro de la fecha de Apple; una que se adelantó, no
    corrida = {"eta_anterior": "2026-12-15", "eta_causa": "La compra se demoró"}
    assert r(corrida, nueva="2026-12-17") == "Delay Execution Ingram"
    assert r({**corrida, "eta_anterior": "2026-12-18"}, nueva="2026-12-17") is None
    for causa, (razon, _) in catalogos.CAUSAS_ETA.items():
        assert r({"eta_anterior": "2026-12-15", "eta_causa": causa}) == razon and razon in reporte_ingram.RAZONES_RETRASO


def test_observacion_justifica_la_eta_mayor_a_la_de_apple():
    class Ctx:
        cal = Calendar([])
        tol = 2
        kgb_date = "2026-12-15"
    obs = lambda c, estado, nueva, inicial: reporte_ingram.observaciones({"alerts": [], **c}, Ctx, estado, nueva, inicial)
    # ETA de Apple en sábado: se explica el día hábil
    assert obs({}, "Prepare to Ship", "2026-12-21", "2026-12-19") == \
        "Apple ETA 12/19 falls on a Saturday (non-business day); first business day is 12/21."
    assert obs({}, "Prepare to Ship", "2026-12-22", "2026-12-18") == \
        "Receiving and dispatch handling on the next business day after Apple ETA 12/18: 12/22."
    assert "after the Apple ETA + 2 days limit (12/20)" in obs({"limite_fr": "2026-12-20"}, "Prepare to Ship", "2026-12-22", "2026-12-18")
    assert obs({}, "Prepare to Ship", "2026-12-18", "2026-12-18") is None
    assert obs({}, "Dispatched", "2026-12-16", "2026-12-18") == "Dispatched on 12/16. Within initial ETA (12/18)."
    assert obs({}, "Dispatched", "2026-12-21", "2026-12-18") == "Dispatched on 12/21. After initial ETA (12/18)."
    assert obs({"alerts": [{"code": "GUIA_NO_KGB"}], "tracking_list": ["ACSP1"]}, "Prepare to Ship", "2026-12-18", "2026-12-18") \
        == "Tracking ACSP1 not visible in KGB as of 12/15."


def test_filas_y_excel_de_la_plantilla(conn):
    caso(conn, 1, "661-10001")
    caso(conn, 2, "661-10002", ship_to="1923002", nombre="MAC CENTER DOS", opcion="To be Defined", eta="2026-12-18")
    caso(conn, 3, "661-10003", extra={"finalizado": "2026-12-14", "finalizado_por": "x"})            # despachada, Apple aún la lista
    caso(conn, 4, "661-10004", extra={"source_status": "cerrado", "closed_on": "2026-12-14"})        # ya no está en el archivo
    conn.commit()
    ctx = contexto.Context(conn)
    rows = reporte_ingram.filas(conn, ctx)
    assert [f["Notifctn"] for f in rows] == ["1", "2", "3"]
    uno = rows[0]
    assert uno["Soldto"] == "1919847" and uno["Country"] == "Colombia"
    assert uno["Age"] == 6 and uno["Aging"] == 9                                   # 15-dic menos 9-dic; ETA 18-dic menos 9-dic
    assert uno["FLAG Resolution (Initial)"] == "🟢" and uno["Last Updated"] == "2026-12-15"
    assert rows[1]["FLAG Resolution (Initial)"] == "🔴"                              # To be Defined
    assert rows[2]["Ingram Status"] == "Dispatched" and rows[2]["New ETA Ingram"] == "2026-12-14"

    wb = libro(reporte_ingram.excel(rows))
    assert wb.sheetnames == ["Summary & Instructions", "Backlog"]
    ws = wb["Backlog"]
    assert [c.value for c in ws[1]] == TITULOS_APPLE
    assert ws["A2"].value == 1919847 and ws["B2"].value == 1 and ws["D2"].value == "00000001|01"
    assert ws["Y2"].value == '=IF(T2="To be Defined","🔴",IF(W2>25,"🔴",IF(W2>20,"🟡","🟢")))'
    assert ws["AB2"].value == '=IF(OR(AA2="",U2=""),"",AA2-U2)' and ws["AE2"].value == '=IF(AA2="","",AA2-G2)'
    assert ws["AF3"].value.startswith('=IF(AA3="","⚪"') and ws["AF3"].value.endswith('"🟢"))))')
    assert ws["G2"].value.date() == date(2026, 12, 9) and ws["G2"].number_format == "mm/dd/yy"
    assert ws["U2"].value.date() == date(2026, 12, 18)
    assert ws.freeze_panes == "E2" and ws.auto_filter.ref == "A1:AH4"
    validaciones = {str(v.sqref): v.formula1 for v in ws.data_validations.dataValidation}
    assert "Dispatched" in validaciones["Z2:Z1000"] and validaciones["AC2:AC1000"].endswith("No Inventory\"")
    assert "Demand_Increased / TSL=0" in validaciones["AD2:AD1000"]
    res = wb["Summary & Instructions"]
    assert res["B7"].value == "=COUNTA(Backlog!$D$2:$D$4)" and res["I7"].value.startswith("=IFERROR(COUNTIF(Backlog!$AB$2:$AB$4")
    assert res["C11"].value == "=COUNTIF(Backlog!$P$2:$P$4,B11)"


def test_excel_para_el_cliente_sin_datos_internos(conn):
    caso(conn, 1, "661-10001", extra={"motivo": "Demand_Increased / TSL < Demand", "notes_jenny": "nota de Apple"})
    conn.commit()
    ctx = contexto.Context(conn)
    interno = reporte_ingram.filas(conn, ctx)[0]
    assert interno["PO_Number"] == "20486104" and interno["Missed Reason"] == "Demand_Increased / TSL < Demand" and interno["Notes"]
    cliente = reporte_ingram.filas(conn, ctx, interno=False)[0]
    assert all(cliente[k] is None for k in reporte_ingram.INTERNAS) and cliente["Reason detail"] is None
    assert cliente["Notifctn"] == "1" and cliente["List_Name"] == "ISHOP UNO"
    wb = libro(reporte_ingram.excel([cliente], resumen=False))
    assert wb.sheetnames == ["Backlog"] and wb["Backlog"]["H2"].value is None and wb["Backlog"]["AD2"].value is None


def test_texto_con_formula_no_se_ejecuta(conn):
    caso(conn, 1, "661-10001", extra={"comments_jenny": "=HYPERLINK(\"http://x\")"})
    conn.commit()
    rows = reporte_ingram.filas(conn, contexto.Context(conn))
    assert libro(reporte_ingram.excel(rows, resumen=False))["Backlog"]["V2"].value == "'=HYPERLINK(\"http://x\")"


def test_reporte_backlog_de_la_pagina_es_la_plantilla(conn):
    caso(conn, 1, "661-10001", extra={"motivo": "Logistics / Apple transportation"})
    caso(conn, 2, "661-10002", ship_to="1923002", nombre="MAC CENTER DOS", extra={"finalizado": "2026-12-14"})
    conn.commit()
    rep = reportes.generar(conn, "backlog")
    assert [c["titulo"] for c in rep["columnas"]] == TITULOS_APPLE and rep["total"] == 2
    assert rep["resumen"][0]["Lines"] == 1 and rep["resumen"][0]["Reason"] == "Back order"       # participación por motivo sigue
    assert any("Missed Reason" in a for a in rep["advertencias"])
    data, nombre = reportes.descargar(conn, USUARIO, "backlog")
    assert nombre == "Backlog_Ingram_2026_12_15.xlsx"
    wb = libro(data)
    assert wb.sheetnames == ["Summary & Instructions", "Backlog"] and wb["Backlog"].max_row == 3
    data, nombre = reportes.descargar_participacion(conn, USUARIO)                               # aparte, uso interno
    hoja = libro(data)["Participación por motivo"]
    assert nombre == "Participacion_por_motivo_2026_12_15.xlsx" and hoja["C2"].value == 1 and hoja["A" + str(hoja.max_row)].value == "Total"
    # los demás reportes no cambian
    assert reportes.descargar(conn, USUARIO, "eta_tiendas")[1].startswith("Out-of-Stock_ETA_por_tienda")


def test_descargar_solo_lo_seleccionado(conn):
    caso(conn, 1, "661-10001")
    caso(conn, 2, "661-10002")
    caso(conn, 3, "661-10003")
    conn.commit()
    ctx = contexto.Context(conn)
    data, nombre = reporte_ingram.descargar(conn, USUARIO, ctx, keys=["00000002|01", "00000003|01", "no-existe"])
    assert [c.value for c in libro(data)["Backlog"]["D"][1:]] == ["00000002|01", "00000003|01"]
    from backlog_asp.domain.errores import ErrorNegocio
    with pytest.raises(ErrorNegocio):
        reporte_ingram.descargar(conn, USUARIO, ctx, keys=["no-existe"])
    assert len(libro(reporte_ingram.descargar(conn, USUARIO, ctx)[0])["Backlog"]["D"]) == 4


def test_un_correo_por_cuenta_con_el_excel_de_la_plantilla(conn):
    """Un solo correo para Mac Center y uno para iShop (no uno por ship-to); el adjunto es la plantilla de Apple de esa cuenta."""
    caso(conn, 1, "661-10001", ship_to="1923001", nombre="MAC CENTER NORTE", opcion="Miami", extra={"motivo": "Sin TSL"})
    caso(conn, 2, "661-10002", ship_to="1923002", nombre="MAC CENTER SUR", opcion="Miami")
    caso(conn, 3, "661-10003", ship_to="1923003", nombre="ISHOP UNICENTRO", opcion="Miami")
    caso(conn, 4, "661-10004", ship_to="1923003", nombre="ISHOP UNICENTRO", opcion="Miami", extra={"finalizado": "2026-12-14"})
    conn.commit()
    ctx = contexto.Context(conn)
    grupos = reporte_cuentas.armar(conn, ctx)
    assert list(grupos) == ["ISHOP COLOMBIA SAS", "MAC CENTER COLOMBIA SAS"]
    assert [f["Notifctn"] for f in grupos["MAC CENTER COLOMBIA SAS"]["plantilla"]] == ["1", "2"]
    assert [f["Ship_to"] for f in grupos["MAC CENTER COLOMBIA SAS"]["plantilla"]] == ["1923001", "1923002"]
    assert {f["Ship_to"] for f in grupos["ISHOP COLOMBIA SAS"]["plantilla"]} == {"1923003"}
    assert [f["Ingram Status"] for f in grupos["ISHOP COLOMBIA SAS"]["plantilla"]] == ["In Transit Miami", "Dispatched"]
    assert reporte_cuentas._tiendas(grupos["MAC CENTER COLOMBIA SAS"]) == ["1923001", "1923002"]

    wb = libro(reporte_cuentas._excel(grupos["MAC CENTER COLOMBIA SAS"]))
    assert wb.sheetnames == ["Casos", "Backlog"] and wb["Backlog"].max_row == 3
    ws = wb["Backlog"]
    assert [c.value for c in ws[1]] == TITULOS_APPLE
    assert ws["H2"].value is None and ws["AD2"].value is None and ws["AH2"].value is None     # sin PO ni datos internos
    assert ws["AA2"].value is not None and ws["Z2"].value == "In Transit Miami"
    assert libro(reporte_cuentas._excel(grupos["ISHOP COLOMBIA SAS"])).sheetnames == ["Casos", "Backlog", "Despachadas"]

    correo = reporte_cuentas._correo(conn, ctx, "MAC CENTER COLOMBIA SAS", grupos["MAC CENTER COLOMBIA SAS"], "Equipo")
    assert correo["subject"].startswith("Estado de sus reparaciones – MAC CENTER") and "New ETA Ingram" in correo["body"]
    assert reporte_cuentas._archivo("MAC CENTER COLOMBIA SAS", "2026-12-15") == "Backlog_Ingram_MAC_CENTER_COLOMBIA_SAS_2026_12_15.xlsx"
    data, nombre, tipo = reporte_cuentas.descargar(conn, USUARIO, ctx, "ISHOP COLOMBIA SAS")
    assert nombre == "Backlog_Ingram_ISHOP_COLOMBIA_SAS_2026_12_15.xlsx" and tipo == reporte_cuentas.XLSX
    import zipfile
    todas, nombre, tipo = reporte_cuentas.descargar(conn, USUARIO, ctx)
    assert tipo == "application/zip" and sorted(zipfile.ZipFile(io.BytesIO(todas)).namelist()) == [
        "Backlog_Ingram_ISHOP_COLOMBIA_SAS_2026_12_15.xlsx", "Backlog_Ingram_MAC_CENTER_COLOMBIA_SAS_2026_12_15.xlsx"]
