"""La guía por reportar no se queda solo en la pestaña Guías: cada caso que la espera lo alerta y el panel de avisos la lista."""
import uuid

import pytest

from backlog_asp import config
from backlog_asp.application import casos, contexto, gestion
from backlog_asp.infrastructure import database, esquema
from test_guias_destino import caso, kgb

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea y borra su propio esquema: solo en una base de prueba")
USUARIO = {"id": None, "username": "prueba", "role": "supervisor"}


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", "2026-12-15")
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def casos_por_parte(conn):
    return {c["assembly"]: c for c in contexto.load_cases(conn, contexto.Context(conn))}


def preparar(conn):
    caso(conn, 1, "661-10001", ["ACSP1"])                      # Ingram, Ship No Pickup, con EDD  -> reportar
    caso(conn, 2, "661-10002", ["ACSP2"])                      # CEVA, fuera de SLA, con EDD      -> reportar
    caso(conn, 3, "661-10003", ["ACSP3"])                      # Ingram, estado normal            -> no
    caso(conn, 4, "661-10004", ["ACSP4"])                      # Ingram, Ship No Pickup sin EDD   -> no
    caso(conn, 5, "661-10005", ["ACSP1"])                      # segunda línea que espera la misma guía
    caso(conn, 6, "661-10006", ["ACSP1"], extra={"finalizado": "2026-12-14"})      # ya despachada: no cuenta
    kgb(conn, "ACSP1", "661-10001", "0001919847", "2026-12-18", status="Ship No Pickup")
    kgb(conn, "ACSP2", "661-10002", "0000460241", "2026-12-19", tabla="kgb_ceva", sla="Out of SLA")
    kgb(conn, "ACSP3", "661-10003", "0001919847", "2026-12-18")
    kgb(conn, "ACSP4", "661-10004", "0001919847", None, status="Ship No Pickup")
    conn.commit()


def test_el_caso_alerta_la_guia_por_reportar_con_su_destino(conn):
    preparar(conn)
    por = casos_por_parte(conn)
    a = next(x for x in por["661-10001"]["alerts"] if x["code"] == "GUIA_POR_REPORTAR")
    assert a["level"] == "ambar" and "ACSP1" in a["text"] and "Ingram" in a["text"] and "Ship No Pickup" in a["text"]
    assert por["661-10001"]["guia_reportar"] == {"guia": "ACSP1", "destino": "Ingram", "motivo": "Ship No Pickup", "edd": "2026-12-18"}
    assert por["661-10001"]["nivel"] in ("ambar", "rojo")
    assert por["661-10002"]["guia_reportar"]["destino"] == "CEVA" and por["661-10002"]["guia_reportar"]["motivo"] == "Fuera de SLA"
    for parte in ("661-10003", "661-10004", "661-10006"):            # estado oportuno, sin EDD o ya despachado
        assert por[parte]["guia_reportar"] is None, parte
        assert all(x["code"] != "GUIA_POR_REPORTAR" for x in por[parte]["alerts"]), parte


def test_los_avisos_listan_las_guias_por_reportar(conn):
    preparar(conn)
    av = gestion.avisos(conn, USUARIO)
    assert [(g["guia"], g["destino"], g["motivo"], g["casos"]) for g in av["guias_reportar"]] == [
        ("ACSP1", "Ingram", "Ship No Pickup", 2), ("ACSP2", "CEVA", "Fuera de SLA", 1)]
    assert av["guias_reportar"][0]["edd"] == "2026-12-18" and av["guias_reportar"][0]["partes"] == ["661-10001", "661-10005"]
    assert av["total"] == len(av["solicitudes"]) + 2                     # suman al contador de la campana
    # son las mismas guías que marca la pestaña Guías
    assert {g["guia"] for g in casos.guias(conn)["guias"] if g["reportar"]} == {g["guia"] for g in av["guias_reportar"]}


def test_sin_guias_por_reportar_no_hay_avisos_de_guias(conn):
    caso(conn, 1, "661-10001", ["ACSP1"])
    kgb(conn, "ACSP1", "661-10001", "0001919847", "2026-12-18")
    conn.commit()
    assert gestion.avisos(conn, USUARIO)["guias_reportar"] == []
