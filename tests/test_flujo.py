"""Prueba de punta a punta contra SQL Server, en un esquema temporal que se borra al final (no toca `backlog`).
Con BACKLOG_DB_ENGINE=sqlite corre igual contra una base SQLite temporal (ver PRUEBAS.md).

Uso: poetry run pytest
- Por defecto genera un backlog, un KGB, Open Orders, precios, tiendas e inventario de prueba.
- Con BACKLOG_TEST_BACKLOG y BACKLOG_TEST_KGB (rutas a archivos reales) usa esos archivos.
Requiere SQL_SERVER_STRING_CONNECTION en el .env.
"""
import base64
import io
import os
import re
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest

os.environ["BACKLOG_DB_SCHEMA"] = f"backlog_test_{uuid.uuid4().hex[:8]}"
os.environ.setdefault("BACKLOG_HOY", date.today().isoformat())

import pandas as pd  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backlog_asp import config  # noqa: E402
from backlog_asp.domain import catalogos  # noqa: E402
from backlog_asp.application import motivos, reemplazos, sesiones  # noqa: E402
from backlog_asp.infrastructure import database, esquema  # noqa: E402
from backlog_asp.presentation.api.app import create_app  # noqa: E402

pytestmark = pytest.mark.skipif(not config.DATABASE_URL and config.DB_ENGINE != "sqlite",
                                reason="Sin SQL_SERVER_STRING_CONNECTION ni BACKLOG_DB_ENGINE=sqlite")
HOY = date.fromisoformat(os.environ["BACKLOG_HOY"])
F0 = HOY - timedelta(days=1)


def _xlsx(**hojas) -> bytes:
    out = io.BytesIO()
    with pd.ExcelWriter(out) as w:
        for nombre, df in hojas.items():
            df.to_excel(w, sheet_name=nombre, index=False)
    return out.getvalue()


def _backlog(n=40, desde=0) -> pd.DataFrame:
    filas = []
    opciones = ["In Transit", "OH", "Miami", "To be Defined", "FG"]
    for i in range(desde, desde + n):
        opt = opciones[i % len(opciones)]
        filas.append({
            "Key_Notif": f"{40000000 + i}|01", "Notifctn": 40000000 + i, "Line_item": 1,
            "Assembly": f"661-{40000 + i % 12}", "Description_Assembly": f"Parte de prueba ñ {i % 12}",
            "Created_on": pd.Timestamp(F0 - timedelta(days=i % 20)), "PO_Number": f"PO{i}",
            "Ship_to": f"46{i % 6:04d}", "List_Name": f"ISHOP TIENDA {i % 6}", "Warranty_coverage": "OO" if i % 3 else "LP",
            "Report_date": pd.Timestamp(F0), "Repair Strategy": "Z8.2" if i % 7 == 0 else "Z1",
            "Option": opt, "Initial ETA Resolution": pd.Timestamp(HOY + timedelta(days=(i % 9) - 3)),
            "Comments": f"Guía ACSP{100000 + i % 8} parte 661-{40000 + (i + 1) % 12}" if opt == "In Transit" else "",
            "Notes": "delayed" if i % 11 == 0 else "",
        })
    return pd.DataFrame(filas)


def _kgb() -> pd.DataFrame:
    return pd.DataFrame([{
        "TRACKING_NR": f"ACSP{100000 + i % 8}", "PROD_ID": f"661-{40000 + i % 12}", "EDD": pd.Timestamp(HOY + timedelta(days=i % 4)),
        "CUST_ID": "1919847" if i % 5 else "999999", "STATUS_DESC": "In Transit", "CURRENT_EVENT": "Shipment Delay" if i == 3 else "Departed",
        "DELIVERY_ID": f"D{i}", "DELIVERY_QTY": 1 + i % 2, "POSO_NR": f"SO{i % 10}", "POSO_ITEM_NR": f"{10 * (i % 3 + 1)}",
        "SHIP_TO_COUNTRY_CD": "CO" if i % 5 else "MX",
    } for i in range(30)])


def _open_orders() -> pd.DataFrame:
    return pd.DataFrame([{
        "Cust Num": "1919847", "Sales Ord#": f"SO{i}", "Item": "10", "Material Num": f"661-{40000 + i % 12}",
        "Remaining Qty": 2, "Status": "Backorder", "Recovery ETA": f"Recovery Date: 2026-Nov-{i % 20 + 1}",
        "Cust. PO num.": "12345" if i % 2 else "CHANNELFOC_X",
    } for i in range(15)])


@pytest.fixture(scope="module")
def app():
    conn = database.connect()
    try:
        esquema.init_db(conn)
        sesiones.create_user(conn, "admin.test", "Admin Prueba", "ClaveSegura2026", "admin", must_change=False)
        sesiones.create_user(conn, "atencion.test", "Atención", "ClaveAtencion2026", "atencion", must_change=False)
        sesiones.create_user(conn, "comprador.test", "Comprador", "ClaveCompra2026", "comprador", must_change=False)
        sesiones.create_user(conn, "supervisor.test", "Supervisor", "ClaveSuperv2026", "supervisor", must_change=False)
        # Las alertas de tránsito dependen de la fecha y reordenan los casos; se prueban en test_alertas_transito.py
        conn.execute("UPDATE settings SET value='0' WHERE [key]='cambio_solucion_dias'")
        conn.execute("UPDATE settings SET value='' WHERE [key]='recepcion_hasta'")
        conn.commit()
    finally:
        conn.close()
    yield create_app(init_db=False)
    conn = database.connect()
    try:
        esquema.drop_all(conn)
    finally:
        conn.close()


