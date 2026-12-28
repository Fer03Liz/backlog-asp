"""23-dic-2026: la ETA nunca queda en el pasado, el motivo se evalúa por la unidad de cada caso y estados de compra de un FG."""
import io
import json
import uuid
from datetime import date

import openpyxl
import pytest

from backlog_asp import config
from backlog_asp.application import calculado, ceva, contexto, inventario, motivos, reporte_ingram
from backlog_asp.application.cargas import register_load
from backlog_asp.application.correos import parametros_tienda
from backlog_asp.domain.abastecimiento import fecha_archivo
from backlog_asp.domain.calendario import d
from backlog_asp.domain.errores import GestionError, LoadError
from backlog_asp.domain.gestion import calcular, normalizar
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
            "estado": "Por montar en ALAC", "apple_enviado": None, "compra_fg": "Esperando compra", "css_linea": None, "pns": None, "sap_editado": None, "motivo": None,
            "option_jenny": "Miami", "fecha_recepcion": None, "fecha_despacho": None, "finalizado": None, "kam_enviado": None, **x}


def test_compra_del_fg_en_paralelo():
    # la compra no mueve el estado: el caso sigue mostrando en qué va con ALAC
    d = calcular(fg(), {"compra_fg": "Compra enviada"})
    assert d["compra_fg"]["ahora"] == "Compra enviada" and "estado" not in d
    # al aprobar la ACM, la compra queda pendiente sola
    d = calcular(fg(aprobacion_kam="Pendiente", confirmacion_cliente="Pendiente", estado="En autorización", compra_fg=None), {"aprobacion_kam": "Aprobada"})
    assert d["compra_fg"]["ahora"] == "Esperando compra" and d["estado"]["ahora"] == "Aprobado por ACM"
    with pytest.raises(GestionError, match="solo aplica a un FG"):
        calcular(fg(propuesta="WUR", compra_fg=None), {"compra_fg": "Compra enviada"})
    with pytest.raises(GestionError, match="ACM"):
        calcular(fg(aprobacion_kam="Pendiente", estado="En autorización", compra_fg=None), {"compra_fg": "Compra enviada"})


def test_la_compra_se_pierde_si_cambia_lo_aprobado():
    old = fg(compra_fg="Compra enviada")
    d = calcular(old, {"sku_reemplazo": "OTRO"})
    assert d["estado"]["ahora"] == "En autorización" and d["compra_fg"]["ahora"] is None
    assert calcular(old, {"aprobacion_kam": "Rechazada"})["estado"]["ahora"] == "En gestión"
    for otra in ("Miami", "WUR"):
        d = calcular(old, {"propuesta": otra})
        assert d["estado"]["ahora"] == "Nueva solución" and d["compra_fg"]["ahora"] is None


def test_ingram_status_del_fg():
    base = {"aprobacion_cliente": "FG", "aprobacion_kam": "Aprobada", "confirmacion_cliente": "Aprobada"}
    assert reporte_ingram.estado_ingram({**base, "compra_fg": "Esperando compra"}) == "FG in Transit"
    assert reporte_ingram.estado_ingram({**base, "compra_fg": "Compra enviada"}) == "FG in Transit"


# ---------------------------------------------------------------- la ETA queda fija y todo cambio se justifica
def _guardar(conn, monkeypatch=None, hoy=None):
    if hoy:
        monkeypatch.setenv("BACKLOG_HOY", hoy)
    calculado.refrescar(conn)
    return casos(conn)


@solo_sqlite
def test_la_eta_queda_fija_y_al_vencer_lleva_causa(conn, monkeypatch):
    aprobado = {"option_jenny": "FG", "aprobacion_kam": "Aprobada", "sku_reemplazo": "MJXP4LZ/A"}
    caso(conn, "alac", "661-1", confirmacion_cliente="Aprobada", apple_enviado="2026-12-20", **aprobado)
    caso(conn, "compra", "661-1", confirmacion_cliente="Aprobada", compra_fg="Esperando compra", **aprobado)
    caso(conn, "ceva", "661-2", option_jenny="OH")
    caso(conn, "miami", "661-3")
    conn.execute("INSERT INTO miami_purchases(key_notif, part_norm, proveedor, estado, fecha_estado, fecha_compra, created_at) "
                 "VALUES('ceva','661-2','CEVA Colombia','Comprada','2026-12-20','2026-12-20','2026-12-20')")
    conn.commit()
    antes = {k: c["eta_ingram"] for k, c in _guardar(conn).items()}
    assert {k: c["eta_ingram"] for k, c in _guardar(conn, monkeypatch, "2026-12-24").items()} == antes     # no se corre sola
    cs = _guardar(conn, monkeypatch, "2027-01-13")
    assert {k: c["eta_causa"] for k, c in cs.items()} == {
        "alac": "Aprobación o cotización pendiente", "compra": "La compra se demoró", "ceva": "CEVA se demoró en entregar",
        "miami": "Sin inventario, en busca de solución"}
    assert cs["alac"]["eta_detalle"] == "Correo a ALAC del 20/12/2026, sin respuesta."
    for k, c in cs.items():
        assert c["eta_ingram"] >= "2027-01-13" and c["eta_anterior"] == antes[k]
    ctx = contexto.Context(conn)
    f = reporte_ingram.fila(cs["alac"], ctx, *parametros_tienda(ctx))
    assert "approval pending (ALAC, ACM or customer)" in f["Observations / Action Plan"] and f["ETA Delay Reason"] == "Delay Customer Confirmation"
    assert conn.execute("SELECT COUNT(*) n FROM audit_log WHERE username='sistema' AND target='alac'").fetchone()["n"] == 1
    fila = conn.execute("SELECT * FROM caso_calculado WHERE key_notif='miami'").fetchone()
    assert fila["fecha_tienda"] == fila["eta_ingram"] == cs["miami"]["eta_ingram"] and fila["eta_causa"]


