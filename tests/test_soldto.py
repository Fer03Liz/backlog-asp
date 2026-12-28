"""Soldto de las tiendas: maestro con SAP ID, asignación (por nombre o a mano) y sus columnas en el reporte y el correo."""
import uuid

import pytest

from backlog_asp import config
from backlog_asp.application import contexto, reporte_cuentas, reporte_ingram, soldto
from backlog_asp.domain import soldto as regla
from backlog_asp.infrastructure import database, esquema
from test_reporte_ingram import TITULOS_APPLE, USUARIO, caso, libro

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea y borra su propio esquema: solo en una base de prueba")

SAP = {"PUNTO DE SERVICIOS SA": "231081", "ISHOP COLOMBIA SAS": "231042", "MAC CENTER COLOMBIA SAS": "230838",
       "CARLOS ANDRES PINILLA MONTOYA": "231040", "WODEN COLOMBIA SAS": "318634", "PCMAC SERVICIOS Y VENTAS SA": "230523",
       "NEXUS HUMBERTO BECERRA Y CIA LTDA": "231041", "APPLE COLOMBIA S.A.S.": "231083-283253", "ANOVO COLOMBIA": "238186", "POWERMAC": None}


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", "2026-12-15")
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def test_el_maestro_trae_los_diez_soldto_con_su_sap_id(conn):
    assert {s["nombre"]: s["sap_id"] for s in soldto.maestro(conn)} == SAP
    assert [s["numero"] for s in soldto.maestro(conn)] == [1, 2, 3, 4, 5, 6, 7, 8, 12, 13]
    esquema.sembrar_soldto(conn.execute, "2026-12-15")          # idempotente: no duplica ni pisa
    soldto.guardar(conn, USUARIO, 2, "ISHOP COLOMBIA SAS", "999", "ISHOP")
    conn.commit()
    esquema.sembrar_soldto(conn.execute, "2026-12-15")
    assert {s["numero"]: s["sap_id"] for s in soldto.maestro(conn)}[2] == "999" and len(soldto.maestro(conn)) == 10


def test_la_tienda_se_asigna_por_su_nombre_y_nunca_se_adivina():
    maestro = [{"numero": n, "nombre": a, "sap_id": b, "claves": c} for n, a, b, c, _ in regla.MAESTRO]
    por = lambda nombre, manual=None: regla.resolver([nombre], maestro, manual)
    assert por("ISHOP UNICENTRO") == 2 and por("MAC CENTER NORTE") == 4 and por("MACCENTER SUR") == 4
    assert por("PCMAC BOGOTA") == 7 and por("PC MAC CALLE 80") == 7 and por("NEXUS CENTRO") == 8
    assert por("POWERMAC BOGOTA") == 3 and por("POWER MAC CALLE 80") == 3
    assert por("WODEN COLOMBIA") == 6 and por("ANOVO COLOMBIA") == 13
    assert por("PUNTO DE SERVICIOS NORTE") == 1 and por("PUNTO DE SERVICIO NORTE") == 1       # singular o plural: es el mismo
    assert por("COMPUDEMANO CENTRO") == 5 and por("COMPU DE MANO CENTRO") == 5 and por("CARLOS A. PINILLA") == 5
    assert por("TIENDA SIN MARCA") is None and por("") is None
    assert por("PC MAC CENTER") is None                      # calza con dos soldto: no se adivina
    assert por("TIENDA SIN MARCA", manual=5) == 5            # lo manual manda
    assert por("ISHOP UNICENTRO", manual=4) == 4
    # el nombre del backlog y el del archivo de tiendas no pueden apuntar a soldto distintos
    assert regla.resolver(["ISHOP UNO", "NEXUS UNO"], maestro) is None and regla.resolver(["ISHOP UNO", "X"], maestro) == 2