def entrar(app, u, p):
    x = TestClient(app)
    r = x.post("/api/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return x, {"X-CSRF-Token": x.get("/api/me").json()["csrf"]}


def test_flujo_completo(app):
    c = TestClient(app)
    assert c.get("/api/cases").status_code == 401
    assert c.post("/api/login", json={"username": "admin.test", "password": "mala"}).status_code == 401
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    me = c.get("/api/me").json()
    assert me["role"] == "admin" and me["hoy"] == HOY.isoformat()

    real_b, real_k = os.environ.get("BACKLOG_TEST_BACKLOG"), os.environ.get("BACKLOG_TEST_KGB")
    if real_b and real_k:
        nombre_b, data_b = Path(real_b).name, Path(real_b).read_bytes()
        nombre_k, data_k = Path(real_k).name, Path(real_k).read_bytes()
    else:
        bl = _backlog()
        nombre_b = f"backlog_{F0:%Y_%m_%d}.xlsx"
        data_b = _xlsx(Backlog=bl, Allocated=pd.DataFrame({"Key_Notif": ["x"]}))
        nombre_k, data_k = f"kgb_{F0:%Y_%m_%d}.xlsx", _xlsx(KGB=_kgb())

    # Cargas: CSRF, archivo repetido y en orden
    assert c.post("/api/upload/backlog", files={"file": (nombre_b, data_b)}).status_code == 403
    r = c.post("/api/upload/backlog", files={"file": (nombre_b, data_b)}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["resultado"]["nuevas"] > 0 and r.json()["resultado"]["soldto_vigilados"] == []     # validación diaria: nada de PowerMac
    assert c.post("/api/upload/backlog", files={"file": (nombre_b, data_b)}, headers=H).status_code == 409
    r = c.post("/api/upload/kgb", files={"file": (nombre_k, data_k)}, headers=H)
    assert r.status_code == 200, r.text
    if not real_b:
        r = c.post("/api/upload/openorders", files={"file": (f"Colombia-Open Orders Report-{F0:%b}.{F0.day}.{F0.year}.xlsx",
                                                            _xlsx(OO=_open_orders()))}, headers=H)
        assert r.status_code == 200, r.text
        precios = "Part,Precio de inventario,Precio de intercambio\n" + "\n".join(f"661-{40000 + i},{100000 + i},{50000}" for i in range(12))
        assert c.post("/api/upload/precios", files={"file": ("precios.csv", precios.encode())}, headers=H).status_code == 200
        tiendas = "shipto,shipto_name,city,Service manager,Coordinador\n" + "\n".join(
            f"1923{i:03d},ISHOP TIENDA {i},Bogotá,gerente{i}@tienda.com,coord@tienda.com" for i in range(6))
        r = c.post("/api/upload/shipto", files={"file": ("tiendas.csv", tiendas.encode())}, headers=H)
        assert r.status_code == 200 and r.json()["resultado"]["tiendas_asociadas"] == 6, r.text
        inv = "Parte,Cantidad,Bodega\n661-40001,3,BOG\n661-40005,1,BOG\n"
        assert c.post("/api/upload/inventario", files={"file": (f"inv_{F0:%Y_%m_%d}.csv", inv.encode())}, headers=H).status_code == 200
        sust = _xlsx(Hoja=pd.DataFrame([
            {"PrimaryPartNumber": "661-40001", "ITCPartNumber": "661-40001", "Priority": "R0", "DeletionIndicator": None},
            {"PrimaryPartNumber": "661-40001", "ITCPartNumber": "661-49001", "Priority": "R1", "DeletionIndicator": None},
            {"PrimaryPartNumber": "661-40001", "ITCPartNumber": "661-49002", "Priority": "R2", "DeletionIndicator": None},
            {"PrimaryPartNumber": "661-40002", "ITCPartNumber": "661-49003", "Priority": "R1", "DeletionIndicator": "X"}]))
        r = c.post("/api/upload/sustitutos", files={"file": ("sustitutos.xlsx", sust)}, headers=H)
        assert r.status_code == 200 and r.json()["resultado"]["sustitutos"] == 2 and r.json()["resultado"]["ignoradas"] == 2, r.text

    casos = c.get("/api/cases").json()["casos"]
    assert casos and all("alerts" in x for x in casos)
    assert any(x["kgb_match"].startswith("guia") for x in casos)
    assert any(x["sustitutos_oficiales"] == ["661-49001", "661-49002"] for x in casos if x["assembly"] == "661-40001")
    assert all(x["sustitutos_oficiales"] == [] for x in casos if x["assembly"] == "661-40002")
    assert all(isinstance(x["kgb_trae"], list) and isinstance(x["subs_clasif"], list) for x in casos)
    key = next(x["key_notif"] for x in casos if not x["fecha_despacho"])

    # Gestión, comentarios y detalle
    assert c.patch(f"/api/cases/{key}", json={"estado": "En gestión", "responsable": "Torre de control"}, headers=H).status_code == 200
    assert c.get("/api/me").json()["tema"] == "claro"
    assert c.put("/api/me/perfil", json={"full_name": "Admin Prueba", "firma": "", "tema": "verde"}, headers=H).status_code == 422
    assert c.put("/api/me/perfil", json={"full_name": "Admin Prueba", "firma": "", "tema": "oscuro"}, headers=H).status_code == 200
    assert c.get("/api/me").json()["tema"] == "oscuro"
    assert c.put("/api/me/perfil", json={"full_name": "Admin Prueba", "firma": ""}, headers=H).status_code == 200
    assert c.get("/api/me").json()["tema"] == "oscuro"
    assert any(x["fecha_resolucion"] for x in casos if x["pendiente"])
    assert c.patch(f"/api/cases/{key}", json={"motivo": "Inventado"}, headers=H).status_code == 422
    assert c.patch(f"/api/cases/{key}", json={"motivo": "Logistics / Apple transportation"}, headers=H).status_code == 200
    assert c.get(f"/api/cases/{key}").json()["caso"]["motivo"] == "Logistics / Apple transportation"
    assert c.post(f"/api/cases/{key}/comments", json={"text": "Confirmado con bodega <b>ok</b> ñ"}, headers=H).status_code == 200
    det = c.get(f"/api/cases/{key}").json()
    assert det["caso"]["estado"] == "En gestión" and det["comentarios"][0]["text"].endswith("ñ") and det["gestion"]

    # Guías y llegada
    g = c.get("/api/guides").json()["guias"]
    trk = next(x for x in g if x["en_kgb"])["guia"]
    assert c.post(f"/api/guides/{trk}/arrival", json={"fecha": me["hoy"]}, headers=H).json()["casos"] >= 1

    # Correos, tiendas, abastecimiento, indicadores, exportación
    em = c.get("/api/emails").json()
    assert em["grupos"]
    ship = em["grupos"][0]["ship_to"]
    assert c.put(f"/api/shipto/{ship}", json={"email": "tienda@ejemplo.com"}, headers=H).status_code == 200
    r = c.post(f"/api/emails/{ship}", json={"formato": "eml"}, headers=H)
    assert r.status_code == 200 and r.headers["content-type"].startswith("message/rfc822")
    assert c.post("/api/emails-lote", headers=H).status_code == 200
    rc = c.get("/api/reporte-cuentas").json()["cuentas"]
    assert rc and all(x["cuenta"] for x in rc)
    x = c.get("/api/reporte-cuentas/excel", params={"cuenta": rc[0]["cuenta"]})
    assert x.status_code == 200, x.text
    hojas = pd.read_excel(io.BytesIO(x.content), sheet_name=None)
    # el adjunto es el Backlog en la plantilla de Apple: las pendientes de la cuenta (y lo ya despachado que Apple aún lista)
    assert len(hojas["Backlog"]) >= rc[0]["pendientes"] and hojas["Backlog"]["New ETA Ingram"].notna().all()
    assert hojas["Backlog"]["PO_Number"].isna().all() and hojas["Backlog"]["Missed Reason"].isna().all()
    assert c.get("/api/reporte-cuentas/excel").headers["content-type"] == "application/zip"
    assert c.get("/api/reporte-cuentas/excel", params={"cuenta": "no existe"}).status_code == 404
    cta = {"cuenta": rc[0]["cuenta"]}
    x = c.post("/api/reporte-cuentas/html", json=cta, headers=H)
    assert x.status_code == 200 and "Copiar correo" in x.text and "Reparaciones pendientes" in x.text, x.text[:300]
    assert c.post("/api/reporte-cuentas/html", json={}, headers=H).headers["content-type"] == "application/zip"
    assert c.post("/api/reporte-cuentas/enviar", json={**cta, "para": "ajeno@gmail.com"}, headers=H).status_code == 422
    x = c.post("/api/reporte-cuentas/enviar", json={**cta, "para": "planeacion@ingrammicro.com", "cc": ""}, headers=H)
    if config.DB_ENGINE == "sqlite":          # en modo pruebas no se envía: queda el .eml
        assert x.status_code == 200 and x.json()["modo"] == "pruebas", x.text
    for url in ("/api/kpis", "/api/supply", "/api/kgb-colombia", "/api/miami", "/api/inventario/resumen", "/api/loads",
                "/api/settings", "/api/audit?limit=50", "/api/avisos", "/api/solicitudes", "/api/tiendas-alias",
                "/api/users", "/api/lotes", "/api/templates/precios"):
        assert c.get(url).status_code == 200, url
    parte = casos[0]["assembly"]
    assert c.get(f"/api/supply/{parte}").status_code == 200
    csv = c.get("/api/export/cases.csv").text
    assert csv.count("\n") > len(casos) // 2

    # Parámetros y festivos
    assert c.put("/api/settings", json={"settings": {"fr_tolerance_days": "3"}}, headers=H).status_code == 200
    assert c.get("/api/settings").json()["settings"]["fr_tolerance_days"] == "3"
    assert c.post("/api/holidays", json={"day": "2026-12-31", "name": "Cierre"}, headers=H).status_code == 200
    assert c.delete("/api/holidays/2026-12-31", headers=H).status_code == 200

    # Compras en Miami
    km = next(x["key_notif"] for x in casos if x["option_jenny"] == "Miami")
    r = c.post(f"/api/cases/{km}/miami", json={"fecha_compra": me["hoy"], "cantidad": 1}, headers=H)
    assert r.status_code == 200, r.text
    assert c.post(f"/api/cases/{km}/miami", json={"fecha_compra": me["hoy"]}, headers=H).status_code == 409
    assert c.patch(f"/api/miami/{r.json()['id']}", json={"accion": "recibida"}, headers=H).status_code == 200

    # Selección múltiple y deshacer
    claves = [x["key_notif"] for x in casos[:5]]
    r = c.post("/api/lote", json={"keys": claves, "cambios": {"novedad_despacho": "Lote"}, "comentario": "Revisado"}, headers=H)
    assert r.status_code == 200 and r.json()["comentarios"] == 5, r.text
    assert c.post(f"/api/lote/{r.json()['id']}/deshacer", headers=H).json()["casos"] == 5

    # Estados nuevos y novedad en despacho (se deja el caso como estaba); "Fecha a comunicar" ya no existe
    assert {"En cotización", "En autorización", "En tránsito por Miami", "Entregado"} <= set(me["estados"])
    kn = claves[0]
    antes = c.get(f"/api/cases/{kn}").json()["caso"]["estado"]
    assert c.patch(f"/api/cases/{kn}", json={"estado": "En cotización", "novedad_despacho": "Caja golpeada"}, headers=H).status_code == 200
    dn = c.get(f"/api/cases/{kn}").json()["caso"]
    assert dn["estado"] == "En cotización" and dn["novedad_despacho"] == "Caja golpeada"
    assert c.patch(f"/api/cases/{kn}", json={"estado": "Cotización enviada"}, headers=H).status_code == 422
    assert c.patch(f"/api/cases/{kn}", json={"estado": antes, "novedad_despacho": ""}, headers=H).status_code == 200

    # Atención gestiona casos (sin el motivo) y carga todos los archivos; el comprador registra el despacho una vez y pide el cambio;
    # el supervisor aprueba (el comprador no) y la administración sigue siendo solo del admin
    cl, hl = entrar(app, "atencion.test", "ClaveAtencion2026")
    assert cl.patch(f"/api/cases/{key}", json={"motivo": "Demand_Increased / TSL < Demand"}, headers=hl).status_code == 403
    assert cl.post("/api/upload/kgb", files={"file": ("kgb.csv", b"a,b\n1,2")}, headers=hl).status_code == 400   # pasa el permiso; el archivo no es un KGB
    assert cl.get("/api/users").status_code == 403
    perfil_a = cl.get("/api/me").json()
    assert perfil_a["puede_correos"] and perfil_a["puede_editar"] and not perfil_a["puede_motivo"] and not perfil_a["puede_comprar"]
    assert "shipto" in perfil_a["cargas"] and len(perfil_a["cargas"]) == 10
    assert cl.get("/api/emails").status_code == 200 and cl.get("/api/tienda/casos").status_code == 404
    assert cl.post(f"/api/cases/{key}/comments", json={"text": "Nota de atención"}, headers=hl).status_code == 200
    ce, he = entrar(app, "comprador.test", "ClaveCompra2026")
    assert ce.get("/api/me").json()["puede_editar"] and not ce.get("/api/me").json()["puede_aprobar"]
    assert ce.post(f"/api/emails/{ship}", json={"formato": "eml"}, headers=he).status_code == 403
    k2 = next(x["key_notif"] for x in c.get("/api/cases").json()["casos"] if not x["fecha_despacho"] and x["key_notif"] not in claves)
    assert ce.patch(f"/api/cases/{k2}", json={"fecha_despacho": me["hoy"]}, headers=he).status_code == 200
    otra = (HOY + timedelta(days=1)).isoformat()
    assert ce.patch(f"/api/cases/{k2}", json={"fecha_despacho": otra}, headers=he).status_code == 403
    r = ce.post(f"/api/cases/{k2}/solicitudes", json={"campo": "fecha_despacho", "valor_nuevo": otra,
                                                      "motivo": "Prueba: se digitó mal la fecha"}, headers=he)
    assert r.status_code == 200, r.text
    assert ce.post(f"/api/solicitudes/{r.json()['id']}/resolver", json={"aprobar": True}, headers=he).status_code == 403
    cs, hs = entrar(app, "supervisor.test", "ClaveSuperv2026")
    assert cs.get("/api/avisos").json()["solicitudes"], "el supervisor ve las solicitudes pendientes"
    assert cs.post(f"/api/solicitudes/{r.json()['id']}/resolver", json={"aprobar": True}, headers=hs).status_code == 200
    assert c.get(f"/api/cases/{k2}").json()["caso"]["fecha_despacho"] == otra
    assert cs.get("/api/users").status_code == 403 and cs.get("/api/settings").status_code == 200
    assert cs.patch(f"/api/cases/{k2}", json={"fecha_despacho": me["hoy"]}, headers=hs).status_code == 200   # supervisor sí puede
    # La fecha de despacho no cierra el caso; lo cierra «Finalizar caso» (el comprador no puede)
    assert c.get(f"/api/cases/{k2}").json()["caso"]["pendiente"]
    assert ce.post("/api/finalizar", json={"keys": [k2]}, headers=he).status_code == 403
    assert cs.post("/api/finalizar", json={"keys": [k2]}, headers=hs).json()["finalizados"] == 1
    assert c.get("/api/me").json()["roles"] == ["admin", "supervisor", "comprador", "atencion", "logistica"]
    assert c.post("/api/users", json={"username": "x.acm", "full_name": "x", "password": "ClaveXacm20261", "role": "acm"}, headers=H).status_code == 422

    # caso_calculado (la que lee Power BI): una fila por caso y con estado de la tienda
    from backlog_asp.application import calculado
    conn = database.connect()
    try:
        n = calculado.refrescar(conn)
        fila = conn.execute("SELECT * FROM caso_calculado WHERE key_notif=?", (k2,)).fetchone()
        assert n >= len(claves) and fila["estado_tienda"] in ("Despachado", "Entregado") and fila["fecha_despacho"]
        assert conn.execute("SELECT COUNT(*) n FROM caso_calculado").fetchone()["n"] == n
    finally:
        conn.close()

    # Segundo día: salen 10 casos, cambian 5 ETA y entra 1 nuevo
    if not real_b:
        bl2 = pd.concat([bl.iloc[10:].copy(), _backlog(1, desde=900)])
        bl2.loc[bl2.index[:5], "Initial ETA Resolution"] = pd.Timestamp(HOY + timedelta(days=10))
        data2 = _xlsx(Backlog=bl2, Allocated=pd.DataFrame({"Key_Notif": [bl["Key_Notif"].iloc[0]]}))
        r = c.post("/api/upload/backlog", files={"file": (f"backlog_{HOY:%Y_%m_%d}.xlsx", data2)}, headers=H)
        res = r.json()["resultado"]
        assert res["cerradas"] == 10 and res["nuevas"] == 1 and res["asignadas"] == 1 and res["cambios_eta"] >= 1, res
        viejo = c.post("/api/upload/backlog", files={"file": (f"backlog_{F0 - timedelta(days=2):%Y_%m_%d}.xlsx", data2 + b" ")}, headers=H)
        assert viejo.status_code == 409
        cerrado = c.get(f"/api/cases/{bl['Key_Notif'].iloc[0]}").json()["caso"]
        assert cerrado["source_status"] == "cerrado" and cerrado["close_reason"] == "Asignado"

    # Bloqueo tras intentos fallidos
    x = TestClient(app)
    for _ in range(5):
        x.post("/api/login", json={"username": "atencion.test", "password": "incorrecta"})
    assert x.post("/api/login", json={"username": "atencion.test", "password": "ClaveAtencion2026"}).status_code == 423

    # Bitácora y comentarios no se pueden borrar
    conn = database.connect()
    try:
        for tabla in ("audit_log", "comments"):
            with pytest.raises(Exception):
                conn.execute(f"DELETE FROM {tabla}")
            conn.rollback()
        assert conn.execute("SELECT COUNT(*) n FROM audit_log").fetchone()["n"] > 20
    finally:
        conn.close()


def _usuario(rol, nombre, clave):
    conn = database.connect()
    try:
        sesiones.create_user(conn, f"{rol}.{uuid.uuid4().hex[:6]}", nombre, clave, rol, must_change=False)
        conn.commit()
        return conn.execute("SELECT username FROM users ORDER BY id DESC").fetchone()["username"]
    finally:
        conn.close()


def test_contactos_aprobacion_bloqueo_y_perfil(app):
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    abiertos = [x for x in c.get("/api/cases").json()["casos"] if x["pendiente"] and not x["fecha_despacho"]]
    assert len(abiertos) >= 3
    k1, k2 = abiertos[0]["key_notif"], abiertos[1]["key_notif"]
    ship = abiertos[0]["ship_to"]

    # --- Contactos: los crea atención, el comprador no; se suman al correo y no se repiten
    ua = _usuario("atencion", "Ana Atención", "ClaveAtencion2027")
    ca, ha = entrar(app, ua, "ClaveAtencion2027")
    uc = _usuario("comprador", "Carlos Compras", "ClaveCompras2027")
    cc, hc = entrar(app, uc, "ClaveCompras2027")
    nuevo = {"ship_to": ship, "email": " Jefe@Tienda.com ", "tipo": "Para", "nombre": "Jefe de tienda", "cargo": "Gerente"}
    assert cc.post("/api/contactos", json=nuevo, headers=hc).status_code == 403
    r = ca.post("/api/contactos", json=nuevo, headers=ha)
    assert r.status_code == 200, r.text
    assert ca.post("/api/contactos", json=nuevo, headers=ha).status_code == 409
    assert ca.post("/api/contactos", json={**nuevo, "email": "no-es-correo"}, headers=ha).status_code == 422
    assert ca.post("/api/contactos", json={**nuevo, "ship_to": "NO-EXISTE"}, headers=ha).status_code == 422
    copia = ca.post("/api/contactos", json={**nuevo, "email": "copia@tienda.com", "tipo": "CC"}, headers=ha).json()["id"]
    assert cc.get("/api/contactos").status_code == 403          # el comprador no ve los contactos
    lista = ca.get("/api/contactos").json()
    assert any(x["email"] == "jefe@tienda.com" for x in lista["contactos"]) and any(t["ship_to"] == ship for t in lista["tiendas"])
    grupo = next(g for g in ca.get("/api/emails").json()["grupos"] if g["ship_to"] == ship)
    assert "jefe@tienda.com" in grupo["email"] and "copia@tienda.com" in grupo["cc"]
    assert ca.patch(f"/api/contactos/{copia}", json={"activo": False}, headers=ha).status_code == 200
    grupo = next(g for g in ca.get("/api/emails").json()["grupos"] if g["ship_to"] == ship)
    assert "copia@tienda.com" not in (grupo["cc"] or "")
    assert ca.delete(f"/api/contactos/{copia}", headers=ha).status_code == 200

    # --- Reemplazo (WUR, Upgrade, FG): aprobación de la ACM, confirmación del cliente, reserva y correos
    sug = c.get(f"/api/cases/{k1}/sugerencias").json()
    assert sug["candidatas"] and sug["candidatas"][0]["parte"] and "libres" in sug["candidatas"][0]
    assert c.patch(f"/api/cases/{k1}", json={"propuesta": "Upgrade", "sku_reemplazo": " 661-40001 ", "reemplazo_tipo": "Modelo superior"},
                   headers=H).status_code == 200
    caso = c.get(f"/api/cases/{k1}").json()["caso"]
    assert caso["sku_reemplazo"] == "661-40001" and caso["aprobacion_kam"] == "Pendiente" and caso["estado"] in ("En autorización", "Nueva solución")
    assert caso["confirmacion_cliente"] == "Pendiente" and caso["reemplazo_pendiente"]
    assert c.patch(f"/api/cases/{k1}", json={"reemplazo_tipo": "Otro"}, headers=H).status_code == 422
    # la ACM aún no aprueba: en la tienda sale como «en gestión» (sin fecha) y la ACM recibe su correo
    grupo = next(g for g in ca.get("/api/emails").json()["grupos"] if g["ship_to"] == ship)
    assert k1 in grupo["casos"] and k1 not in grupo["fechas"] and "Confirme con su cliente" not in grupo["body"]
    # sin la reserva en IWM todavía no se le pide a la ACM
    internos = ca.get("/api/emails-internos").json()
    assert {"key": k1, "sku": "661-40001", "falta": "falta reservarla en IWM"} in internos["no_listos"]
    assert k1 not in internos.get("acm", {}).get("casos", [])
    assert c.post(f"/api/cases/{k1}/reserva-iwm", headers=H).status_code == 200
    internos = ca.get("/api/emails-internos").json()
    assert k1 in internos["acm"]["casos"] and "661-40001" in internos["acm"]["body"] and "Modelo superior" in internos["acm"]["body"]
    assert ca.post("/api/emails-internos/acm", headers=ha).status_code == 200
    assert "acm" not in ca.get("/api/emails-internos").json()           # ya se pidió la aprobación
    # la ACM aprueba -> la tienda debe confirmar con su cliente
    assert c.patch(f"/api/cases/{k1}", json={"aprobacion_kam": "Aprobada"}, headers=H).status_code == 200
    grupo = next(g for g in ca.get("/api/emails").json()["grupos"] if g["ship_to"] == ship)
    assert "Confirme con su cliente" in grupo["body"] and "Modelo superior" in grupo["body"] and grupo["conteo"]["confirmar"] >= 1
    # reservar: quien gestiona (incluida servicio al cliente); el correo al jefe de logística sale con el SKU
    assert c.post(f"/api/cases/{k1}/reserva", json={"sku": "661-77777"}, headers=H).status_code == 409   # sin unidades libres
    assert c.post(f"/api/cases/{k1}/reserva", json={"sku": "661-40001"}, headers=H).status_code == 200
    caso = c.get(f"/api/cases/{k1}").json()["caso"]
    assert caso["reserva_sku"] == "661-40001" and caso["inventario"]["via"] == "reserva"
    sug = c.get(f"/api/cases/{k1}/sugerencias").json()
    assert next(x for x in sug["candidatas"] if x["parte"] == "661-40001")["reservada_aqui"]
    internos = ca.get("/api/emails-internos").json()
    assert k1 in internos["logistica"]["casos"] and "661-40001" in internos["logistica"]["body"] and "IWM" in internos["logistica"]["subject"]
    assert ca.post("/api/emails-internos/logistica", headers=ha).status_code == 200
    assert "logistica" not in ca.get("/api/emails-internos").json()
    # el cliente confirma -> deja de estar en aprobación
    assert c.patch(f"/api/cases/{k1}", json={"confirmacion_cliente": "Aprobada"}, headers=H).status_code == 200
    assert not c.get(f"/api/cases/{k1}").json()["caso"]["reemplazo_pendiente"]
    assert c.delete(f"/api/cases/{k1}/reserva", headers=H).status_code == 200
    assert c.get(f"/api/cases/{k1}").json()["caso"]["reserva_sku"] is None
    assert c.patch(f"/api/cases/{k1}", json={"propuesta": "Mantener", "sku_reemplazo": ""}, headers=H).status_code == 200
    caso = c.get(f"/api/cases/{k1}").json()["caso"]
    assert caso["sku_reemplazo"] is None and caso["confirmacion_cliente"] == "No requiere"

    # --- Bloqueo: abrir bloquea pero no cambia nada; el responsable lo fija la primera edición
    antes = c.get(f"/api/cases/{k2}").json()["caso"]["responsable"]
    ab = c.post(f"/api/cases/{k2}/abrir", headers=H).json()
    assert ab == {"bloqueado": False}
    assert c.get(f"/api/cases/{k2}").json()["caso"]["responsable"] == antes
    assert cc.get(f"/api/cases/{k2}").json()["bloqueo"]["por"] == "Admin Prueba"
    ocupado = cc.post(f"/api/cases/{k2}/abrir", headers=hc).json()
    assert ocupado["bloqueado"] and ocupado["por"] == "Admin Prueba"
    r = cc.patch(f"/api/cases/{k2}", json={"estado": "En gestión"}, headers=hc)
    assert r.status_code == 423 and "Admin Prueba" in r.json()["detail"]
    assert cc.post(f"/api/cases/{k2}/miami", json={"fecha_compra": HOY.isoformat()}, headers=hc).status_code == 423
    prev = cc.post("/api/lote/vista-previa", json={"keys": [k2], "cambios": {"estado": "En gestión"}}, headers=hc)
    assert prev.status_code == 200 and prev.json()["omitidos"] and "Admin Prueba" in prev.json()["omitidos"][0]["motivo"]
    assert ca.post(f"/api/cases/{k2}/abrir", headers=ha).json()["bloqueado"]          # atención también gestiona: respeta el bloqueo
    assert cc.post(f"/api/cases/{k2}/liberar", json={"forzar": True}, headers=hc).status_code == 403
    assert c.post(f"/api/cases/{k2}/abrir", headers=H).json()["bloqueado"] is False   # renovar no cambia nada
    assert c.post(f"/api/cases/{k2}/liberar", json={}, headers=H).status_code == 200
    assert cc.post(f"/api/cases/{k2}/abrir", headers=hc).json() == {"bloqueado": False}
    assert c.patch(f"/api/cases/{k2}", json={"estado": "En gestión"}, headers=H).status_code == 423
    assert c.post(f"/api/cases/{k2}/liberar", json={"forzar": True}, headers=H).status_code == 200   # el admin libera
    assert c.patch(f"/api/cases/{k2}", json={"estado": "En gestión"}, headers=H).status_code == 200
    # un bloqueo sin señal vence solo
    conn = database.connect()
    try:
        conn.execute("UPDATE case_locks SET heartbeat=? WHERE key_notif=?", ("2000-01-01T00:00:00", k2))
        conn.commit()
    finally:
        conn.close()
    assert cc.patch(f"/api/cases/{k2}", json={"estado": "En cotización"}, headers=hc).status_code == 200
    assert c.get(f"/api/cases/{k2}").json()["caso"]["responsable"] == "Admin Prueba"        # sigue a nombre de quien lo empezó
    assert cc.patch(f"/api/cases/{k2}", json={"responsable": "Otro nombre"}, headers=hc).json()["cambios"] == 0       # nadie lo escribe
    assert cc.post(f"/api/cases/{k2}/tomar", headers=hc).status_code == 200
    assert c.get(f"/api/cases/{k2}").json()["caso"]["responsable"] == "Carlos Compras"

    # --- Perfil: nombre y firma propios en el correo
    r = ca.put("/api/me/perfil", json={"full_name": "Ana María Pérez", "firma": "Ana María Pérez\nAtención al cliente ASP\nTel. 300 000 0000"}, headers=ha)
    assert r.status_code == 200, r.text
    me = ca.get("/api/me").json()
    assert me["full_name"] == "Ana María Pérez" and "Atención al cliente ASP" in me["firma"]
    assert "Tel. 300 000 0000" in next(g for g in ca.get("/api/emails").json()["grupos"] if g["ship_to"] == ship)["body"]
    assert ca.put("/api/me/perfil", json={"full_name": " ", "firma": ""}, headers=ha).status_code == 422


def _sin_motivo(key):
    """Deja el caso sin motivo para la prueba (en la app nadie lo quita)."""
    conn = database.connect()
    try:
        conn.execute("UPDATE cases SET motivo=NULL WHERE key_notif=?", (key,))
        conn.commit()
    finally:
        conn.close()


def test_ajustes_sow1(app):
    """Cambios de la rama sow1: motivo Crédito, sin sustituto del Parts Data, precios protegidos y ETA + 2 días en el correo."""
    from backlog_asp.application.contexto import Context
    from backlog_asp.domain.calendario import Calendar, fmt, d

    # El sustituto del Parts Data ya no cuenta (SOW 6.1.8): solo vale el listado oficial de Apple
    ctx = Context.__new__(Context)
    ctx.sust_por_parte, ctx.lista_oficial = {}, False
    ctx.parts_norm = {"661-1": {"substitute": "661-2"}}
    assert ctx.sustitutos("661-1") == []

    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    ua = _usuario("atencion", "Ana Sow1", "ClaveAtencion2028")
    ca, ha = entrar(app, ua, "ClaveAtencion2028")
    casos = c.get("/api/cases").json()["casos"]
    abierto = next(x for x in casos if not x["fecha_despacho"] and x["source_status"] == "abierto")
    assert c.get("/api/me").json()["motivos"] == catalogos.MOTIVOS and len(catalogos.MOTIVOS) == 7

    # El motivo es el «Missed Reason» de Apple: lo acepta el catálogo y rechaza los nombres del catálogo anterior
    k = abierto["key_notif"]
    c.post(f"/api/cases/{k}/liberar", json={"forzar": True}, headers=H)
    _sin_motivo(k)
    r = c.patch(f"/api/cases/{k}", json={"motivo": "Logistics / DC Apple"}, headers=H)
    assert r.status_code == 200, r.text
    # Ya definido, nadie lo edita (ni el administrador); un formulario viejo que lo envía vacío no lo borra
    assert c.patch(f"/api/cases/{k}", json={"motivo": "Demand_Increased / TSL=0"}, headers=H).status_code == 409
    assert c.patch(f"/api/cases/{k}", json={"motivo": ""}, headers=H).status_code == 200
    assert c.get(f"/api/cases/{k}").json()["caso"]["motivo"] == "Logistics / DC Apple"
    assert c.patch(f"/api/cases/{k}", json={"motivo": "Crédito (cuenta retenida)"}, headers=H).status_code in (400, 422)

    # Precios: un archivo con muchas menos partes que la tabla vigente se rechaza y no la reemplaza
    pocos = "Part,Precio de inventario,Precio de intercambio\n661-40000,100000,50000\n"
    r = c.post("/api/upload/precios", files={"file": ("precios_malo.csv", pocos.encode())}, headers=H)
    assert r.status_code >= 400 and "menos" in r.text, r.text
    assert c.get("/api/cases").json()["casos"], "los casos siguen ahí tras el rechazo"

    # Correo: los bloques sin fecha llevan ETA estimada = ETA de Apple + 2 días, solo si aún no venció; en tránsito, la del KGB
    por_ref = {f"Notificación {x['notifctn']}-{int(x['line_item'] or 0):02d}": x for x in casos}
    vistas = 0
    for g in ca.get("/api/emails").json()["grupos"]:
        for linea in g["body"].splitlines():
            if not linea.startswith("- Notificación") or "Despacho estimado" in linea or "Despachado el" in linea:
                continue
            x = por_ref[linea[2:].split(" | ")[0]]
            lim = d(x["limite_fr"])
            if lim and lim >= HOY:
                habil = Calendar().first_business_from(lim)      # un plazo que cae en fin de semana o festivo pasa al día hábil
                edd = d(x["kgb_edd"])
                if x["option_jenny"] == "In Transit" and x["kgb_match"] in ("guia_parte", "guia_sustituto") and edd and edd >= HOY:
                    habil = Calendar().next_business_after(edd)  # lo que viene en una guía sigue la entrega del tránsito
                if habil.isoformat() != x["eta_jenny"]:          # si no es la fecha de Apple, nunca hoy ni mañana
                    habil = max(habil, Calendar().first_business_from(HOY + timedelta(days=2)))
                assert f"ETA estimada: {fmt(habil)}" in linea, linea
                vistas += 1
            else:
                assert "ETA estimada" not in linea, linea
    assert vistas > 0


def test_reserva_automatica_sow1(app):
    """Un reemplazo propuesto reserva solo una unidad libre; sin unidades queda pendiente y se reserva al liberarse."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    libres = [x for x in c.get("/api/cases").json()["casos"]
              if x["pendiente"] and not x["fecha_despacho"] and not x.get("propuesta") and not x.get("reserva_sku")]
    a, b = libres[-1]["key_notif"], libres[-2]["key_notif"]
    sku = "661-40005"                                   # el inventario de prueba tiene 1 unidad
    assert c.patch(f"/api/cases/{a}", json={"propuesta": "WUR", "sku_reemplazo": sku}, headers=H).status_code == 200
    ca_ = c.get(f"/api/cases/{a}").json()["caso"]
    assert ca_["reserva_sku"] == sku and ca_["reserva_por"] == "Automática" and ca_["aprobacion_kam"] == "Pendiente"
    # el segundo no tiene unidad libre: reserva pendiente con alerta
    assert c.patch(f"/api/cases/{b}", json={"propuesta": "FG", "sku_reemplazo": sku}, headers=H).status_code == 200
    cb = c.get(f"/api/cases/{b}").json()["caso"]
    assert not cb["reserva_sku"] and any(x["code"] == "RESERVA_PENDIENTE" for x in cb["alerts"])
    # sin SKU no hay qué reservar: alerta
    libres2 = [x for x in c.get("/api/cases").json()["casos"] if x["pendiente"] and not x["fecha_despacho"] and not x.get("propuesta")]
    k3 = libres2[-1]["key_notif"]
    assert c.patch(f"/api/cases/{k3}", json={"propuesta": "WUR"}, headers=H).status_code == 200
    assert any(x["code"] == "REEMPLAZO_SIN_SKU" for x in c.get(f"/api/cases/{k3}").json()["caso"]["alerts"])
    # la ACM rechaza el primero: se libera y la unidad pasa al segundo
    assert c.patch(f"/api/cases/{a}", json={"aprobacion_kam": "Rechazada"}, headers=H).status_code == 200
    assert not c.get(f"/api/cases/{a}").json()["caso"]["reserva_sku"]
    assert c.get(f"/api/cases/{b}").json()["caso"]["reserva_sku"] == sku
    # la reserva automática aparece en el correo a logística
    assert b in c.get("/api/emails-internos").json()["logistica"]["casos"]
    # liberada a mano, el sistema no la vuelve a hacer
    assert c.delete(f"/api/cases/{b}/reserva", headers=H).status_code == 200
    assert c.patch(f"/api/cases/{b}", json={"estado": "En autorización"}, headers=H).status_code in (200,)
    assert not c.get(f"/api/cases/{b}").json()["caso"]["reserva_sku"]


def test_inventario_formato_boh_sap(app):
    """El informe BOH de SAP trae Material Number (código SAP) y MPN: la parte es el MPN y la cantidad, Available Quantity."""
    import io
    import openpyxl
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Material Number", "Material Description", "Manufacturer Part Number (MPN)", "Available Quantity",
               "OH received", "Committed Quantity", "Quantity Door Logged not Received", "Maximum Stock Level"])
    ws.append(["2774317", "SVC,ADAPTER,60W", "661-6403", "                  0", "0", "                  0", "                  0", 0])
    ws.append(["2774999", "SVC,TEST", "661-21991", "                  2", "2", "                  0", "                  0", 5])
    buf = io.BytesIO()
    wb.save(buf)
    r = c.post("/api/upload/inventario", files={"file": ("CO_ASP_BOH.xlsx", buf.getvalue())}, data={"fecha": HOY.isoformat()}, headers=H)
    assert r.status_code == 200, r.text
    res = r.json()["resultado"]
    assert res["partes"] == 1 and res["unidades"] == 2 and "reservas" in res


def test_decisiones_ferxxo_28nov(app):
    """Vencimiento de reservas (15 días), «Miss» restringido, rol logística y festivos de EE. UU."""
    from datetime import date
    from backlog_asp.domain.calendario import holidays_us
    assert date(2026, 11, 26) in holidays_us(2026) and date(2026, 7, 3) in holidays_us(2026)   # Thanksgiving; 4-jul sábado → viernes
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    libres = [x for x in c.get("/api/cases").json()["casos"]
              if x["pendiente"] and not x["fecha_despacho"] and not x.get("propuesta") and not x.get("reserva_sku")]
    k = libres[-3]["key_notif"]
    miss = "No inventory / No inventory"
    # El Miss ya no es un motivo propio: lo que se restringe es clasificar un Posible Miss como «No inventory»
    marcados = (k, libres[-4]["key_notif"])
    conn = database.connect()
    try:
        previo = {r["key_notif"]: r["motivo_auto"] for r in conn.execute(
            "SELECT key_notif, motivo_auto FROM cases WHERE key_notif IN (?, ?)", marcados)}
        conn.execute("UPDATE cases SET motivo=NULL, motivo_auto='Posible Miss' WHERE key_notif IN (?, ?)", marcados)
        conn.commit()
    finally:
        conn.close()
    assert c.patch(f"/api/cases/{k}", json={"motivo": miss}, headers=H).status_code == 200            # admin sí
    uj = _usuario("comprador", "Jose Sow1", "ClaveJose2028")
    cj, HJ = entrar(app, uj, "ClaveJose2028")
    k2 = libres[-4]["key_notif"]
    assert cj.patch(f"/api/cases/{k2}", json={"motivo": miss}, headers=HJ).status_code == 403            # no autorizado
    assert cj.patch(f"/api/cases/{k2}", json={"motivo": "Logistics / DC Apple"}, headers=HJ).status_code == 200   # otro motivo, sí
    _sin_motivo(k2)
    assert c.put("/api/settings", json={"settings": {"miss_usuarios": uj}}, headers=H).status_code == 200
    assert cj.patch(f"/api/cases/{k2}", json={"motivo": miss}, headers=HJ).status_code == 200            # ya autorizado
    conn = database.connect()                  # los casos quedan como estaban para las demás pruebas
    try:
        for clave in marcados:
            conn.execute("UPDATE cases SET motivo=NULL, motivo_auto=? WHERE key_notif=?", (previo[clave], clave))
        conn.commit()
    finally:
        conn.close()
    # logística: confirma la reserva en IWM pero no edita casos
    ul = _usuario("logistica", "Logi Sow1", "ClaveLogi2028")
    cl, HL = entrar(app, ul, "ClaveLogi2028")
    sku = "661-40009"
    assert c.post("/api/upload/inventario", files={"file": ("inv_extra.csv", b"Parte,Cantidad\n661-40009,2\n")}, data={"fecha": "2099-01-01"}, headers=H).status_code == 200
    assert c.patch(f"/api/cases/{k}", json={"propuesta": "WUR", "sku_reemplazo": sku}, headers=H).status_code == 200
    _c = c.get(f"/api/cases/{k}").json()["caso"]
    assert _c["reserva_sku"] == sku, (_c["alerts"], _c["propuesta"], _c["sku_reemplazo"], _c["aprobacion_kam"])
    assert cl.patch(f"/api/cases/{k}", json={"estado": "En gestión"}, headers=HL).status_code == 403
    assert cl.post(f"/api/cases/{k}/reserva-iwm", headers=HL).status_code == 200
    # a los 15 días sin aprobación de la ACM, la reserva vence y no se rehace sola
    from backlog_asp.application import reemplazos
    conn = database.connect()
    try:
        conn.execute("UPDATE cases SET reserva_at='2000-01-01' WHERE key_notif=?", (k,))
        conn.commit()
        out = reemplazos.sincronizar_reservas(conn, {"id": 1, "username": "sistema", "role": "admin"})
        conn.commit()
    finally:
        conn.close()
    assert k in out["liberadas"]
    caso = c.get(f"/api/cases/{k}").json()["caso"]
    assert not caso["reserva_sku"] and caso["reserva_por"] == "Vencida"


def test_inventario_rechaza_onhand_ceva(app):
    """El ONHAND de CEVA es lo disponible para comprar: no se acepta como inventario propio."""
    import io
    import openpyxl
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["SKU", "Description", "ONHAND-REAL", "Qty On Hand", "Qty Allocated", "Pendiente por ingresar", "TSL"])
    ws.append(["661-21991", "BATTERY IPHONE 13", 489, 503, 14, 0, 903])
    buf = io.BytesIO()
    wb.save(buf)
    r = c.post("/api/upload/inventario", files={"file": ("ONHANDCEVA-DICIEMBRE01.xlsx", buf.getvalue())}, data={"fecha": "2099-02-01"}, headers=H)
    assert r.status_code >= 400 and "CEVA" in r.text


def test_reportes_sow(app):
    """Sección Reportes: catálogo, vista previa de cada reporte y descarga en Excel con la hoja de información."""
    import io
    from datetime import date, timedelta
    import openpyxl
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    cat = c.get("/api/reportes").json()
    ids = [r["id"] for r in cat["reportes"]]
    assert ids == ["backlog", "eta_tiendas", "inventario", "faltas", "despachos"] and cat["no_cubiertos"]
    hoy = date.fromisoformat(cat["hoy"])
    desde, hasta = (hoy - timedelta(days=30)).isoformat(), hoy.isoformat()
    for rid in ids:
        v = c.get(f"/api/reportes/{rid}", params={"desde": desde, "hasta": hasta})
        assert v.status_code == 200, (rid, v.text)
        v = v.json()
        assert v["columnas"] and isinstance(v["advertencias"], list) and v["total"] >= len(v["filas"])
        r = c.get(f"/api/reportes/{rid}/excel", params={"desde": desde, "hasta": hasta})
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
        wb = openpyxl.load_workbook(io.BytesIO(r.content))
        if rid == "backlog":                                  # el Daily Backlog sale en la plantilla de Apple
            assert wb.sheetnames[:2] == ["Summary & Instructions", "Backlog"]
            hoja = wb["Backlog"]
        else:
            assert wb.sheetnames[1] == "Información"
            hoja = wb.worksheets[0]
        assert hoja.max_row == v["total"] + 1
        assert [x.value for x in hoja[1]] == [x["titulo"] for x in v["columnas"]]
    back = c.get("/api/reportes/backlog").json()
    casos = c.get("/api/cases").json()["casos"]
    abiertos = [x for x in casos if x["pendiente"] or x.get("finalizado")]       # las ya despachadas salen como «Dispatched»
    assert back["total"] == len(abiertos) and all(f["New ETA Ingram"] for f in back["filas"])
    assert all(f["Ingram Status"] in __import__("backlog_asp.application.reporte_ingram", fromlist=["x"]).ESTADOS for f in back["filas"])
    assert c.get("/api/reportes/inventario").json()["total"] >= 1          # el inventario de prueba tiene partes
    assert c.get("/api/reportes/faltas", params={"desde": hasta, "hasta": desde}).status_code == 422
    assert c.get("/api/reportes/faltas", params={"desde": "2026-01-01", "hasta": "2026-03-01"}).status_code == 422
    assert c.get("/api/reportes/nada").status_code == 404
    from backlog_asp.application.reportes import _valor
    assert _valor("=HYPERLINK(1)", "texto") == "'=HYPERLINK(1)"
    conn = database.connect()
    try:
        assert conn.execute("SELECT COUNT(*) n FROM audit_log WHERE action='reporte_descarga'").fetchone()["n"] >= 5
    finally:
        conn.close()


def test_descargar_backlog_seleccionado_y_todo(app):
    """Casos: «Descargar selección» y «Descargar todo» entregan el Backlog en la plantilla de Apple (solo editores)."""
    import io
    import openpyxl
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    casos = c.get("/api/cases").json()["casos"]
    abiertos = [x for x in casos if x["pendiente"] or x.get("finalizado")]
    todo = c.post("/api/backlog-excel", json={}, headers=H)
    assert todo.status_code == 200 and todo.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert 'filename="Backlog_Ingram_' in todo.headers["content-disposition"]
    hoja = openpyxl.load_workbook(io.BytesIO(todo.content))["Backlog"]
    assert hoja.max_row == len(abiertos) + 1
    elegidos = [x["key_notif"] for x in abiertos[:2]]
    sel = c.post("/api/backlog-excel", json={"keys": elegidos}, headers=H)
    hoja = openpyxl.load_workbook(io.BytesIO(sel.content))["Backlog"]
    assert sel.status_code == 200 and sorted(r[0].value for r in hoja.iter_rows(min_row=2, min_col=4, max_col=4)) == sorted(elegidos)
    assert c.post("/api/backlog-excel", json={"keys": []}, headers=H).status_code == 404            # nada seleccionado: no entrega todo
    assert c.post("/api/backlog-excel", json={"keys": ["no-existe|01"]}, headers=H).status_code == 404
    assert c.post("/api/backlog-excel", json={}).status_code in (401, 403)                           # sin sesión / sin CSRF
    cl, HL = entrar(app, _usuario("logistica", "Logística Descarga", "ClaveLogist2031"), "ClaveLogist2031")   # logística no edita casos
    assert cl.post("/api/backlog-excel", json={}, headers=HL).status_code == 403
    conn = database.connect()
    try:
        assert conn.execute("SELECT COUNT(*) n FROM audit_log WHERE action='reporte_ingram'").fetchone()["n"] >= 2
    finally:
        conn.close()



def _ceva_xlsx(filas) -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["SKU", "Description", "ONHAND-REAL", "Qty On Hand", "Qty Allocated", "Pendiente por ingresar", "TSL"])
    for f in filas:
        ws.append(f)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_ceva_colombia(app):
    """ONHAND de CEVA: avisa qué casos puede surtir (la parte o un sustituto oficial); comprarle no pide aprobación de Apple."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    data = _ceva_xlsx([["661-40007", "PARTE 7", 2, 3, 1, 0, 5], ["661-49001", "SUSTITUTO R1", 0, 4, 4, 0, 1],
                       ["661-49002", "SUSTITUTO R2", 5, 5, 0, 0, 1], ["XYZ", "sin número de parte", 9, 9, 0, 0, 0]])
    ca, HA = entrar(app, _usuario("logistica", "Logística CEVA", "ClaveLogist2031"), "ClaveLogist2031")        # logística no carga archivos
    assert ca.post("/api/upload/ceva", files={"file": ("ONHANDCEVA-DICIEMBRE05.xlsx", data)}, headers=HA).status_code == 403
    r = c.post("/api/upload/ceva", files={"file": ("ONHANDCEVA-DICIEMBRE05.xlsx", data)}, data={"fecha": HOY.isoformat()}, headers=H)
    assert r.status_code == 200, r.text
    res = r.json()["resultado"]
    assert res["partes"] == 2 and res["unidades"] == 7          # 661-49001 no tiene disponibles y XYZ no es una parte
    assert c.get("/api/me").json()["ultimas_cargas"]["ceva"] == HOY.isoformat()
    casos = c.get("/api/cases").json()["casos"]
    con_ceva = [x for x in casos if any(a["code"] == "CEVA_DISPONIBLE" for a in x["alerts"])]
    assert con_ceva and all(x["ceva"] and x["pendiente"] and not x["inventario"] for x in con_ceva)
    assert sum(1 for x in con_ceva if x["ceva"]["parte"] == "661-40007") <= 2     # no reparte más unidades de las que tiene CEVA
    k = next(x for x in con_ceva if x["ceva"]["parte"] == "661-40007")["key_notif"]
    assert c.post(f"/api/cases/{k}/miami", json={"proveedor": "Otro", "fecha_compra": HOY.isoformat()}, headers=H).status_code == 422
    r = c.post(f"/api/cases/{k}/miami", json={"proveedor": "CEVA Colombia", "fecha_compra": HOY.isoformat()}, headers=H)
    assert r.status_code == 200 and r.json()["proveedor"] == "CEVA Colombia", r.text
    eta = date.fromisoformat(r.json()["eta"])
    assert eta > HOY and eta.weekday() < 5                         # llegada: la compra + 2 días hábiles de Colombia
    caso = c.get(f"/api/cases/{k}").json()["caso"]
    assert caso["llegada_fuente"] == "Compra CEVA" and caso["compra_miami"]["proveedor"] == "CEVA Colombia"
    assert not any(a["code"] == "CEVA_DISPONIBLE" for a in caso["alerts"]) 
    assert caso["aprobacion_kam"] == ("Pendiente" if caso["aprobacion_cliente"] else "No requiere")
    assert c.post(f"/api/cases/{k}/miami", json={"proveedor": "Miami", "fecha_compra": HOY.isoformat()}, headers=H).status_code == 409
    listado = c.get("/api/miami").json()
    assert any(x["proveedor"] == "CEVA Colombia" and x["key_notif"] == k for x in listado["compras"])
    assert {"ceva_disponibles", "ceva_sin_compra"} <= set(listado["resumen"])
    # Proponer CEVA Colombia no pasa por la ACM; sin compra registrada queda el aviso
    otro = next(x for x in casos if x["pendiente"] and not x.get("propuesta") and not x["compra_miami"] and x["key_notif"] != k
                and x["aprobacion_kam"] == "No requiere" and not x["fecha_despacho"])
    assert c.patch(f"/api/cases/{otro['key_notif']}", json={"propuesta": "CEVA Colombia"}, headers=H).status_code == 200
    o = c.get(f"/api/cases/{otro['key_notif']}").json()["caso"]
    assert o["aprobacion_kam"] == "No requiere" and any(a["code"] == "CEVA_SIN_COMPRA" for a in o["alerts"])


