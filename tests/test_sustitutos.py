import uuid

import pytest

from backlog_asp import config
from backlog_asp.application import contexto, gestion
from backlog_asp.infrastructure import database, esquema

PARES = [("661-43090", "661-43091"), ("661-43096", "661-43097"), ("661-43102", "661-43104"),
         ("661-43103", "661-43105"), ("661-43114", "661-43116")]


@pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Borra la tabla de sustitutos: solo en una base de prueba")
def test_sustitutos_en_los_dos_sentidos(monkeypatch):
    # Base temporal propia: nunca la de pruebas del equipo
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    conn = database.connect()
    try:
        esquema.init_db(conn)
        conn.execute("DELETE FROM sustitutos")
        conn.executemany("INSERT INTO sustitutos(part_norm, sustituto, sustituto_norm, prioridad, updated_at) "
                         "VALUES(?,?,?,?,?)", [(a, b, b, "R1", "2026-12-14") for a, b in PARES])
        ctx = contexto.Context(conn)
        for a, b in PARES:
            assert [x["norm"] for x in ctx.sustitutos(a)] == [b]
            assert [x["norm"] for x in ctx.sustitutos(b)] == [a]
            # Proponer el primario como «Sustituto» en un caso que pide el sustituto es válido
            gestion._exigir_sustituto_oficial(conn, {"assembly": b}, {"propuesta": "Sustituto", "sku_reemplazo": a})
            with pytest.raises(Exception, match="sustituto oficial"):
                gestion._exigir_sustituto_oficial(conn, {"assembly": b}, {"propuesta": "WUR", "sku_reemplazo": a})
        conn.execute("DELETE FROM sustitutos")
        conn.commit()
    finally:
        conn.close()