def test_el_reporte_de_jenny_no_lleva_nada_agregado(conn):
    """La plantilla de Apple queda exacta (A–AH): el soldto y su SAP ID salen en la hoja Casos, el asunto y el archivo."""
    caso(conn, 1, "661-10001", ship_to="1923001", nombre="MAC CENTER NORTE", opcion="Miami")
    conn.commit()
    ctx = contexto.Context(conn)
    filas = reporte_ingram.filas(conn, ctx)
    assert reporte_ingram.TITULOS == TITULOS_APPLE and len(TITULOS_APPLE) == 34
    assert not any("soldto name" in k.lower() or "sap" in k.lower() for k in filas[0])
    from openpyxl import Workbook
    wb = Workbook()
    reporte_ingram.hoja_backlog(wb.active, filas)
    ws = wb.active
    assert [c.value for c in ws[1]] == TITULOS_APPLE and ws.max_column == 34
    assert ws["AH1"].value == "Observations / Action Plan" and ws["AI1"].value is None


def test_la_asignacion_manual_manda_y_el_correo_sale_por_soldto(conn):
    caso(conn, 1, "661-10001", ship_to="1923001", nombre="MAC CENTER NORTE", opcion="Miami")
    caso(conn, 2, "661-10002", ship_to="1923002", nombre="MAC CENTER SUR", opcion="Miami")
    caso(conn, 3, "661-10003", ship_to="1923003", nombre="MULTIMARCA CENTRO", opcion="Miami")
    caso(conn, 4, "661-10004", ship_to="1923004", nombre="ISHOP UNICENTRO", opcion="Miami")
    conn.commit()
    grupos = reporte_cuentas.armar(conn, contexto.Context(conn))
    assert sorted(grupos) == ["ISHOP COLOMBIA SAS", "MAC CENTER COLOMBIA SAS", "MULTIMARCA"]       # la sin soldto va aparte
    assert grupos["MAC CENTER COLOMBIA SAS"]["soldto"]["sap_id"] == "230838" and grupos["MULTIMARCA"]["soldto"] is None
    resumen = {r["cuenta"]: r for r in reporte_cuentas.resumen(conn, contexto.Context(conn))}
    assert resumen["MAC CENTER COLOMBIA SAS"]["sap_id"] == "230838" and not resumen["MAC CENTER COLOMBIA SAS"]["sin_soldto"]
    assert resumen["MULTIMARCA"]["sin_soldto"] and resumen["MULTIMARCA"]["sap_id"] is None

    panel = {t["ship_to"]: t for t in soldto.panel(conn)["tiendas"]}
    assert panel["1923003"]["origen"] == "sin" and panel["1923001"]["origen"] == "nombre" and soldto.panel(conn)["sin_soldto"] == 1
    soldto.asignar(conn, USUARIO, "1923003", 5)                         # a mano: Carlos Andrés Pinilla
    conn.commit()
    grupos = reporte_cuentas.armar(conn, contexto.Context(conn))
    assert sorted(grupos) == ["CARLOS ANDRES PINILLA MONTOYA", "ISHOP COLOMBIA SAS", "MAC CENTER COLOMBIA SAS"]
    assert grupos["CARLOS ANDRES PINILLA MONTOYA"]["soldto"]["sap_id"] == "231040"
    assert {f["SAP ID (AR)"] for f in grupos["CARLOS ANDRES PINILLA MONTOYA"]["pendientes"]} == {"231040"}
    assert {t["ship_to"]: t["origen"] for t in soldto.panel(conn)["tiendas"]}["1923003"] == "manual"

    correo = reporte_cuentas._correo(conn, contexto.Context(conn), "MAC CENTER COLOMBIA SAS", grupos["MAC CENTER COLOMBIA SAS"], "Equipo")
    assert "SAP 230838" in correo["subject"] and "SAP ID 230838" in correo["body"]
    with pytest.raises(ValueError):
        soldto.asignar(conn, USUARIO, "1923003", 99)
    soldto.quitar(conn, USUARIO, "1923003")
    conn.commit()
    assert sorted(reporte_cuentas.armar(conn, contexto.Context(conn))) == ["ISHOP COLOMBIA SAS", "MAC CENTER COLOMBIA SAS", "MULTIMARCA"]