def test_sustituto_oficial_sin_aprobacion(app):
    """Sustituto = listado oficial (misma parte, fit y función): no pide aprobación; otro SKU como sustituto se rechaza."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    casos = c.get("/api/cases").json()["casos"]
    x = next(x for x in casos if x["assembly"] == "661-40001" and x["pendiente"] and not x["fecha_despacho"]
             and not x.get("propuesta"))
    k = x["key_notif"]
    assert x["sustitutos_oficiales"] == ["661-49001", "661-49002"]
    r = c.patch(f"/api/cases/{k}", json={"propuesta": "Sustituto", "sku_reemplazo": "661-55555"}, headers=H)
    assert r.status_code == 422 and "reemplazo" in r.text
    assert c.patch(f"/api/cases/{k}", json={"propuesta": "Sustituto", "sku_reemplazo": "661-49002"}, headers=H).status_code == 200
    caso = c.get(f"/api/cases/{k}").json()["caso"]
    assert caso["propuesta"] == "Sustituto" and caso["sku_reemplazo"] == "661-49002"
    assert caso["aprobacion_kam"] == "No requiere" and caso["estado"] != "En autorización"
    assert caso["sustituto_disponible"] and any(s["parte"] == "661-49002" and s["ceva"] == 5 for s in caso["sustitutos_disponibles"])
    # un sustituto oficial no se manda a aprobar como reemplazo
    otro = next(y for y in c.get("/api/cases").json()["casos"] if y["assembly"] == "661-40001" and y["key_notif"] != k
                and y["pendiente"] and not y["fecha_despacho"] and not y.get("propuesta"))
    r = c.patch(f"/api/cases/{otro['key_notif']}", json={"propuesta": "WUR", "sku_reemplazo": "661-49001"}, headers=H)
    assert r.status_code == 422 and "sustituto oficial" in r.text
    # guardar otros campos no vuelve a validar el sustituto ya elegido
    assert c.patch(f"/api/cases/{k}", json={"propuesta": "Sustituto", "novedad_despacho": "ok"}, headers=H).status_code == 200


def test_lote_segun_letrero(app):
    """Selección múltiple: a cada caso su sustituto o CEVA; no reparte más unidades de las que hay ni pisa lo ya decidido."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    antes = {x["key_notif"]: x for x in c.get("/api/cases").json()["casos"] if x["pendiente"]}
    claves = list(antes)
    for tipo, propuesta in (("__sustituto__", "Sustituto"), ("__ceva__", "CEVA Colombia")):
        r = c.post("/api/lote/vista-previa", json={"keys": claves, "cambios": {"propuesta": tipo}}, headers=H)
        assert r.status_code == 200, r.text
        plan = [p for p in r.json()["detalle"] if p["diff"]]
        assert plan and r.json()["omitidos"]
        for p in plan:
            x = antes[p["key"]]
            assert p["diff"]["propuesta"]["ahora"] == propuesta and not x.get("sku_reemplazo")
            if tipo == "__sustituto__":
                assert p["diff"]["sku_reemplazo"]["ahora"] in x["sustitutos_oficiales"] and "aprobacion_kam" not in p["diff"]
            else:
                assert x["ceva"]
    r = c.post("/api/lote", json={"keys": claves, "cambios": {"propuesta": "__sustituto__"}}, headers=H)
    assert r.status_code == 200 and r.json()["con_cambios"] >= 1, r.text
    assert c.post(f"/api/lote/{r.json()['id']}/deshacer", headers=H).status_code == 200
    r = c.post("/api/lote/vista-previa", json={"keys": claves, "cambios": {"propuesta": "__color__"}}, headers=H)
    assert r.status_code == 200 and all("sin otro color" in o["motivo"] or "cambio de solución" in o["motivo"] for o in r.json()["omitidos"])