@solo_sqlite
def test_recepcion_con_la_guia_en_transito_no_adelanta_la_eta(conn):
    """Casos reales del 23-dic: recepción y despacho registrados, pero la guía llega el 8 de enero."""
    guia(conn, "661-1", "In Transit", "2027-01-08", "ACSP001111")
    caso(conn, "a", "661-1", option_jenny="In Transit", tracking=json.dumps(["ACSP001111"]), estado="En gestión",
         fecha_recepcion="2026-12-22", fecha_despacho="2026-12-24")
    conn.commit()
    c = _guardar(conn)["a"]
    assert c["eta_ingram"] == "2027-01-12" and c["eta_anterior"] == "2026-12-24"            # el 11 es festivo
    assert c["eta_causa"] == "El tránsito movió la entrega" and "08/01/2027" in c["eta_detalle"]


@solo_sqlite
def test_si_el_transito_mueve_la_entrega_se_mueve_la_eta(conn, monkeypatch):
    """Ferxxo, 23-dic: si ellos mueven la fecha de entrega, la ETA se mueve sola, con su causa."""
    mover = lambda f: conn.execute("UPDATE kgb SET edd=? WHERE tracking='ACSP001111'", (f,))
    guia(conn, "661-1", "In Transit", "2026-12-29", "ACSP001111")
    caso(conn, "a", "661-1", option_jenny="In Transit", eta_jenny="2026-12-30", tracking=json.dumps(["ACSP001111"]))
    caso(conn, "a_mano", "661-1", option_jenny="In Transit", eta_jenny="2026-12-30", tracking=json.dumps(["ACSP001111"]))
    conn.commit()
    assert {c["eta_ingram"] for c in _guardar(conn).values()} == {"2026-12-30"}
    conn.execute("UPDATE cases SET eta_ingram='2027-01-06', eta_manual=1 WHERE key_notif='a_mano'")
    # el mismo KGB no mueve nada
    cs = _guardar(conn, monkeypatch, "2026-12-24")
    assert cs["a"]["eta_ingram"] == "2026-12-30" and cs["a"]["eta_anterior"] is None and cs["a_mano"]["eta_ingram"] == "2027-01-06"
    # más tarde: se corre, también la que puso una persona, porque la pieza ya no alcanza a llegar
    mover("2027-01-08")
    cs = _guardar(conn)
    assert (cs["a"]["eta_ingram"], cs["a"]["eta_anterior"]) == ("2027-01-12", "2026-12-30")               # el 11 es festivo
    assert (cs["a_mano"]["eta_ingram"], cs["a_mano"]["eta_anterior"]) == ("2027-01-12", "2027-01-06")
    assert cs["a"]["eta_causa"] == "El tránsito movió la entrega"
    assert cs["a"]["eta_detalle"] == "El KGB pasó la entrega del 29/12/2026 al 08/01/2027."
    ctx = contexto.Context(conn)
    f = reporte_ingram.fila(cs["a"], ctx, *parametros_tienda(ctx))
    assert f["New ETA Ingram"] == "2027-01-12" and f["ETA Delay Reason"] == "Delay Shipping Apple"
    assert "Ingram ETA moved from 12/30 to 1/12: delivery date moved in transit." in f["Observations / Action Plan"]
    # más temprano: se adelanta; no es un atraso, pero queda por qué cambió
    conn.execute("UPDATE cases SET eta_ingram='2027-01-20', eta_manual=1 WHERE key_notif='a_mano'")
    mover("2027-01-04")
    cs = _guardar(conn)
    assert (cs["a"]["eta_ingram"], cs["a"]["eta_anterior"]) == ("2027-01-05", "2027-01-12")
    assert cs["a"]["eta_causa"] == "El tránsito movió la entrega" and cs["a_mano"]["eta_ingram"] == "2027-01-20"
    assert _guardar(conn)["a"]["eta_ingram"] == "2027-01-05"
    assert conn.execute("SELECT COUNT(*) n FROM audit_log WHERE username='sistema' AND target='a'").fetchone()["n"] == 2


