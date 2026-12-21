"""Los sustitutos se encadenan: todos los sustitutos de un primario se sustituyen entre sí y a los sustitutos de cada uno."""
import uuid

import pytest

from backlog_asp import config
from backlog_asp.application import contexto, gestion
from backlog_asp.domain import sustitutos
from backlog_asp.infrastructure import database, esquema

# 661-1 tiene dos sustitutos (R1 661-2, R2 661-3); 661-3 a su vez tiene a 661-4; 661-9 es una familia aparte
LISTADO = [("661-1", "661-1", "661-2", "R1"), ("661-1", "661-1", "661-3", "R2"), ("661-3", "661-3", "661-4", "R1"),
           ("661-9", "661-9", "661-10", "R1")]
FILAS = [(a, b, b, p) for a, _, b, p in LISTADO]


def _norms(vecinos, parte):
    return [x["norm"] for x in sustitutos.encadenar(vecinos, parte)]


def test_los_sustitutos_del_primario_se_encadenan_entre_si():
    v = sustitutos.vecinos(FILAS)
    assert _norms(v, "661-1") == ["661-2", "661-3", "661-4"]                 # R1, R2 y el sustituto del R2
    assert _norms(v, "661-2") == ["661-1", "661-3", "661-4"]                 # el hermano ve al primario, al otro y al nieto
    assert _norms(v, "661-3") == ["661-4", "661-1", "661-2"]                 # sus directos primero
    assert _norms(v, "661-4") == ["661-3", "661-1", "661-2"]
    assert _norms(v, "661-9") == ["661-10"] and _norms(v, "661-10") == ["661-9"]   # otra familia no se mezcla
    assert _norms(v, "661-77") == []                                         # sin listado: ninguno


def test_nivel_y_por_donde_se_llega():
    v = sustitutos.vecinos(FILAS)
    por = {x["norm"]: (x["nivel"], x["via"]) for x in sustitutos.encadenar(v, "661-1")}
    assert por == {"661-2": (1, None), "661-3": (1, None), "661-4": (2, "661-3")}
    por = {x["norm"]: (x["nivel"], x["via"]) for x in sustitutos.encadenar(v, "661-2")}
    assert por == {"661-1": (1, None), "661-3": (2, "661-1"), "661-4": (3, "661-3")}


def test_un_ciclo_no_se_repite():
    v = sustitutos.vecinos([("661-1", "661-2", "661-2", "R1"), ("661-2", "661-3", "661-3", "R1"), ("661-3", "661-1", "661-1", "R1")])
    assert sorted(_norms(v, "661-1")) == ["661-2", "661-3"]                  # ni se incluye a sí misma ni se cicla


@pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Borra la tabla de sustitutos: solo en una base de prueba")
def test_contexto_y_validacion_siguen_la_cadena(monkeypatch):
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    conn = database.connect()
    try:
        esquema.init_db(conn)
        conn.execute("DELETE FROM sustitutos")
        conn.executemany("INSERT INTO sustitutos(part_norm, sustituto, sustituto_norm, prioridad, updated_at) VALUES(?,?,?,?,?)",
                         [(a, b, c, p, "2026-12-17") for a, b, c, p in FILAS])
        ctx = contexto.Context(conn)
        assert [x["norm"] for x in ctx.sustitutos("661-2")] == ["661-1", "661-3", "661-4"]
        assert [x["nivel"] for x in ctx.sustitutos("661-2")] == [1, 2, 3]
        # Elegir como «Sustituto» uno que se alcanza por la cadena es válido; uno ajeno a la familia, no
        gestion._exigir_sustituto_oficial(conn, {"assembly": "661-2"}, {"propuesta": "Sustituto", "sku_reemplazo": "661-4"})
        with pytest.raises(Exception, match="no está en el listado oficial"):
            gestion._exigir_sustituto_oficial(conn, {"assembly": "661-2"}, {"propuesta": "Sustituto", "sku_reemplazo": "661-10"})
        # y un sustituto de la cadena no se manda a aprobar como reemplazo
        with pytest.raises(Exception, match="no necesita aprobación"):
            gestion._exigir_sustituto_oficial(conn, {"assembly": "661-2"}, {"propuesta": "WUR", "sku_reemplazo": "661-4"})
        conn.execute("DELETE FROM sustitutos")
        conn.commit()
    finally:
        conn.close()


def test_familias_del_listado():
    v = sustitutos.vecinos(FILAS)
    assert sustitutos.grupos(v) == [4, 2]                                      # {1,2,3,4} y {9,10}