def test_deshacer_carga_backlog(app):
    """Se sube un backlog que no era: deshacerlo deja los casos como estaban, con o sin la copia de la carga."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")

    def estado():
        conn = database.connect()
        try:
            return {r["key_notif"]: (r["source_status"], r["option_jenny"], r["eta_jenny"], r["eta_changes"], r["aprobacion_kam"],
                                     r["estado"], r["comments_jenny"]) for r in conn.execute("SELECT * FROM cases")}
        finally:
            conn.close()

    ajeno = _backlog().head(3).copy()
    ajeno["Key_Notif"] = ["99000001|01", "99000002|01", "99000003|01"]
    ajeno = pd.concat([ajeno, _backlog().iloc[3:5].assign(Option="OH", Comments="otro archivo")])
    for dia, sin_copia in (("2099_05_01", False), ("2099_05_02", True)):
        antes = estado()
        data = _xlsx(Backlog=ajeno.assign(Notes=dia))
        subir = lambda: c.post("/api/upload/backlog", files={"file": (f"backlog_{dia}.xlsx", data)}, headers=H)
        assert subir().status_code == 200
        assert "99000001|01" in estado() and estado() != antes
        if sin_copia:                       # como las cargas hechas antes de esta función
            conn = database.connect()
            conn.execute("UPDATE loads SET antes=NULL WHERE kind='backlog'")
            conn.commit()
            conn.close()
        p = c.get("/api/loads/backlog/deshacer").json()
        assert p["se_quitan"] == 3 and p["vuelven_a_abrir"] > 0 and p["exacto"] is not sin_copia
        assert c.post(f"/api/loads/backlog/deshacer/{p['id'] - 1}", headers=H).status_code == 409
        assert c.post(f"/api/loads/backlog/deshacer/{p['id']}", headers=H).status_code == 200
        if sin_copia:                       # sin la copia no se sabe qué estado tenía: vuelve abierto y sin finalizar
            quitar = lambda e: {k: v[:5] + v[6:] for k, v in e.items()}
            assert quitar(estado()) == quitar(antes)
        else:
            assert estado() == antes
        assert subir().status_code == 200                  # el registro se quitó: se puede volver a cargar
        assert c.post(f"/api/loads/backlog/deshacer/{c.get('/api/loads/backlog/deshacer').json()['id']}", headers=H).status_code == 200
    ca, HA = entrar(app, _usuario("atencion", "Atención Deshacer", "ClaveAtencion2031"), "ClaveAtencion2031")
    assert ca.get("/api/loads/backlog/deshacer").status_code == 403


def test_fecha_comprometida_y_finalizar(app):
    """La fecha de despacho es un compromiso: el caso sigue pendiente, en el Daily Backlog y admite WUR, FG o Upgrade."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    x = next(x for x in c.get("/api/cases").json()["casos"] if x["pendiente"] and not x["fecha_despacho"] and not x.get("propuesta"))
    k, manana = x["key_notif"], (HOY + timedelta(days=7)).isoformat()
    assert c.patch(f"/api/cases/{k}", json={"fecha_despacho": manana, "estado": x["estado"]}, headers=H).status_code == 200
    caso = c.get(f"/api/cases/{k}").json()["caso"]
    assert caso["pendiente"] and caso["despacho_comprometido"] and caso["despacho_posible"] == manana and caso["estado"] == x["estado"]
    filas = c.get("/api/reportes/backlog").json()["filas"]
    fila = next(f for f in filas if f["Key_Notif"] == k)
    assert fila["New ETA Ingram"] == manana and fila["Ingram Status"] != "Dispatched"
    assert c.patch(f"/api/cases/{k}", json={"propuesta": "WUR"}, headers=H).status_code == 200
    assert c.get(f"/api/cases/{k}").json()["caso"]["aprobacion_kam"] == "Pendiente"
    assert c.patch(f"/api/cases/{k}", json={"propuesta": "In Transit"}, headers=H).status_code == 200
    assert c.get(f"/api/cases/{k}").json()["caso"]["aprobacion_kam"] == "No requiere"
    # finalizar: sin fechas futuras; sale del backlog y se puede reabrir
    assert c.post("/api/finalizar", json={"keys": [k], "fecha": manana}, headers=H).status_code == 422
    r = c.post("/api/finalizar", json={"keys": [k]}, headers=H).json()
    assert r["finalizados"] == 1
    caso = c.get(f"/api/cases/{k}").json()["caso"]
    assert not caso["pendiente"] and caso["finalizado"] == HOY.isoformat() and caso["estado"] == "Despachado"
    assert caso["fecha_despacho"] == manana and caso["finalizado_por"]
    # Apple aún lista la línea: en el reporte de la plantilla sale como «Dispatched» con la fecha en que salió
    fila = next(f for f in c.get("/api/reportes/backlog").json()["filas"] if f["Key_Notif"] == k)
    assert fila["Ingram Status"] == "Dispatched" and fila["New ETA Ingram"] == HOY.isoformat()
    assert c.patch(f"/api/cases/{k}", json={"estado": "En gestión"}, headers=H).status_code == 403
    assert c.post(f"/api/cases/{k}/reabrir", headers=H).status_code == 200
    assert c.get(f"/api/cases/{k}").json()["caso"]["pendiente"]
    # deshacer la tanda del mismo día también lo reabre
    lid = c.post("/api/finalizar", json={"keys": [k]}, headers=H).json()["id"]
    assert c.post(f"/api/lote/{lid}/deshacer", headers=H).status_code == 200
    assert c.get(f"/api/cases/{k}").json()["caso"]["pendiente"]
    # migración: lo que ya estaba «Despachado» con fecha cumplida queda finalizado; con fecha futura no había salido
    otro = next(y for y in c.get("/api/cases").json()["casos"] if y["pendiente"] and y["key_notif"] != k and not y["fecha_despacho"])
    k3 = otro["key_notif"]
    conn = database.connect()
    try:
        conn.execute("UPDATE cases SET estado='Despachado', fecha_despacho=? WHERE key_notif=?", (HOY.isoformat(), k3))
        conn.execute("UPDATE cases SET estado='Despachado', fecha_despacho=? WHERE key_notif=?", (manana, k))
        esquema.migrar_finalizados(conn.execute, HOY.isoformat())
        conn.commit()
    finally:
        conn.close()
    assert c.get(f"/api/cases/{k3}").json()["caso"]["finalizado"] == HOY.isoformat()
    caso = c.get(f"/api/cases/{k}").json()["caso"]
    assert caso["pendiente"] and caso["estado"] != "Despachado"


