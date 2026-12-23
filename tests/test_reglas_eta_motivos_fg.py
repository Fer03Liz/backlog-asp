"""23-dic-2026: la ETA nunca queda en el pasado, el motivo se evalúa por la unidad de cada caso y estados de compra de un FG."""
import io
import json
import uuid
from datetime import date

import openpyxl
import pytest

from backlog_asp import config
from backlog_asp.application import ceva, contexto, inventario, motivos, reporte_ingram
from backlog_asp.application.cargas import register_load
from backlog_asp.application.correos import parametros_tienda
from backlog_asp.domain.abastecimiento import fecha_archivo
from backlog_asp.domain.calendario import d
from backlog_asp.domain.errores import GestionError, LoadError
from backlog_asp.domain.gestion import calcular
from backlog_asp.domain.partes import norm_part
from backlog_asp.infrastructure import database, esquema

solo_sqlite = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea su propio esquema: solo en una base de prueba")
U = {"id": None, "username": "prueba", "role": "admin"}
HOY = "2026-12-23"


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", HOY)
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def caso(conn, key, parte, **x):
    fila = {"key_notif": key, "notifctn": key, "line_item": 1, "assembly": parte, "option_jenny": "Miami", "eta_jenny": "2026-12-15",
            "created_on": "2026-12-07", "first_seen": "2026-12-21", "last_seen": "2026-12-23", "ship_to": "1", "list_name": "T",
            "tracking": "[]", "subs": "[]", "source_status": "abierto", "estado": "Nuevo", "updated_at": HOY, **x}
    conn.execute(f"INSERT INTO cases({','.join(fila)}) VALUES({','.join('?' * len(fila))})", list(fila.values()))


def guia(conn, parte, estado, edd=None, trk=None, tabla="kgb"):
    conn.execute(f"INSERT INTO {tabla}(tracking, prod_id, prod_norm, status, edd, qty) VALUES(?,?,?,?,?,1)",
                 (trk, parte, norm_part(parte), estado, edd))


def fuentes(conn, fecha="2026-12-23", tsl=()):
    for k in ("inventario", "openorders", "kgb", "tsl", "abcno"):
        register_load(conn, k, k, uuid.uuid4().hex, fecha, U, 1, {})
    for p, n in tsl:
        conn.execute("INSERT INTO tsl(part, part_norm, nivel, updated_at) VALUES(?,?,?,?)", (p, norm_part(p), n, HOY))


def casos(conn):
    return {c["key_notif"]: c for c in contexto.load_cases(conn, contexto.Context(conn))}


# ---------------------------------------------------------------- ETA
@solo_sqlite
def test_la_eta_nunca_queda_en_el_pasado(conn):
    guia(conn, "661-1", "In Transit", "2026-12-18", "ACSP001111")          # debía llegar y no se recibió
    guia(conn, "661-2", "In Transit", "2026-12-29", "ACSP002222")          # llega después de la ETA vencida
    transito = {"option_jenny": "In Transit"}
    caso(conn, "vencida", "661-9")
    caso(conn, "sin_eta", "661-9", eta_jenny=None)
    caso(conn, "guia_vencida", "661-1", tracking=json.dumps(["ACSP001111"]), **transito)
    caso(conn, "guia_vigente", "661-2", tracking=json.dumps(["ACSP002222"]), **transito)
    caso(conn, "plazo_festivo", "661-9", eta_jenny="2026-12-23")            # + 2 días = 25-dic
    caso(conn, "comprometida_vencida", "661-9", fecha_despacho="2026-12-10")
    conn.commit()
    cs = casos(conn)
    ctx = contexto.Context(conn)
    for c in cs.values():
        assert c["eta_ingram"] >= HOY and ctx.cal.is_business(d(c["eta_ingram"])), c["key_notif"]
        assert c["llegada"] is None or c["llegada"] >= HOY
        assert reporte_ingram.fila(c, ctx, *parametros_tienda(ctx))["New ETA Ingram"] == c["eta_ingram"]
    assert cs["plazo_festivo"]["eta_ingram"] == "2026-12-28"
    assert cs["guia_vigente"]["eta_ingram"] == "2026-12-30"                 # día hábil siguiente a la llegada
    assert cs["guia_vencida"]["llegada_vencida"] == "2026-12-18"
    assert any(a["code"] == "SIN_RECEPCION" and "18/12/2026" in a["text"] for a in cs["guia_vencida"]["alerts"])
    assert cs["vencida"]["eta_jenny"] == "2026-12-15"                       # la fecha de Apple no se toca


