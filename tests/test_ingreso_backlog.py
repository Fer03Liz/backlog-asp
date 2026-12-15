"""Reporte de misses por día de ingreso al backlog (el archivo de Apple es acumulativo)."""
import uuid

import pytest

from backlog_asp import config
from backlog_asp.application import contexto
from backlog_asp.infrastructure import database, esquema

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea y borra su propio esquema: solo en una base de prueba")


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", "2026-12-15")
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def caso(conn, n, parte, creado="2026-12-10", extra=None):
    c = {"key_notif": f"{n:08d}|01", "notifctn": str(n), "line_item": 1, "assembly": parte, "created_on": creado, "ship_to": "1923001",
         "list_name": "TIENDA UNO", "option_jenny": "To be Defined", "tracking": "[]", "subs": "[]", "first_seen": "2026-12-14",
         "last_seen": "2026-12-14", "source_status": "abierto", "estado": "Nuevo", "aprobacion_kam": "No requiere", "warranty": "LP",
         **(extra or {})}
    conn.execute(f"INSERT INTO cases({','.join(c)}) VALUES({','.join('?' * len(c))})", list(c.values()))


def test_reporte_de_misses_por_dia_de_ingreso_al_backlog(conn):
    """El archivo es acumulativo: el reporte usa el día en que la orden entró al backlog, no el de creación."""
    conn.execute("INSERT INTO loads(kind, file_name, file_hash, file_date, loaded_at, [rows], summary) VALUES('backlog','a','h1','2026-12-10','2026-12-10',2,'{}')")
    caso(conn, 1, "661-10001", creado="2026-11-20", extra={"first_seen": "2026-12-10", "last_seen": "2026-12-15"})   # venía en el 1.er archivo
    caso(conn, 2, "661-10002", creado="2026-11-25", extra={"first_seen": "2026-12-12", "last_seen": "2026-12-15"})   # entró el 12
    caso(conn, 3, "661-10003", creado="2026-12-12", extra={"first_seen": "2026-12-12", "last_seen": "2026-12-15"})
    conn.commit()
    from backlog_asp.application import reportes
    ctx = contexto.Context(conn)
    _, filas, avisos = reportes._faltas(conn, ctx, {}, "2026-12-11", "2026-12-15")
    assert [f["Key_Notif"] for f in filas] == ["00000002|01", "00000003|01"]            # el creado el 25-nov entra por su ingreso del 12
    assert {f["Backlog entry date"] for f in filas} == {"2026-12-12"} and not any(f["Entry date note"] for f in filas)
    _, filas, avisos = reportes._faltas(conn, ctx, {}, "2026-12-10", "2026-12-10")
    assert [f["Key_Notif"] for f in filas] == ["00000001|01"] and filas[0]["Entry date note"].startswith("Initial load")
    assert any("primer archivo" in a for a in avisos)