def test_correos_apple(app):
    """ACM: tabla del Template_Subs (cuerpo y Excel). Aprobado: un correo por caso a alac_upgrades con copia a Mariana."""
    import openpyxl
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    libres = [x for x in c.get("/api/cases").json()["casos"] if x["pendiente"] and not x["fecha_despacho"] and not x.get("propuesta")
              and x["aprobacion_kam"] == "No requiere" and not x.get("reserva_sku") and x["assembly"] != "661-40011"]
    wur, fg, upg = (x["key_notif"] for x in libres[:3])
    fg_parte = libres[1]["assembly"]
    assert c.patch(f"/api/cases/{wur}", json={"propuesta": "WUR", "sku_reemplazo": "661-40011"}, headers=H).status_code == 200
    assert c.patch(f"/api/cases/{fg}", json={"propuesta": "FG", "sku_reemplazo": fg_parte}, headers=H).status_code == 200
    cambio = {"propuesta": "Upgrade", "sku_reemplazo": "661-40010", "reemplazo_tipo": "Cambio de color"}
    r = c.patch(f"/api/cases/{upg}", json=cambio, headers=H)          # una pieza no sirve para cambiar de color
    assert r.status_code == 422 and "unidad completa" in r.json()["detail"]
    conn = database.connect()
    try:
        conn.execute("DELETE FROM inventario WHERE part_norm='661-40010'")
        conn.execute("UPDATE cases SET description='iPhone 17 256GB Sage' WHERE assembly='661-40010'")
        conn.execute("INSERT INTO inventario(part, part_norm, cantidad, descripcion) VALUES('661-40010', '661-40010', 0, 'iPhone 17 256GB Sage')")
        conn.commit()
    finally:
        conn.close()
    assert c.patch(f"/api/cases/{upg}", json=cambio, headers=H).status_code == 200
    # 1) Solicitud de aprobación a la ACM en el formato de Apple
    acm = c.get("/api/emails-internos").json()["acm"]
    assert {wur, fg, upg} <= set(acm["casos"]) and "html" not in acm and "_filas" not in acm
    r = c.post("/api/emails-internos/acm", headers=H)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/html") and '.html"' in r.headers["content-disposition"]
    cuerpo = r.text
    assert "Copiar correo" in cuerpo and "Repair Information" in cuerpo and "Substitute Information" in cuerpo and "Days Saved" in cuerpo
    adjuntos = re.findall(r'download="([^"]+)" href="data:[^,]+,([^"]+)"', cuerpo)
    assert len(adjuntos) == 1 and adjuntos[0][0].endswith(".xlsx")
    ws = openpyxl.load_workbook(io.BytesIO(base64.b64decode(adjuntos[0][1])))["Subs"]
    assert ws["A1"].value == "Repair Information" and ws["M1"].value == "Substitute Information"
    assert [x.value for x in ws[2]][:5] == ["Country", "Notification", "Part", "Description", "WC"]
    fila = next(f for f in ws.iter_rows(min_row=3, values_only=True) if f[13] == "661-40011")
    assert fila[0] == "CO" and fila[15] == 100011 and fila[16].startswith("=IF(") and fila[19].startswith("=IF(")
    assert fila[12] in ("Yes", "No") and (fila[12] == "Yes" or fila[20])          # si no es la de Apple, va justificada
    # 2) Aprobado por la ACM y confirmado por el cliente: correo a alac_upgrades
    assert not any(g["key"] == wur for g in c.get("/api/emails-apple").json()["correos"])
    for k in (wur, fg, upg):
        assert c.patch(f"/api/cases/{k}", json={"aprobacion_kam": "Aprobada"}, headers=H).status_code == 200
    assert not {wur, fg, upg} & {g["key"] for g in c.get("/api/emails-apple").json()["correos"]}     # falta el cliente
    for k in (wur, fg):
        assert c.patch(f"/api/cases/{k}", json={"confirmacion_cliente": "Aprobada"}, headers=H).status_code == 200
    ap = {g["key"]: g for g in c.get("/api/emails-apple").json()["correos"]}
    assert wur in ap and fg in ap and upg not in ap
    g = ap[wur]
    assert g["para"] == "alac_upgrades@apple.com" and g["cc"] == "mzomperomonte@apple.com" and g["falta"] == ["Dispatch ID (reparación)"]
    assert c.post(f"/api/emails-apple/{wur}", headers=H).status_code == 409
    assert c.patch(f"/api/cases/{wur}", json={"dispatch_id": " g695280826 "}, headers=H).status_code == 200
    r = c.post(f"/api/emails-apple/{wur}", headers=H)
    assert r.status_code == 200, r.text
    assert "<b>Para:</b> alac_upgrades@apple.com" in r.text and "<b>CC:</b> mzomperomonte@apple.com" in r.text
    caso_notif = c.get(f"/api/cases/{wur}").json()["caso"]["notifctn"]       # SRO: el número que empieza por 3, no el G...
    assert f"<b>Asunto:</b> COL - Substitution - {HOY:%d/%m/%Y} - {caso_notif}" in r.text
    caso = c.get(f"/api/cases/{wur}").json()["caso"]
    texto = r.text
    assert "Pieza Original (CANCELAR)" in texto and "Pieza Sustituta (AGREGAR)" in texto and "Service Notification</th>" in texto and "opción (WUR)" in texto and "G695280826</td>" in texto
    assert f"El KBB que se va a retornar es el 661-40011. Por favor cancelar el RMA de la parte {caso['assembly']}." in texto
    assert caso["apple_enviado"] == HOY.isoformat()
    assert wur not in {x["key"] for x in c.get("/api/emails-apple").json()["correos"]}
    # FG: plantilla del CRU (mismo SKU = like for like) y aviso de adjuntar la aprobación de Field Services
    assert ap[fg]["plantilla"] == "fg" and "Like for Like NO CUSTOMER CONTACT IS NEDDED" in ap[fg]["body"] and ap[fg]["aviso"]
    assert c.patch(f"/api/cases/{fg}", json={"dispatch_id": "G111"}, headers=H).status_code == 200
    r = c.post(f"/api/emails-apple/{fg}", headers=H)
    assert r.status_code == 409 and "NOMBRE DEL CLIENTE" in r.json()["detail"]                 # sin los datos del cliente no sale
    datos = {"aasp_tel": "6010000000", "aasp_correo": "tienda@ejemplo.com", "sold_to": "231042", "cliente": "Cliente De Prueba",
             "cliente_tel": "3000000000", "cliente_correo": "cliente@ejemplo.com", "serie": "SERIE1", "compra": "2026-12-01",
             "teclado": "Español", "situado": "EL AASP", "caso_gsx": "CASO1", "problema": "No enciende", "valor": "COP 100"}
    assert c.post(f"/api/emails-apple/{fg}/vista", json={"datos": {"teclado": "Klingon"}}, headers=H).status_code == 422
    v = c.post(f"/api/emails-apple/{fg}/vista", json={"datos": datos}, headers=H).json()
    assert v["faltan_datos"] == [] and "NOMBRE DEL CLIENTE: Cliente De Prueba" in v["body"]
    # Otro equipo: exige la fecha en que el cliente aprobó
    v = c.post(f"/api/emails-apple/{fg}/vista", json={"datos": {**datos, "tipo": "NOT LIKE FOR LIKE"}}, headers=H).json()
    assert v["faltan_datos"] == ["Fecha en que el cliente aprobó"]
    v = c.post(f"/api/emails-apple/{fg}/vista", json={"datos": {**datos, "tipo": "NOT LIKE FOR LIKE", "aprobado_el": "2026-12-20"}}, headers=H).json()
    assert v["faltan_datos"] == [] and "Outreach Date of Approval: 20/12/2026" in v["body"]
    assert c.get(f"/api/cases/{fg}").json()["caso"]["apple_enviado"] is None                   # la vista no marca nada
    r = c.post(f"/api/emails-apple/{fg}", json={"datos": datos}, headers=H)
    assert r.status_code == 200, r.text
    pag = r.text
    assert "<b>Asunto:</b> Colombia: Finish Good Product Replacement: G111" in pag
    notif = c.get(f"/api/cases/{fg}").json()["caso"]["notifctn"]
    assert f"NUMERO DE REPARACIÓN: <b>{notif}</b>" in pag and "FECHA DE COMPRA: <b>01/12/2026</b>" in pag
    assert "Pieza Original (CANCELAR)" in pag and "opción (FG)" in pag and "Adjunte el correo con la aprobación" in pag
    assert "Nombre del Modelo: <b>Parte de prueba" in pag   # descripción tomada del backlog
    conn = database.connect()
    try:                                                    # los datos del cliente no quedan en la bitácora
        assert not [x for x in conn.execute("SELECT detail FROM audit_log") if "Cliente De Prueba" in (x["detail"] or "")]
    finally:
        conn.close()
    # Upgrade de color: con la confirmación del cliente sale como «Cambio de Color»
    assert c.patch(f"/api/cases/{upg}", json={"confirmacion_cliente": "Aprobada", "dispatch_id": "G222"}, headers=H).status_code == 200
    g = next(x for x in c.get("/api/emails-apple").json()["correos"] if x["key"] == upg)
    assert "opción (Cambio de Color)" in g["body"] and g["falta"] == []
    # servicio al cliente gestiona el caso, incluido el Dispatch ID del correo a Apple
    ca, HA = entrar(app, _usuario("atencion", "Atención Apple", "ClaveAtencion2032"), "ClaveAtencion2032")
    assert ca.get("/api/emails-apple").status_code == 200
    assert ca.patch(f"/api/cases/{upg}", json={"dispatch_id": "G9"}, headers=HA).status_code == 200


