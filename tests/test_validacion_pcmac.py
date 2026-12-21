"""Validación diaria: no debe existir nada de PCMAC (el soldto 7 viene marcado «no debe tener casos»)."""
import uuid

import pytest

from backlog_asp import config
from backlog_asp.application import contexto, reporte_cuentas, soldto
from backlog_asp.infrastructure import database, esquema
from test_reporte_ingram import USUARIO, caso

pytestmark = pytest.mark.skipif(config.DB_ENGINE != "sqlite", reason="Crea y borra su propio esquema: solo en una base de prueba")


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setenv("BACKLOG_HOY", "2026-12-15")
    monkeypatch.setattr(config, "DB_SCHEMA", f"backlog_test_{uuid.uuid4().hex[:8]}")
    c = database.connect()
    esquema.init_db(c)
    yield c
    c.close()


def test_validacion_diaria_nada_de_pcmac(conn):
    """PCMAC no debe tener tiendas con casos abiertos: se avisa cada vez que se carga el backlog o se abre Avisos."""
    assert {s["numero"] for s in soldto.maestro(conn) if s["sin_casos"]} == {7}
    assert soldto.validar(conn) == []
    caso(conn, 1, "661-10001", ship_to="1923001", nombre="MAC CENTER NORTE", opcion="Miami")
    caso(conn, 2, "661-10002", ship_to="1923005", nombre="PC MAC CALLE 80", opcion="Miami")
    caso(conn, 3, "661-10003", ship_to="1923006", nombre="PCMAC CENTRO", opcion="Miami", extra={"finalizado": "2026-12-14"})   # ya salió
    conn.execute("INSERT INTO shipto(ship_to, name) VALUES(?, ?)", ("1923007", "PCMAC SUR"))          # en el archivo de tiendas
    conn.commit()
    v = soldto.validar(conn)
    assert [(t["ship_to"], t["soldto"], t["abiertos"], t["fuente"]) for t in v] == [
        ("1923005", 7, 1, "backlog"), ("1923007", 7, 0, "archivo de tiendas")]
    assert soldto.panel(conn)["validacion"] == v
    # asignada a mano a otro soldto, deja de ser PCMAC; y el admin puede apagar la vigilancia
    soldto.asignar(conn, USUARIO, "1923005", 5)
    conn.commit()
    assert [t["ship_to"] for t in soldto.validar(conn)] == ["1923007"]
    resumen = {r["cuenta"]: r for r in reporte_cuentas.resumen(conn, contexto.Context(conn))}
    assert resumen["PCMAC SERVICIOS Y VENTAS SA"]["vigilada"]                   # la lista de correos también la marca
    s = next(x for x in soldto.maestro(conn) if x["numero"] == 7)
    soldto.guardar(conn, USUARIO, 7, s["nombre"], s["sap_id"], s["claves"], sin_casos=False)
    conn.commit()
    assert soldto.validar(conn) == []
    esquema.sembrar_soldto(conn.execute, "2026-12-15")               # la semilla no vuelve a encender lo que se apagó
    conn.commit()
    assert soldto.validar(conn) == []
    resumen = {r["cuenta"]: r for r in reporte_cuentas.resumen(conn, contexto.Context(conn))}
    assert not resumen["PCMAC SERVICIOS Y VENTAS SA"]["vigilada"]