# ---------------------------------------------------------------- motivos
@solo_sqlite
def test_motivo_por_unidad_y_por_lo_que_viene_en_camino(conn):
    fuentes(conn, tsl=[(p, 2) for p in ("661-1", "661-2", "661-3", "661-4", "661-5")])
    conn.execute("INSERT INTO inventario(part, part_norm, cantidad, file_date) VALUES('661-1','661-1',1,?)", (HOY,))
    guia(conn, "661-1", "In Transit", "2026-12-29", "ACSP001111")
    guia(conn, "661-2", "Ship Backlog")
    guia(conn, "661-3", "In Transit", "2026-12-29", "ACSP003333", tabla="kgb_ceva")
    caso(conn, "a", "661-1", created_on="2026-12-01", eta_jenny="2026-12-10")
    caso(conn, "b", "661-1")
    caso(conn, "c", "661-2")
    caso(conn, "d", "661-3")
    caso(conn, "e", "661-4")
    caso(conn, "f", "661-5", comments_jenny="Use substitute part 661-7777")
    conn.commit()
    motivos.clasificar(conn, U)
    conn.commit()
    m = {k: (c["motivo"], c["motivo_auto"]) for k, c in casos(conn).items()}
    assert m["a"] == (None, "Sin faltante")                                  # la única unidad es suya
    assert m["b"][0] == "Logistics / Apple transportation"                   # la unidad es de otro caso: sí es un faltante
    assert m["c"][0] == "No inventory / No inventory"                        # Ship Backlog: Apple aún no la despacha
    assert m["d"][0] == "Logistics / Apple transportation"                   # viene hacia CEVA
    assert m["e"] == (None, "Posible Miss")
    assert m["f"][0] == "Systems / Parts substitution"
    ctx = contexto.Context(conn)
    assert reporte_ingram.fila(casos(conn)["c"], ctx, *parametros_tienda(ctx))["ETA Delay Reason"] == "Delay Shipping Apple"


@solo_sqlite
def test_el_motivo_puesto_no_cambia_y_sin_faltante_se_reevalua(conn):
    fuentes(conn, tsl=[("661-1", 2), ("661-2", 2)])
    conn.execute("INSERT INTO inventario(part, part_norm, cantidad, file_date) VALUES('661-1','661-1',1,?)", (HOY,))
    guia(conn, "661-2", "Ship Backlog")
    caso(conn, "a", "661-1")
    caso(conn, "b", "661-2")
    conn.commit()
    motivos.clasificar(conn, U)
    # se va la unidad y las dos partes salen de Apple: «a» recibe motivo; «b» conserva el suyo
    conn.execute("DELETE FROM inventario")
    guia(conn, "661-1", "In Transit", "2026-12-29", "ACSP001111")
    guia(conn, "661-2", "In Transit", "2026-12-29", "ACSP002222")
    conn.commit()
    motivos.clasificar(conn, U)
    conn.commit()
    cs = casos(conn)
    assert cs["a"]["motivo"] == "Logistics / Apple transportation"
    assert cs["b"]["motivo"] == "No inventory / No inventory"


@solo_sqlite
def test_variante_usa_el_tsl_del_primario_y_aviso_de_archivos_viejos(conn):
    fuentes(conn, fecha="2026-12-22", tsl=[("661-1", 3)])
    conn.execute("INSERT INTO sustitutos(part_norm, sustituto, sustituto_norm, prioridad, updated_at) VALUES('661-1','661-1B','661-1B','R1',?)", (HOY,))
    caso(conn, "a", "661-1B")
    caso(conn, "nuevo", "661-1", first_seen="2026-12-23")
    conn.commit()
    motivos.clasificar(conn, U)
    conn.commit()
    cs = casos(conn)
    assert cs["a"]["motivo_auto"] == "Posible Miss" and cs["nuevo"]["motivo_auto"] is None      # no TSL=0
    aviso = motivos.sin_evaluar(conn, None, list(cs.values()))
    assert aviso.startswith("1 líneas esperan") and "Inventario propio (el cargado es del 22/12/2026)" in aviso