def test_reembolso_duo(app):
    """iPhone Duo: un correo por reparación a Customer Relations, con la plantilla exacta, y después el PNS."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    conn = database.connect()
    try:
        filas = [r["key_notif"] for r in conn.execute("SELECT key_notif FROM cases WHERE source_status='abierto' AND finalizado IS NULL "
                                                      "AND fecha_recepcion IS NULL AND sku_reemplazo IS NULL ORDER BY key_notif")][:3]
        duo1, duo2, otro = filas
        for k, linea in ((duo1, 1), (duo2, 2)):             # dos líneas de la misma reparación
            conn.execute("UPDATE cases SET notifctn='30999999999', line_item=?, pns=NULL, estado='Nuevo', "
                         "product_description='IPHONE DUO,ROW,256GB,SWHT' WHERE key_notif=?", (linea, k))
        conn.commit()
    finally:
        conn.close()
    r = c.get("/api/emails-refund").json()
    g = next(x for x in r["correos"] if x["reparacion"] == "30999999999")
    assert sorted(g["casos"]) == sorted([duo1, duo2]) and not any(otro in x["casos"] for x in r["correos"])
    assert g["para"] == "alac_css_escalations@apple.com" and "alac_upgrades" not in g["para"] + g["cc"]
    url = "/api/emails-refund/30999999999"
    assert c.post(url, json={"datos": {}}, headers=H).status_code == 409
    datos = {"cliente": "Cliente\nDuo", "telefono": "3000000001", "correo": "duo@ejemplo.com", "monto": "USD 1.999"}
    v = c.post(f"{url}/vista", json={"datos": datos}, headers=H).json()
    assert v["subject"] == "Cliente Duo 30999999999 - Refund Request V68"
    assert v["body"].splitlines()[0] == "- Refund reason: backlog - KGB part unavailable with no alternative fulfillment options."
    r = c.post(url, json={"datos": datos}, headers=H)
    assert r.status_code == 200 and "Total Refund Amount: USD 1.999" in r.text and "Saludos" not in r.text
    r = c.get("/api/emails-refund").json()
    assert not any(x["reparacion"] == "30999999999" for x in r["correos"])
    assert {duo1, duo2} <= {x["key"] for x in r["falta_pns"]}
    for k in (duo1, duo2):
        assert c.patch(f"/api/cases/{k}", json={"pns": HOY.isoformat()}, headers=H).status_code == 200
    assert not {duo1, duo2} & {x["key"] for x in c.get("/api/emails-refund").json()["falta_pns"]}
    conn = database.connect()
    try:
        assert not [x for x in conn.execute("SELECT detail FROM audit_log") if "duo@ejemplo.com" in (x["detail"] or "") or "Cliente Duo" in (x["detail"] or "")]
    finally:
        conn.close()


def test_version_errores_y_diagnostico(app, tmp_path, monkeypatch):
    """Punto 3 (fallas en el servidor): versión visible, archivos sin caché vieja, errores con referencia y diagnóstico."""
    from backlog_asp import version
    from backlog_asp.cli import diagnostico
    from backlog_asp.presentation.api import app as modulo_app
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    for h in list(modulo_app.log.handlers):
        modulo_app.log.removeHandler(h)
    anon = TestClient(app)
    v = anon.get("/api/version").json()                       # sin sesión, para el diagnóstico de TI
    assert {"commit", "arranque", "reinicio_pendiente"} <= set(v) and v["reinicio_pendiente"] is False
    pagina = anon.get("/login")
    assert "/static/login.js?v=" in pagina.text and pagina.headers["cache-control"] == "no-cache"
    assert anon.get("/static/app.js").headers["cache-control"] == "no-cache"
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    assert c.get("/api/me").json()["version"]["commit"] == v["commit"]

    def falla():
        raise RuntimeError("falla de prueba")
    app.add_api_route("/api/_falla_prueba", falla)
    r = TestClient(app, raise_server_exceptions=False).get("/api/_falla_prueba")
    assert r.status_code == 500 and r.json()["ref"] in r.json()["detail"]
    registro = version.ruta_log().read_text(encoding="utf-8")
    assert f"ref={r.json()['ref']}" in registro and "falla de prueba" in registro

    assert {"ceva_onhand"} <= set(diagnostico.columnas_esperadas())
    assert {"dispatch_id", "apple_enviado"} <= set(diagnostico.columnas_esperadas()["cases"])
    with pytest.raises(SystemExit) as fin:
        diagnostico.main()
    informe = next(tmp_path.glob("diagnostico_*.txt")).read_text(encoding="utf-8")
    assert fin.value.code == 0 and "Resultado: sin fallas." in informe and "[OK]    Correos a Apple" in informe


def test_matriz_de_roles(app):
    """Atención carga todo y ve precios; logística solo ve los casos (sin precios); reportes del SOW solo admin y supervisor."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    roles = {}
    for rol, nombre in (("atencion", "Atencion Mx"), ("logistica", "Logistica Mx"), ("comprador", "Comprador Mx"), ("supervisor", "Supervisor Mx")):
        u = _usuario(rol, nombre, f"Clave{rol.capitalize()}Mx2029")
        roles[rol] = entrar(app, u, f"Clave{rol.capitalize()}Mx2029")
    km = c.get("/api/me").json()
    assert "reportes" in km["pestanas"] and "admin" in km["pestanas"]
    pestanas = {r: roles[r][0].get("/api/me").json()["pestanas"] for r in roles}
    assert pestanas["logistica"] == ["reservas", "usuario"]
    assert "reportes" not in pestanas["atencion"] and "reportes" not in pestanas["comprador"] and "reportes" in pestanas["supervisor"]
    assert "correos" not in pestanas["comprador"] and "correos" in pestanas["atencion"]
    assert set(pestanas["atencion"]) >= {"partes", "indicadores", "cargas", "contactos"}

    # reportes del SOW: solo admin y supervisor
    for rol, esperado in (("atencion", 403), ("logistica", 403), ("comprador", 403), ("supervisor", 200)):
        assert roles[rol][0].get("/api/reportes").status_code == esperado, rol
    assert c.get("/api/reportes").status_code == 200

    # logística: casos sí, sin precios; nada de abastecimiento, indicadores, correos ni contactos
    cl, _ = roles["logistica"]
    casos = cl.get("/api/cases").json()["casos"]
    assert casos and all(all(x[k] is None for k in ("precio", "tipo_precio", "precio_tienda", "precio_apple")) and not x["precios_especiales"] for x in casos)
    assert any(x["precio"] is not None for x in c.get("/api/cases").json()["casos"]), "el admin sí ve los precios"
    key = casos[0]["key_notif"]
    assert cl.get(f"/api/cases/{key}").json()["caso"]["precio"] is None
    for url in ("/api/kpis", "/api/supply", "/api/kgb-colombia", "/api/miami", "/api/inventario/resumen", "/api/guides", "/api/emails",
                "/api/contactos", "/api/loads", "/api/export/cases.csv", f"/api/cases/{key}/sugerencias", f"/api/cases/{key}/miami", "/api/solicitudes"):
        assert cl.get(url).status_code == 403, url
    assert cl.get("/api/settings").json()["settings"].keys() <= {"email_signature"}

    # atención: precios y abastecimiento sí; CSV sí; parámetros completos no
    ca, _ = roles["atencion"]
    assert any(x["precio"] is not None for x in ca.get("/api/cases").json()["casos"])
    for url in ("/api/kpis", "/api/supply", "/api/kgb-colombia", "/api/miami", "/api/inventario/resumen", "/api/guides", "/api/export/cases.csv"):
        assert ca.get(url).status_code == 200, url
    assert ca.get("/api/solicitudes").status_code == 403
    assert set(ca.get("/api/settings").json()["settings"]) <= {"email_signature"}
    assert "apple_soporte_email" in c.get("/api/settings").json()["settings"]

    # comprador: no ve correos ni contactos
    cc, _ = roles["comprador"]
    assert cc.get("/api/emails").status_code == 403 and cc.get("/api/contactos").status_code == 403
    assert cc.get("/api/kpis").status_code == 200