def test_excel_del_cliente_trae_su_caso_y_la_eta_estimada_de_despacho(conn):
    """La hoja «Casos» del adjunto: la reparación del cliente con la misma fecha de la plantilla de Apple y del correo."""
    from backlog_asp.application.reportes import _fecha_tienda
    from backlog_asp.application.correos import parametros_tienda
    caso(conn, 1, "661-10001", ship_to="1923001", nombre="MAC CENTER NORTE", opcion="Miami", extra={"serial_no": "SER123", "dispatch_id": "G111", "warranty": "OO", "repair_strategy": "Z8.2"})
    caso(conn, 2, "661-10002", ship_to="1923002", nombre="MAC CENTER SUR", opcion="Miami", extra={"po_number": "PO-INTERNO"})
    caso(conn, 3, "661-10003", ship_to="1923001", nombre="MAC CENTER NORTE", opcion="Miami", extra={"finalizado": "2026-12-14"})
    conn.commit()
    ctx = contexto.Context(conn)
    g = reporte_cuentas.armar(conn, ctx)["MAC CENTER COLOMBIA SAS"]
    wb = libro(reporte_cuentas._excel(g))
    assert wb.sheetnames == ["Casos", "Backlog", "Despachadas"]
    ws = wb["Casos"]
    assert [c.value for c in ws[1]] == ["Soldto", "SAP ID (AR)", "Tienda", "Ship-to", "Notificación", "Línea", "Parte",
                                       "Descripción", "Serial", "Garantía", "Repair Strategy", "Creado", "Días", "Estado", "Reemplazo", "ETA"]
    assert ws.max_row == 3                                           # solo lo pendiente; lo despachado va en su hoja
    fila = {c.value: ws.cell(row=2, column=n).value for n, c in enumerate(ws[1], start=1)}
    assert (fila["Soldto"], fila["SAP ID (AR)"], fila["Notificación"], fila["Serial"], fila["Garantía"], fila["Repair Strategy"]) == (
        "MAC CENTER COLOMBIA SAS", "230838", "1", "SER123", "OO", "Z8.2")
    assert "G111" not in {c.value for hoja in wb if hoja.title != "Backlog" for f_ in hoja.iter_rows() for c in f_}   # sin la reparación GSX
    ws2 = {c.value: ws.cell(row=3, column=n).value for n, c in enumerate(ws[1], start=1)}
    assert (ws2["Garantía"], ws2["Repair Strategy"]) == ("LP", "Z1.1")
    # la misma fecha que se muestra en la página, la del correo y la «New ETA Ingram» de la plantilla
    td, horizonte = parametros_tienda(ctx)
    c1 = next(c for c in contexto.load_cases(conn, ctx) if c["notifctn"] == "1")
    esperada = _fecha_tienda(c1, ctx, td, horizonte)[0]
    assert esperada and fila["ETA"].date().isoformat() == esperada
    assert wb["Backlog"]["AA2"].value.date().isoformat() == esperada
    assert wb["Backlog"].max_column == 34                              # la plantilla de Apple queda sin nada agregado
    assert g["pendientes"][0]["ETA"] == esperada
    # sin datos internos: el PO de Apple no sale en ninguna hoja
    assert "PO-INTERNO" not in {c.value for hoja in wb for fila_ in hoja.iter_rows() for c in fila_}
    correo = reporte_cuentas._correo(conn, ctx, "MAC CENTER COLOMBIA SAS", g, "Equipo")
    assert "<th" in correo["html"] and "ETA" in correo["html"] and "Repair Strategy" in correo["html"] and "Reparación (GSX)" not in correo["html"]
    assert "hoja Casos" in correo["body"]
