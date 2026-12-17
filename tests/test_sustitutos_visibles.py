"""Sustitutos: el caso con unidad asignada por sustituto sigue marcado; el que se quedó sin unidad no ve stock ajeno."""
import uuid

import pytest

from backlog_asp import config
from backlog_asp.application import contexto, gestion
from backlog_asp.application.cargas import register_load
from backlog_asp.infrastructure import database, esquema

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea y borra su propio esquema: solo en una base de prueba")
USUARIO = {"id": None, "username": "prueba"}


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", "2026-12-15")
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def caso(conn, n, parte, creado="2026-12-10"):
    c = {"key_notif": f"{n:08d}|01", "notifctn": str(n), "line_item": 1, "assembly": parte, "created_on": creado, "ship_to": "1923001",
         "list_name": "TIENDA UNO", "option_jenny": "Miami", "eta_jenny": "2026-12-22", "tracking": "[]", "subs": "[]",
         "first_seen": "2026-12-14", "last_seen": "2026-12-14", "source_status": "abierto", "estado": "Nuevo",
         "aprobacion_kam": "No requiere", "warranty": "LP"}
    conn.execute(f"INSERT INTO cases({','.join(c)}) VALUES({','.join('?' * len(c))})", list(c.values()))


def escenario(conn, inventario):
    for prio, s in (("R1", "661-43091"), ("R2", "661-43092")):               # 43090 es el primario; 43091 y 43092, sus sustitutos
        conn.execute("INSERT INTO sustitutos(part_norm, sustituto, sustituto_norm, prioridad) VALUES(?,?,?,?)", ("661-43090", s, s, prio))
    for p, q in inventario.items():
        conn.execute("INSERT INTO inventario(part, part_norm, cantidad, file_date) VALUES(?,?,?,?)", (p, p, q, "2026-12-14"))
    register_load(conn, "inventario", "inv.xlsx", "h", "2026-12-14", USUARIO, 1, {})
    conn.commit()
    ctx = contexto.Context(conn)
    return {c["key_notif"][:8].lstrip("0"): c for c in contexto.load_cases(conn, ctx)}


def test_vice_versa_el_caso_del_sustituto_ve_el_stock_del_primario(conn):
    caso(conn, 1, "661-43091")
    c = escenario(conn, {"661-43090": 1})["1"]
    assert [x["parte"] for x in c["sustitutos_disponibles"]] == ["661-43090"] and c["sustituto_disponible"]


def test_caso_con_unidad_asignada_por_sustituto_sigue_marcado(conn):
    for n in (1, 2, 3):
        caso(conn, n, "661-43091", creado=f"2026-12-0{n}")                  # piden el sustituto; hay 2 unidades del primario
    casos = escenario(conn, {"661-43090": 2})
    for k in ("1", "2"):                                                      # los más antiguos reciben la unidad
        c = casos[k]
        assert c["inventario"] == {"parte": "661-43090", "via": "sustituto"} and c["sustituto_asignado"] == "661-43090"
        assert c["sustituto_disponible"] and [(x["parte"], x["inventario"]) for x in c["sustitutos_disponibles"]] == [("661-43090", 1)]
    # el tercero se queda sin unidad: ya no ve como disponible lo que es de los otros, pero sabe que existe y está repartido
    c3 = casos["3"]
    assert c3["inventario"] is None and c3["sustitutos_disponibles"] == [] and not c3["sustituto_disponible"]
    assert c3["sustitutos_repartidos"] == [{"parte": "661-43090", "qty": 2}]


def test_unidad_libre_la_ve_el_caso_sin_asignar(conn):
    caso(conn, 1, "661-43091", creado="2026-12-01")
    caso(conn, 2, "661-43092", creado="2026-12-02")                          # 43092 también tiene al 43090 como sustituto
    casos = escenario(conn, {"661-43090": 2})
    assert casos["1"]["inventario"]["via"] == casos["2"]["inventario"]["via"] == "sustituto"


def test_seleccion_en_lote_acepta_los_casos_con_unidad_por_sustituto(conn):
    for n in (1, 2, 3):
        caso(conn, n, "661-43091", creado=f"2026-12-0{n}")
    escenario(conn, {"661-43090": 2})
    keys = [f"{n:08d}|01" for n in (1, 2, 3)]
    r = gestion._del_letrero(conn, "__sustituto__", keys)
    assert r[keys[0]] == ({"propuesta": "Sustituto", "sku_reemplazo": "661-43090"}, None)
    assert r[keys[1]] == ({"propuesta": "Sustituto", "sku_reemplazo": "661-43090"}, None)
    assert r[keys[2]] == (None, "sin sustituto disponible")


def test_hermanos_y_sustitutos_de_los_sustitutos_encadenados(conn):
    """El caso que pide 43091 usa el stock de su hermano 43092 y el de un sustituto del hermano (43093, nivel 2)."""
    conn.execute("INSERT INTO sustitutos(part_norm, sustituto, sustituto_norm, prioridad) VALUES(?,?,?,?)",
                 ("661-43092", "661-43093", "661-43093", "R1"))
    caso(conn, 1, "661-43091", creado="2026-12-01")
    caso(conn, 2, "661-43091", creado="2026-12-02")
    casos = escenario(conn, {"661-43092": 1, "661-43093": 1})                 # 43090 es el primario; no hay unidades de él
    c1, c2 = casos["1"], casos["2"]
    assert c1["sustitutos_oficiales"] == ["661-43090", "661-43092", "661-43093"]
    assert c1["sustitutos_encadenados"] == {"661-43092": "661-43090", "661-43093": "661-43092"}   # cada una dice por cuál se llega
    assert c1["inventario"] == {"parte": "661-43092", "via": "sustituto"}      # primero la de nivel 1
    assert c2["inventario"] == {"parte": "661-43093", "via": "sustituto"}      # y el siguiente caso toma la de nivel 2
    assert [(x["parte"], x["via"]) for x in c1["sustitutos_disponibles"]] == [("661-43092", "661-43090")]