def test_aprobacion_siempre_y_reservas_iwm(app):
    """Apple marca WUR/FG/Upgrade: queda por aprobar sin cambiar nada. Reserva primero, logística la ve y luego despacha."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    casos = c.get("/api/cases").json()["casos"]
    k, otro = [x["key_notif"] for x in casos if x["pendiente"] and not x["fecha_recepcion"] and not x.get("reserva_sku")
               and x["assembly"] != "661-40005"][:2]
    conn = database.connect()
    try:
        for key in (k, otro):
            conn.execute("UPDATE cases SET option_jenny='WUR', propuesta=NULL, sku_reemplazo=NULL, aprobacion_kam='No requiere', "
                         "confirmacion_cliente='No requiere', estado='Nuevo', reserva_por=NULL, kam_enviado=NULL WHERE key_notif=?", (key,))
        conn.execute("UPDATE cases SET reserva_sku=NULL, reserva_por='Liberada' WHERE reserva_sku IS NOT NULL")
        conn.execute("DELETE FROM inventario")        # una sola unidad del SKU que van a pedir dos casos
        conn.execute("INSERT INTO inventario(part, part_norm, cantidad, file_date) VALUES('661-40005', '661-40005', 1, ?)", (HOY.isoformat(),))
        reemplazos.sincronizar_reservas(conn, None)
        conn.commit()
    finally:
        conn.close()
    x = c.get(f"/api/cases/{k}").json()["caso"]
    assert x["aprobacion_cliente"] == "WUR" and x["aprobacion_kam"] == "Pendiente" and x["estado"] == "En autorización"
    assert k in c.get("/api/emails-internos").json()["sin_sku"]
    # dos casos piden el mismo SKU y solo hay una unidad
    for key in (k, otro):
        assert c.patch(f"/api/cases/{key}", json={"sku_reemplazo": "661-40005"}, headers=H).status_code == 200
    cl, HL = entrar(app, _usuario("logistica", "Logi Reservas", "ClaveLogiRes2033"), "ClaveLogiRes2033")
    r = cl.get("/api/reservas").json()
    fila = next(f for f in r["reservar"] if f["key"] in (k, otro))
    assert fila["casos_mismo_sku"] >= 2 and fila["unidades"] == 1 and fila["dias"] == 0
    primero = fila["key"]
    segundo = otro if primero == k else k
    assert segundo in {f["key"] for f in r["sin_unidades"]}
    assert c.get(f"/api/cases/{segundo}/sugerencias").json()["otros_mismo_sku"]
    assert cl.post(f"/api/cases/{primero}/reserva-iwm", headers=HL).status_code == 200
    assert primero in {f["key"] for f in cl.get("/api/reservas").json()["esperando"]}
    # la ACM aprueba: sale para despachar
    assert c.patch(f"/api/cases/{primero}", json={"aprobacion_kam": "Aprobada"}, headers=H).status_code == 200
    # el cliente también confirma; un WUR no sale a despacho sin respuesta de ALAC, PNS y la nota de venta en SAP
    assert c.patch(f"/api/cases/{primero}", json={"confirmacion_cliente": "Aprobada"}, headers=H).status_code == 200
    assert primero not in {f["key"] for f in cl.get("/api/reservas").json()["despachar"]}
    r = c.post("/api/finalizar", json={"keys": [primero]}, headers=H).json()
    assert r["finalizados"] == 0 and "ALAC" in r["omitidos"][0]["motivo"]
    assert c.patch(f"/api/cases/{primero}", json={"estado": "Despachado"}, headers=H).status_code == 409
    assert c.patch(f"/api/cases/{primero}", json={"css_linea": HOY.isoformat()}, headers=H).status_code == 200
    assert "PNS" in c.post("/api/finalizar", json={"keys": [primero]}, headers=H).json()["omitidos"][0]["motivo"]
    assert c.patch(f"/api/cases/{primero}", json={"pns": HOY.isoformat()}, headers=H).status_code == 200
    assert "SAP" in c.post("/api/finalizar", json={"keys": [primero]}, headers=H).json()["omitidos"][0]["motivo"]
    assert c.patch(f"/api/cases/{primero}", json={"sap_editado": HOY.isoformat()}, headers=H).status_code == 200
    assert primero in {f["key"] for f in cl.get("/api/reservas").json()["despachar"]}
    # si se rechaza: hay que liberarla en IWM y la unidad pasa al otro caso
    assert c.patch(f"/api/cases/{primero}", json={"aprobacion_kam": "Rechazada"}, headers=H).status_code == 200
    r = cl.get("/api/reservas").json()
    assert primero in {f["key"] for f in r["liberar"]} and segundo in {f["key"] for f in r["reservar"]}
    assert cl.post(f"/api/cases/{primero}/iwm-liberada", headers=HL).status_code == 200
    assert primero not in {f["key"] for f in cl.get("/api/reservas").json()["liberar"]}


def test_correo_acm_se_guarda_hasta_borrarlo(app):
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    antes = {g["id"] for g in c.get("/api/emails-guardados").json()}
    k = next(x["key_notif"] for x in c.get("/api/cases").json()["casos"] if x["pendiente"] and not x.get("propuesta"))
    assert c.patch(f"/api/cases/{k}", json={"propuesta": "FG", "sku_reemplazo": "661-40009"}, headers=H).status_code == 200
    original = c.post("/api/emails-internos/acm", headers=H).content
    nuevo = next(g for g in c.get("/api/emails-guardados").json() if g["id"] not in antes)
    assert k in nuevo["casos"]
    assert c.get(f"/api/emails-guardados/{nuevo['id']}/descargar").content == original
    assert c.delete(f"/api/emails-guardados/{nuevo['id']}", headers=H).status_code == 200
    assert nuevo["id"] not in {g["id"] for g in c.get("/api/emails-guardados").json()}


def test_fg_tambien_espera_al_cliente(app):
    """Todo reemplazo, también FG, espera a la ACM y después al cliente (flujo del 21-dic-2026)."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    k = next(x["key_notif"] for x in c.get("/api/cases").json()["casos"]
             if x["pendiente"] and not x.get("propuesta") and not x["fecha_despacho"] and x.get("aprobacion_kam") in (None, "No requiere"))

    def caso(**cambios):
        if cambios:
            assert c.patch(f"/api/cases/{k}", json=cambios, headers=H).status_code == 200
        return c.get(f"/api/cases/{k}").json()["caso"]

    # el formulario envía la confirmación sin tocar: se pide sola
    x = caso(propuesta="Upgrade", sku_reemplazo="661-40009", confirmacion_cliente="No requiere", aprobacion_kam="No requiere")
    assert x["confirmacion_cliente"] == "Pendiente" and x["aprobacion_kam"] == "Pendiente"
    x = caso(propuesta="FG")
    assert x["confirmacion_cliente"] == "Pendiente"
    x = caso(aprobacion_kam="Aprobada")
    assert x["reemplazo_pendiente"] and not reemplazos.aprobado(x)
    x = caso(confirmacion_cliente="Rechazada")
    assert x["reemplazo_pendiente"] and reemplazos.rechazado(x)
    x = caso(confirmacion_cliente="Aprobada")
    assert not x["reemplazo_pendiente"] and reemplazos.aprobado(x)


def test_correo_tienda_editable_y_envio(app, monkeypatch):
    """El correo a la tienda se edita en pantalla, se valida a quién va y se envía por SMTP (aquí, un envío falso)."""
    import email
    from email import policy
    from backlog_asp.infrastructure import correo_smtp
    enviados = []
    monkeypatch.setattr(correo_smtp, "enviar", lambda msg: enviados.append(msg) or {"modo": "smtp", "rechazados": []})
    c, H = entrar(app, "supervisor.test", "ClaveSuperv2026")
    g = c.get("/api/emails").json()["grupos"][0]
    ship = g["ship_to"]
    assert c.put(f"/api/shipto/{ship}", json={"email": "tienda.envio@ejemplo.com"}, headers=H).status_code == 200
    assert "envio_correo" in c.get("/api/me").json()
    url = f"/api/emails/{ship}/enviar"
    cuerpo = "Hola,\n\nTexto escrito a mano por el supervisor.\n\nSaludos"
    # destinatario que no es de la tienda ni de Ingram: no se envía
    r = c.post(url, json={"para": "alguien@gmail.com", "cuerpo": cuerpo}, headers=H)
    assert r.status_code == 422 and "no está registrado" in r.json()["detail"] and not enviados
    assert c.post(url, json={"para": "no-es-correo", "cuerpo": cuerpo}, headers=H).status_code == 422
    assert c.post(url, json={"cuerpo": "   "}, headers=H).status_code == 422
    # borrador descargado con lo editado
    r = c.post(f"/api/emails/{ship}", json={"formato": "eml", "asunto": "Asunto\neditado", "cuerpo": cuerpo}, headers=H)
    m = email.message_from_bytes(r.content, policy=policy.default)
    assert m["Subject"] == "Asunto editado" and "escrito a mano" in m.get_content()
    # envío: la tienda en Para, un correo de Ingram en CC (permitido sin registrarlo)
    r = c.post(url, json={"para": "tienda.envio@ejemplo.com", "cc": "planeacion@ingrammicro.com; TIENDA.envio@ejemplo.com",
                          "asunto": "Estado de sus casos", "cuerpo": cuerpo}, headers=H)
    assert r.status_code == 200, r.text
    m = enviados[-1]
    assert m["To"] == "tienda.envio@ejemplo.com" and m["Cc"] == "planeacion@ingrammicro.com" and m["From"]
    assert "X-Unsent" not in m and "escrito a mano" in m.get_content()
    ca, _ = entrar(app, "admin.test", "ClaveSegura2026")
    ultimo = lambda: next(a for a in ca.get("/api/audit?limit=20").json() if a["action"] == "email" and a["target"] == ship)  # noqa: E731
    ev = ultimo()
    assert '"smtp"' in ev["detail"] and '"editado"' in ev["detail"] and "tienda.envio@ejemplo.com" in ev["detail"]
    # si el servidor de correo falla, no queda registrado como enviado
    def falla(msg):
        raise correo_smtp.EnvioError("No se pudo enviar el correo (prueba).", 502)
    monkeypatch.setattr(correo_smtp, "enviar", falla)
    r = c.post(url, json={"cuerpo": cuerpo}, headers=H)
    assert r.status_code == 502 and "prueba" in r.json()["detail"] and ultimo()["at"] == ev["at"]
    # comprador no maneja correos
    cc_, HC = entrar(app, "comprador.test", "ClaveCompra2026")
    assert cc_.post(url, json={"cuerpo": cuerpo}, headers=HC).status_code == 403


def test_motivo_sugerido_lote_y_participacion(app):
    """TSL + ABCNO + inventario sugieren el motivo; se aplica en lote y el Daily Backlog dice la participación."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    csv_ = "Parte,Cantidad,Bodega\n661-40001,7,BOG\n"
    manana = date(2099, 2, 1)
    r = c.post("/api/upload/inventario", files={"file": (f"inv_{manana:%Y_%m_%d}.csv", csv_.encode())}, headers=H)
    assert r.status_code == 200, r.text
    tsl = "MPN,MARC-MABST\n661-40002,2\n661-40003,0\n661-40004,0\n"
    r = c.post("/api/upload/tsl", files={"file": ("tsl.csv", tsl.encode())}, headers=H)
    assert r.status_code == 200 and r.json()["resultado"] == {"partes": 3, "con_nivel": 1}, r.text
    abc = "Part Number,ABCNO Class\n661-40003,O\n661-40004,B\n"
    assert c.post("/api/upload/abcno", files={"file": ("abcno.csv", abc.encode())}, headers=H).status_code == 200
    casos = [x for x in c.get("/api/cases").json()["casos"] if x["pendiente"]]
    esperado = {"661-40001": None, "661-40002": "Logistics / Apple transportation", "661-40003": "Demand_Increased / TSL=0",
                "661-40004": "Demand_Increased / TSL=0"}
    for x in casos:
        if x["assembly"] in esperado:
            assert x["motivo_sugerido"] == esperado[x["assembly"]], x["assembly"]
    # Con todos los archivos al día, el motivo quedó puesto solo
    for x in casos:
        if esperado.get(x["assembly"]):
            assert x["motivo"] == x["motivo_auto"] == esperado[x["assembly"]], x["assembly"]
    keys = [x["key_notif"] for x in casos]
    # Posible Miss: estaba en el TSL, sin unidades y no aparece en Open Orders ni en el KGB
    miss = keys[0]
    conn = database.connect()
    try:
        conn.execute("UPDATE cases SET assembly='661-99999', sku_reemplazo=NULL, reserva_sku=NULL, motivo=NULL, "
                     "motivo_auto=NULL WHERE key_notif=?", (miss,))
        conn.execute("INSERT INTO tsl(part, part_norm, nivel) VALUES('661-99999','661-99999',2)")
        assert motivos.clasificar(conn, None).get("Posible Miss") == 1
        conn.commit()
    finally:
        conn.close()
    caso = lambda: next(x for x in c.get("/api/cases").json()["casos"] if x["key_notif"] == miss)  # noqa: E731
    assert caso()["posible_miss"] and not caso()["motivo"] and caso()["motivo_sugerido"] is None
    # Se congela: aunque después se pida la parte, no cambia solo de motivo
    conn = database.connect()
    try:
        conn.execute("UPDATE open_orders SET part_norm='661-99999' WHERE sales_ord='SO1'")
        assert not motivos.clasificar(conn, None).get("No inventory / No inventory")
        conn.commit()
    finally:
        conn.close()
    assert caso()["posible_miss"] and caso()["motivo_sugerido"] is None
    conn = database.connect()                 # sin motivo de nuevo, para probar el cambio en lote
    try:
        conn.execute("UPDATE cases SET motivo=NULL")
        conn.commit()
    finally:
        conn.close()
    cuerpo = {"keys": keys, "cambios": {"motivo": "__sugerido__"}}
    previa = c.post("/api/lote/vista-previa", json=cuerpo, headers=H).json()
    assert previa["con_cambios"] > 0 and any(o["motivo"] == "no tiene motivo sugerido" for o in previa["omitidos"])
    assert c.post("/api/lote", json=cuerpo, headers=H).status_code == 200
    for x in c.get("/api/cases").json()["casos"]:
        if x["pendiente"] and x["motivo_sugerido"]:
            assert x["motivo"] == x["motivo_sugerido"]
    # servicio al cliente no clasifica, tampoco en lote
    conn = database.connect()                 # usuario propio: la prueba de flujo deja bloqueado a atencion.test
    try:
        sesiones.create_user(conn, "atencion.motivo", "Atención 2", "ClaveAtencion2026", "atencion", must_change=False)
        conn.commit()
    finally:
        conn.close()
    a, Ha = entrar(app, "atencion.motivo", "ClaveAtencion2026")
    r = a.post("/api/lote/vista-previa", json={"keys": keys[:3], "cambios": {"motivo": "Demand_Increased / TSL < Demand"}}, headers=Ha).json()
    assert r["con_cambios"] == 0 and r["omitidos"]
    rep = c.get("/api/reportes/backlog").json()
    assert sum(f["Lines"] for f in rep["resumen"]) == rep["total"] and abs(sum(f["Share"] for f in rep["resumen"]) - 1) < 1e-9
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(c.get("/api/reportes/backlog/excel").content))
    assert wb.sheetnames == ["Summary & Instructions", "Backlog"]
    r = c.get("/api/reportes/backlog/participacion")
    assert r.status_code == 200 and openpyxl.load_workbook(io.BytesIO(r.content)).sheetnames == ["Participación por motivo"]


def test_aprobado_en_lote(app):
    """Aprobar varios a la vez: los WUR, Upgrade o FG pasan a «Aprobado» y lo demás se omite sin frenar el lote."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    assert "Aprobado por ACM" in c.get("/api/me").json()["estados"]
    conn = database.connect()
    try:
        a, b = [r["key_notif"] for r in conn.execute("SELECT key_notif FROM cases ORDER BY key_notif")][:2]
        conn.execute("UPDATE cases SET source_status='abierto', finalizado=NULL, fecha_despacho=NULL WHERE key_notif IN (?,?)", (a, b))
        conn.execute("UPDATE cases SET option_jenny='WUR', propuesta=NULL, estado='En autorización', aprobacion_kam='Pendiente' WHERE key_notif=?", (a,))
        conn.execute("UPDATE cases SET option_jenny='In Transit', propuesta=NULL, estado='En gestión', aprobacion_kam='No requiere' WHERE key_notif=?", (b,))
        conn.commit()
    finally:
        conn.close()
    r = c.post("/api/lote/vista-previa", json={"keys": [a, b], "cambios": {"estado": "Aprobado por ACM"}}, headers=H)
    assert r.status_code == 200 and r.json()["con_cambios"] == 1 and any(o["key"] == b for o in r.json()["omitidos"])
    assert c.patch(f"/api/cases/{a}", json={"estado": "Aprobado por ACM"}, headers=H).status_code == 200
    caso = c.get(f"/api/cases/{a}").json()["caso"]
    assert caso["estado"] == "Aprobado por ACM" and caso["aprobacion_kam"] == "Aprobada"
    assert c.patch(f"/api/cases/{b}", json={"estado": "Aprobado por ACM"}, headers=H).status_code == 422


