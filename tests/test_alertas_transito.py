from datetime import date
from types import SimpleNamespace

from backlog_asp.domain.calendario import Calendar
from backlog_asp.domain.casos import alertas_transito

CASO = {"created_on": "2026-12-01"}


def ctx(hoy="2026-12-14", dias=10, cierre="2026-12-28"):
    return SimpleNamespace(today=date.fromisoformat(hoy), cal=Calendar(), dias_cambio=dias,
                           recepcion_hasta=date.fromisoformat(cierre) if cierre else None)


def codigos(c, llegada, despacho, sust=(), ceva=None, **kw):
    f = lambda x: date.fromisoformat(x) if x else None
    return {a["code"]: a for a in alertas_transito(c, ctx(**kw), f(llegada), f(despacho), list(sust), ceva)}


def test_edad_al_despachar():
    # Creado el 1/12 (el 8 es festivo): al 16/12 son 10 días hábiles; al 17/12, 11
    assert not codigos(CASO, "2026-12-15", "2026-12-16")
    a = codigos(CASO, "2026-12-16", "2026-12-17", sust=[{"parte": "661-1", "inventario": 2}])["CAMBIAR_SOLUCION"]
    assert "11 días hábiles" in a["text"] and "661-1" in a["text"] and a["level"] == "rojo"
    assert not codigos(CASO, "2026-12-16", "2026-12-17", dias=0)


def test_llega_despues_del_cierre():
    nuevo = {"created_on": "2026-12-14"}
    assert "LLEGA_TRAS_CIERRE" not in codigos(nuevo, "2026-12-28", "2026-12-29")
    assert codigos(nuevo, "2026-12-29", "2026-12-30")["LLEGA_TRAS_CIERRE"]["level"] == "rojo"
    assert codigos(nuevo, None, None)["LLEGA_TRAS_CIERRE"]["level"] == "ambar"
    assert "LLEGA_TRAS_CIERRE" not in codigos(nuevo, "2027-01-08", "2027-01-12", hoy="2027-01-04")
    assert "LLEGA_TRAS_CIERRE" not in codigos(nuevo, "2026-12-29", "2026-12-30", cierre=None)