# ---------------------------------------------------------------- archivos de inventario
def test_fecha_del_nombre_del_archivo():
    hoy = date(2026, 12, 23)
    assert fecha_archivo("inv 16-12-2026.XLSX", hoy) == "2026-12-16"
    assert fecha_archivo("inv 10-12-2026.XLSX", hoy) == "2026-12-10"          # día primero, no octubre
    assert fecha_archivo("Colombia_OnHand_20261214182804.csv", hoy) == "2026-12-14"
    assert fecha_archivo("ONHAND-DICIEMBRE23.xlsx", hoy) == "2026-12-23"
    assert fecha_archivo("ONHAND-DICIEMBRE30.xlsx", date(2027, 1, 4)) == "2026-12-30"
    assert fecha_archivo("CO_ASP_BOH_2026_12_18.xlsx", hoy) == "2026-12-18"
    assert fecha_archivo("INVENTARY_REPORT.XLSX", hoy) is None


@solo_sqlite
def test_colombia_onhand_es_inventario_propio_y_mb52_se_explica(conn):
    csv_ = b"SKU,Description,ONHAND-REAL,OH received,Allocated,Receiving process,TSL\n661-1,X,3,3,0,0,5\n"
    r = inventario.load_inventario(conn, csv_, "Colombia_OnHand_20261214182804.csv", None, U)
    assert r["unidades"] == 3 and r["fecha"] == "2026-12-14"
    with pytest.raises(LoadError, match="inventario propio"):
        ceva.load_ceva(conn, csv_, "Colombia_OnHand_20261214182804.csv", None, U)
    wb = openpyxl.Workbook()
    wb.active.append(["External Long Material Number", "Material Description", "Unrestricted"])
    wb.active.append(["5347939", "IPHONE", 1])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(LoadError, match="MPN"):
        inventario.load_inventario(conn, buf.getvalue(), "inventario 19-12-2026.XLSX", None, U)


# ---------------------------------------------------------------- estados de compra de un FG
def fg(**x):
    return {"propuesta": "FG", "sku_reemplazo": "MJXP4LZ/A", "aprobacion_kam": "Aprobada", "confirmacion_cliente": "Aprobada",
            "estado": "Aprobado", "apple_enviado": None, "css_linea": None, "pns": None, "sap_editado": None, "motivo": None,
            "option_jenny": "Miami", "fecha_recepcion": None, "fecha_despacho": None, "finalizado": None, "kam_enviado": None, **x}


def test_estados_de_compra_del_fg():
    assert calcular(fg(), {"estado": "Esperando compra"})["estado"]["ahora"] == "Esperando compra"
    assert calcular(fg(estado="Esperando compra"), {"estado": "Compra enviada"})["estado"]["ahora"] == "Compra enviada"
    assert calcular(fg(estado="Compra enviada"), {"fecha_recepcion": HOY})["estado"]["ahora"] == "Recibido"
    with pytest.raises(GestionError, match="solo aplica a FG"):
        calcular(fg(propuesta="WUR"), {"estado": "Esperando compra"})
    with pytest.raises(GestionError, match="ACM"):
        calcular(fg(aprobacion_kam="Pendiente", estado="En autorización"), {"estado": "Compra enviada"})


def test_estados_de_compra_se_pierden_si_cambia_lo_aprobado():
    old = fg(estado="Compra enviada")
    assert calcular(old, {"sku_reemplazo": "OTRO"})["estado"]["ahora"] == "En autorización"
    assert calcular(old, {"aprobacion_kam": "Rechazada"})["estado"]["ahora"] == "En gestión"
    assert calcular(old, {"propuesta": "Miami"})["estado"]["ahora"] == "En gestión"
    assert calcular(old, {"propuesta": "WUR"})["estado"]["ahora"] == "Aprobado"


def test_ingram_status_del_fg():
    base = {"aprobacion_cliente": "FG", "aprobacion_kam": "Aprobada", "confirmacion_cliente": "Aprobada"}
    assert reporte_ingram.estado_ingram({**base, "estado": "Esperando compra"}) == "New Line in Progress"
    assert reporte_ingram.estado_ingram({**base, "estado": "Compra enviada"}) == "FG in Transit"