def test_reglas_acm_logic_board(app):
    """Observaciones de la ACM (11-dic): descripción del número de parte, WUR del mismo color y FG distinto de WUR."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    k = next(x["key_notif"] for x in c.get("/api/cases").json()["casos"] if x["pendiente"])
    conn = database.connect()
    try:
        conn.execute("UPDATE cases SET assembly='Z661-65029', description='256GB, Logic Board, ROW, MJRP4', "
                     "product_description='IPHONE 18 PRO,ROW,256GB,GLA', material_desc=NULL, option_jenny='In Transit', propuesta=NULL, sku_reemplazo=NULL, "
                     "reserva_sku=NULL, reserva_por=NULL, reserva_iwm=NULL, aprobacion_kam='No requiere', kam_enviado=NULL, "
                     "confirmacion_cliente='No requiere', fecha_recepcion=NULL WHERE key_notif=?", (k,))
        conn.execute("DELETE FROM inventario")
        for parte, desc in (("Z661-65029", "256GB, Logic Board, ROW, MJRP4"), ("661-90001", "SVC,IPHONE 18 PRO,ROW,256GB,BLK"),
                            ("661-90002", "SVC,IPHONE 18 PRO,ROW,256GB,GLA")):
            conn.execute("INSERT INTO inventario(part, part_norm, cantidad, descripcion, file_date) VALUES(?,?,?,?,?)",
                         (parte, parte.lstrip("Z"), 0 if parte.startswith("Z") else 1, desc, HOY.isoformat()))
        conn.commit()
    finally:
        conn.close()
    caso = c.get(f"/api/cases/{k}").json()["caso"]
    assert caso["logic_board"] and not caso["cambio_color"]          # no se sugiere cambiar de color
    r = c.patch(f"/api/cases/{k}", json={"propuesta": "WUR", "sku_reemplazo": "661-90001"}, headers=H)
    assert r.status_code == 422 and "mismo color" in r.json()["detail"], r.text
    r = c.patch(f"/api/cases/{k}", json={"propuesta": "FG", "sku_reemplazo": "661-90002"}, headers=H)
    assert r.status_code == 422 and "como WUR" in r.json()["detail"], r.text
    assert c.patch(f"/api/cases/{k}", json={"propuesta": "WUR", "sku_reemplazo": "661-90002"}, headers=H).status_code == 200
    assert c.post(f"/api/cases/{k}/reserva-iwm", headers=H).status_code == 200
    cuerpo = c.get("/api/emails-internos").json()["acm"]["body"]
    assert "661-90002" in cuerpo and "reservada en nuestro inventario" in cuerpo
    tabla = c.post("/api/emails-internos/acm", headers=H).text
    assert "256GB, Logic Board, ROW, MJRP4" in tabla and "IPHONE 18 PRO,ROW,256GB,GLA</td>" not in tabla.split("661-90002")[0]


def test_vpn_de_finished_good(app):
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    k = next(x["key_notif"] for x in c.get("/api/cases").json()["casos"] if x["pendiente"])
    assert c.get(f"/api/cases/{k}/finishgoods").json() == {"cargada": False}
    lista = pd.DataFrame([{"LoB": "iPhone", "Part Number": p, "Descripción": d, "DAC Ex VAT": "4116807.00"} for p, d in (
        ("MJRP4LZ/A", "iPhone 18 Pro 256GB Black"), ("MJRT4LZ/A", "iPhone 18 Pro 256GB Glacier"),
        ("3P961LZ/A", "iPhone 18 Pro 256GB Glacier (Demo)"), ("MJXR4LZ/A", "iPhone 18 Pro Max 256GB Glacier"),
        ("MFYM4LZ/A", "iPhone 17 Pro Max 256GB Silver"))])
    r = c.post("/api/upload/preciosfg", files={"file": ("PriceList_20261203_0513.xlsx", _xlsx(PriceList=lista))}, headers=H)
    assert r.status_code == 200 and r.json()["resultado"]["fecha"] == "2026-12-03", r.text

    def sugerir(equipo):
        conn = database.connect()
        try:
            conn.execute("UPDATE cases SET product_description=? WHERE key_notif=?", (equipo, k))
            conn.commit()
        finally:
            conn.close()
        return c.get(f"/api/cases/{k}/finishgoods").json()

    r = sugerir("IPHONE 18 PRO,ROW,256GB,GLA")                      # mismo modelo, capacidad y color: una sola
    assert [(o["vpn"], o["precio"], o["difiere"]) for o in r["opciones"]] == [("MJRT4LZ/A", 4116807, [])] and not r["upgrade"]
    r = sugerir("IPHONE 14 PRO MAX,NAMM,256GB,SILVER")               # ya no se vende: siguiente de la gama, como Upgrade
    assert r["upgrade"] and r["opciones"][0]["vpn"] == "MFYM4LZ/A" and "NAMM" in r["avisos"][0]
    r = sugerir("IPHONE 13 MINI,ROW,128GB,PINK")
    assert not r["opciones"] and "no está en la lista" in r["motivo"]


def test_recordatorios_y_reporte_de_aprobaciones(app):
    """Lo que no responde a tiempo sale como recordatorio (borrador) y la ACM puede pedir el Excel de lo pendiente."""
    import openpyxl
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    libres = [x["key_notif"] for x in c.get("/api/cases").json()["casos"] if x["pendiente"]]
    acm, cliente, cotiza = libres[-3:]
    conn = database.connect()
    try:
        for k in (acm, cliente, cotiza):
            conn.execute("UPDATE cases SET propuesta=NULL, sku_reemplazo=NULL, aprobacion_kam='No requiere', confirmacion_cliente=NULL, "
                         "estado='Nuevo', reserva_sku=NULL, apple_enviado=NULL, cliente_enviado=NULL, option_jenny='In Transit', description='Parte de prueba' "
                         "WHERE key_notif=?", (k,))
        conn.commit()
    finally:
        conn.close()
    for k in (acm, cliente):
        assert c.patch(f"/api/cases/{k}", json={"propuesta": "FG", "sku_reemplazo": "661-40009"}, headers=H).status_code == 200
    assert c.patch(f"/api/cases/{cliente}", json={"aprobacion_kam": "Aprobada"}, headers=H).status_code == 200
    assert c.patch(f"/api/cases/{cotiza}", json={"estado": "En cotización"}, headers=H).status_code == 200
    viejo = (HOY - timedelta(days=15)).isoformat()
    conn = database.connect()
    try:
        conn.execute("UPDATE cases SET kam_enviado=? WHERE key_notif=?", (viejo, acm))
        conn.execute("UPDATE cases SET kam_respuesta=?, cliente_enviado=? WHERE key_notif=?", (viejo, viejo, cliente))
        conn.execute("UPDATE cases SET cotizacion_desde=? WHERE key_notif=?", (viejo, cotiza))
        conn.commit()
    finally:
        conn.close()
    grupos = c.get("/api/recordatorios").json()
    por_tipo = {t: {x["key"] for g in grupos if g["tipo"] == t for x in g["casos"]} for t in ("acm", "cotizacion", "cliente")}
    assert acm in por_tipo["acm"] and cliente in por_tipo["cliente"] and cotiza in por_tipo["cotizacion"]
    for g in grupos:
        r = c.post("/api/recordatorios", json={"tipo": g["tipo"], "cuenta": g["cuenta"]}, headers=H)
        assert r.status_code == 200 and "Copiar correo" in r.text, r.text
        if g["tipo"] == "cliente":
            assert "Stocking" not in r.text and "COP" not in r.text        # al cliente no le llegan precios
    r = c.get("/api/aprobaciones-acm.xlsx")
    assert r.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(r.content))["Subs"]
    assert any(acm.split("|")[0] == str(f[1]).split("-")[0] for f in ws.iter_rows(min_row=3, values_only=True))
    assert c.get("/api/compras-ceva").status_code == 200


def test_golive_una_sola_vez(app, tmp_path, monkeypatch):
    """Va de último: archiva y vacía lo operativo, conserva maestros y usuarios, y no se repite."""
    import zipfile
    monkeypatch.setattr(config, "ARCHIVE_DIR", tmp_path)
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    key = c.get("/api/cases").json()["casos"][0]["key_notif"]
    assert c.post(f"/api/cases/{key}/comments", json={"text": "antes del go live"}, headers=H).status_code == 200
    usuarios = len(c.get("/api/users").json())
    n = c.get("/api/golive").json()["casos"]
    cs, HS = entrar(app, _usuario("supervisor", "Super Golive", "ClaveSuperGo2033"), "ClaveSuperGo2033")
    assert cs.post("/api/golive", json={"confirmacion": "ARCHIVAR"}, headers=HS).status_code == 403
    assert c.post("/api/golive", json={"confirmacion": "si"}, headers=H).status_code == 422
    r = c.post("/api/golive", json={"confirmacion": "ARCHIVAR"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["casos"] == n and not c.get("/api/cases").json()["casos"]
    with zipfile.ZipFile(io.BytesIO(c.get("/api/golive/archivo").content)) as z:
        assert key in z.read("cases.csv").decode("utf-8-sig") and "antes del go live" in z.read("comments.csv").decode("utf-8-sig")
    assert len(c.get("/api/users").json()) == usuarios + 1
    assert {x["kind"] for x in c.get("/api/loads").json()}.isdisjoint({"backlog", "kgb", "openorders", "inventario", "ceva"})
    assert c.post("/api/golive", json={"confirmacion": "ARCHIVAR"}, headers=H).status_code == 409


def test_sql_server_califica_todas_las_tablas():
    """Una tabla que falte en `database.TABLAS` va sin esquema a SQL Server y el tablero no arranca (el modo pruebas no lo nota)."""
    from backlog_asp.infrastructure import database as bd, esquema
    assert set(bd.TABLAS) == set(esquema.TABLAS)
    for tabla in esquema.TABLAS:
        assert f"].[{tabla}]" in bd.qualify(f"SELECT 1 x FROM {tabla}")


def test_mismo_equipo_otro_color():
    from backlog_asp.domain.partes import leer_equipo, mismo_equipo_otro_color as igual
    pedido = leer_equipo("Burgundy, 256GB, iPhone 18 Pro, ROW, CI/AR", cortable=False)
    assert igual(pedido, leer_equipo("SVC,IPHONE 18 PRO,ROW,256GB,BLK,CI/AR"))
    assert not igual(pedido, leer_equipo("SVC,IPHONE 18 PRO,ROW,512GB,BLK,CI/AR"))       # otra capacidad
    assert not igual(pedido, leer_equipo("SVC,IPHONE18PROMAX,ROW,256GB,BLK,CI/AR"))      # otro modelo
    assert not igual(pedido, leer_equipo("SVC,IPHONE 18 PRO,ROW,256GB,BUR,CI/AR"))       # mismo color
    tablet = leer_equipo("iPad (A16) Wi-Fi, 256GB, Silver, CI/AR, CN", cortable=False)
    assert igual(tablet, leer_equipo("iPad (A16) Wi-Fi, 256GB, Blue, CI/AR, CN"), 100, 100)
    # descripción cortada («Pr…» puede ser Pro o Pro Max): solo con precios iguales
    max_ = leer_equipo("256GB, Black Titanium, ROW, iPhone 16 Pro Max, CI/AR", cortable=False)
    cortada = leer_equipo("256GB, White Titanium, ROW, iPhone 16 Pr")
    assert igual(max_, cortada, 200, 200) and not igual(max_, cortada, 200, 150) and not igual(max_, cortada)
    assert leer_equipo("Display, Midnight") and not igual(leer_equipo("Display, Sky Blue"), leer_equipo("Display, Midnight"))


def test_colores_como_vienen_en_el_backlog():
    from backlog_asp.domain.partes import leer_equipo
    for texto, color in (("IPHONE DUO,ROW,256GB,SWHT", "starwhite"), ("IPHONE 16,ROW,128GB,UMRN", "ultramarine"),
                         ("IPHONE 17,ROW,256GB,LVNDR", "lavender"), ("IPHONE 17 PRO MAX,ROW,256GB,ORG", "cosmicorange"),
                         ("IPHONE 15 PRO MAX,CHINA,256GB,BLACK TTNM", "blacktitanium"), ("IPHONE 18 PRO,ROW,256GB,GLA", "glacier")):
        assert leer_equipo(texto, cortable=False)["color"] == color, texto


def test_soldto_api_roles_y_asignacion(app):
    """Soldto de las tiendas: lo ve quien maneja los correos, lo asigna a mano, y solo el admin corrige el maestro."""
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    r = c.get("/api/soldto").json()
    assert [s["sap_id"] for s in r["soldtos"]][:3] == ["231081", "231042", None] and "sin_soldto" in r
    assert c.put("/api/soldto/20", json={"nombre": "NUEVO SOLDTO SAS", "sap_id": "111", "claves": "NUEVO"}, headers=H).status_code == 200
    assert any(s["numero"] == 20 and s["tiendas"] == 0 for s in c.get("/api/soldto").json()["soldtos"])
    assert c.put("/api/soldto/20", json={"nombre": "  "}, headers=H).status_code in (400, 422)
    assert c.post("/api/soldto/asignar", json={"ship_to": "1923999", "soldto": 99}, headers=H).status_code == 422
    assert c.post("/api/soldto/asignar", json={"ship_to": "1923999", "soldto": 20}, headers=H).json() == {"ok": True}
    assert c.delete("/api/soldto/asignar/1923999", headers=H).json() == {"ok": True}
    av = c.get("/api/avisos").json()
    assert av["soldto"] == [] and av["total"] == len(av["solicitudes"])           # validación diaria: nada de PowerMac
    a, HA = entrar(app, "atencion.test", "ClaveAtencion2026")
    assert a.get("/api/soldto").status_code == 200
    assert a.put("/api/soldto/20", json={"nombre": "OTRO"}, headers=HA).status_code == 403
    k, HK = entrar(app, "comprador.test", "ClaveCompra2026")
    assert k.get("/api/soldto").status_code == 403