@solo_sqlite
def test_guia_a_ceva_da_tres_dias_habiles(conn):
    """Ferxxo, 24-dic: guía a Ingram, un día después de la llegada; a CEVA/Anovo, por lo menos tres."""
    guia(conn, "661-1", "In Transit", "2027-01-08", "ACSP001111")
    guia(conn, "661-2", "In Transit", "2027-01-08", "ACSP002222", tabla="kgb_ceva")
    guia(conn, "661-9", "In Transit", "2027-01-08", "ACSP003333", tabla="kgb_ceva")
    for k, p, g in (("ingram", "661-1", "ACSP001111"), ("ceva", "661-2", "ACSP002222"), ("otra_parte", "661-3", "ACSP003333")):
        caso(conn, k, p, option_jenny="In Transit", eta_jenny="2026-12-30", tracking=json.dumps([g]))
    conn.commit()
    cs = _guardar(conn)
    assert cs["ingram"]["eta_ingram"] == "2027-01-12" and cs["ceva"]["eta_ingram"] == "2027-01-14"        # el 11 es festivo
    assert cs["otra_parte"]["eta_ingram"] == "2027-01-04"                 # la guía no trae su pieza: ETA de Apple + tolerancia
    conn.execute("UPDATE kgb_ceva SET edd='2027-01-04' WHERE tracking='ACSP002222'")
    c = _guardar(conn)["ceva"]
    assert (c["eta_ingram"], c["eta_anterior"], c["eta_causa"]) == ("2027-01-07", "2027-01-14", "El tránsito movió la entrega")


def test_cambiar_la_fecha_exige_causa(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", HOY)
    old = fg(fecha_despacho="2026-12-24", eta_ingram="2026-12-24")
    with pytest.raises(GestionError, match="causa"):
        calcular(old, {"fecha_despacho": "2026-12-30"})
    for causa in ("Otra (explicar)", "Se adelantó la fecha", "CEVA se demoró en despachar"):          # fuera de la lista corta
        with pytest.raises(GestionError, match="no válida"):
            normalizar({"eta_causa": causa})
    with pytest.raises(GestionError, match="pasado"):
        calcular(old, {"fecha_despacho": "2026-12-22"})
    diff = calcular(old, {"fecha_despacho": "2026-12-30", "eta_causa": "CEVA se demoró en entregar"})
    assert diff["eta_ingram"]["ahora"] == "2026-12-30" and diff["eta_anterior"]["ahora"] == "2026-12-24"
    assert diff["eta_causa"]["ahora"] == "CEVA se demoró en entregar" and diff["eta_manual"]["ahora"] == 1
    assert calcular(old, {"fecha_despacho": HOY})["eta_causa"]["ahora"] == "Se adelantó la fecha"
    assert "eta_causa" not in calcular(fg(), {"fecha_despacho": "2026-12-30"})               # primera fecha: no hay cambio


def test_nunca_sale_other_ni_new_line_in_progress():
    for opcion in ("In Transit", "Miami", "OH", "To be Defined", "Refund", None):
        for propuesta in (None, "Sustituto", "CEVA Colombia", "Miami", "In Transit", "Otra"):
            for estado in ("Nuevo", "Esperando GSX", "Aprobado por ACM"):
                assert reporte_ingram.estado_ingram({"option_jenny": opcion, "propuesta": propuesta, "estado": estado}) in reporte_ingram.ESTADOS


@solo_sqlite
def test_una_eta_para_hoy_o_manana_sin_la_pieza_se_mueve_con_causa(conn, monkeypatch):
    caso(conn, "oh", "661-1", option_jenny="OH")
    caso(conn, "de_apple", "661-1", option_jenny="OH")
    caso(conn, "a_mano", "661-1", option_jenny="OH")
    conn.commit()
    assert {c["eta_ingram"] for c in _guardar(conn).values()} == {"2026-12-28"}
    conn.execute("UPDATE cases SET eta_jenny='2026-12-28' WHERE key_notif='de_apple'")
    conn.execute("UPDATE cases SET eta_manual=1 WHERE key_notif='a_mano'")
    cs = _guardar(conn, monkeypatch, "2026-12-27")
    assert cs["oh"]["eta_ingram"] == "2026-12-29" and cs["oh"]["eta_causa"] == "La compra se demoró"
    assert cs["de_apple"]["eta_ingram"] == cs["a_mano"]["eta_ingram"] == "2026-12-28"
