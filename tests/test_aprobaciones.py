"""Flujo del 21-dic-2026: unidad completa para el cambio de color y orden de los pasos antes de despachar."""
from datetime import date

from backlog_asp.application.reemplazos import aprobado, falta_gsx
from backlog_asp.domain.gestion import calcular
from backlog_asp.domain.partes import es_unidad_completa, reemplazo_en_aprobacion


def test_unidad_completa():
    for d in ("Sage 256GB iPhone 17 ROW CI/AR", "SVC,IPHONE18PROMAX,ROW,256GB,BLK,CI/AR", "iPad (A16) Wi-Fi, 256GB, Blue",
              "AirPods Max, Blue", "SVC,WATCH,46MM,BLK"):
        assert es_unidad_completa(d) is True, d
    for d in ("Logic Board, 256GB, iPhone 17, ROW", "Display, Midnight", "Top Case, Midnight, MacBook Air", "SVC,ADAPTER,60W",
              "Left AirPod", "Rear System, iPhone 17, 256GB"):
        assert es_unidad_completa(d) is False, d
    assert es_unidad_completa("") is None and es_unidad_completa(None) is None


def test_el_wur_espera_a_la_acm_y_al_cliente():
    caso = {"aprobacion_cliente": "WUR", "aprobacion_kam": "Aprobada", "confirmacion_cliente": None}
    assert not aprobado(caso) and reemplazo_en_aprobacion("WUR", "Aprobada", None)
    assert aprobado({**caso, "confirmacion_cliente": "Aprobada"})
    # lo que ya se había enviado a ALAC no vuelve a quedar esperando al cliente
    assert aprobado({**caso, "apple_enviado": "2026-12-18"}) and not reemplazo_en_aprobacion("WUR", "Aprobada", None, "2026-12-18")


def test_orden_despues_de_alac():
    caso = {"option_jenny": None, "propuesta": "FG"}
    assert "ALAC" in falta_gsx(caso)
    assert "ALAC" in falta_gsx(caso) and "compra del FG" in falta_gsx(caso)             # van en paralelo: hacen falta los dos
    assert falta_gsx({**caso, "css_linea": "2026-12-21"}) == "falta la compra del FG"
    assert "ALAC" in falta_gsx({**caso, "compra_fg": "Compra enviada"})
    assert "compra" not in falta_gsx({**caso, "reserva_sku": "MJX"}) and "compra" not in falta_gsx({**caso, "propuesta": "WUR"})
    caso["compra_fg"] = "Compra enviada"
    assert "PNS" in falta_gsx({**caso, "css_linea": "2026-12-21"})
    assert "SAP" in falta_gsx({**caso, "css_linea": "2026-12-21", "pns": "2026-12-21"})
    assert falta_gsx({**caso, "css_linea": "2026-12-21", "pns": "2026-12-21", "sap_editado": "2026-12-21"}) is None


def test_cambiar_el_sku_aprobado_pide_todo_de_nuevo():
    old = {"propuesta": "WUR", "sku_reemplazo": "661-1", "aprobacion_kam": "Aprobada", "confirmacion_cliente": "Aprobada",
           "estado": "En autorización", "apple_enviado": date.today().isoformat(), "css_linea": None, "pns": None, "sap_editado": None,
           "option_jenny": None, "fecha_recepcion": None, "fecha_despacho": None, "finalizado": None, "kam_enviado": "2026-12-18"}
    diff = calcular(old, {"sku_reemplazo": "661-2", "aprobacion_kam": "Aprobada"})
    assert diff["aprobacion_kam"]["ahora"] == "Pendiente" and diff["confirmacion_cliente"]["ahora"] == "Pendiente"
    assert diff["apple_enviado"]["ahora"] is None


def test_reemplazos_por_comprar_reparte_lo_que_tiene_ceva():
    from backlog_asp.application.compras_ceva import reemplazos_por_comprar

    def caso(k, creado, **extra):
        return dict({"key_notif": k, "created_on": creado, "sku_reemplazo": "661-1", "aprobacion_cliente": "WUR",
                     "aprobacion_kam": "Aprobada", "confirmacion_cliente": "Aprobada", "sku_ceva": 1}, **extra)

    casos = [caso("nuevo", "2026-12-10"), caso("viejo", "2026-12-01"),
             caso("sin_cliente", "2026-11-01", confirmacion_cliente="Pendiente")]
    assert [x["key"] for x in reemplazos_por_comprar(None, casos)] == ["viejo"]
    assert reemplazos_por_comprar(None, [caso("propio", "2026-12-01", sku_propio=1)]) == []


def test_reemplazo_distingue_pieza_de_unidad():
    from backlog_asp.domain.partes import es_pieza

    assert es_pieza("256GB, Logic Board, ROW") and es_pieza("Display, iPhone 17")
    assert not es_pieza("Sage 256GB iPhone 17 ROW CI/AR") and not es_pieza("")


def _caso(**extra):
    return {"propuesta": "WUR", "sku_reemplazo": "661-1", "aprobacion_kam": "Pendiente", "confirmacion_cliente": "Pendiente",
            "estado": "En autorización", "apple_enviado": None, "css_linea": None, "pns": None, "sap_editado": None, "motivo": None,
            "option_jenny": None, "fecha_recepcion": None, "fecha_despacho": None, "finalizado": None, "kam_enviado": "2026-12-18", **extra}


def test_estado_aprobado_va_a_la_par_de_la_acm():
    # la ACM aprueba: el caso pasa a «Aprobado por ACM» (el formulario envía también el estado sin tocar)
    d = calcular(_caso(), {"aprobacion_kam": "Aprobada", "estado": "En autorización"})
    assert d["estado"]["ahora"] == "Aprobado por ACM" and d["kam_respuesta"]["ahora"] and "confirmacion_cliente" not in d
    # elegir Aprobado registra la aprobación, aunque el formulario envíe la aprobación anterior
    d = calcular(_caso(), {"estado": "Aprobado por ACM", "aprobacion_kam": "Pendiente"})
    assert d["aprobacion_kam"]["ahora"] == "Aprobada" and d["estado"]["ahora"] == "Aprobado por ACM"
    # un estado elegido a propósito manda, y uno más avanzado no retrocede
    assert calcular(_caso(), {"aprobacion_kam": "Aprobada", "estado": "Sin solución"})["estado"]["ahora"] == "Sin solución"
    assert "estado" not in calcular(_caso(estado="Recibido"), {"aprobacion_kam": "Aprobada"})


def test_estado_aprobado_se_pierde_si_cambia_lo_aprobado():
    old = _caso(estado="Por montar en ALAC", aprobacion_kam="Aprobada", confirmacion_cliente="Aprobada")
    assert calcular(old, {"sku_reemplazo": "661-2"})["estado"]["ahora"] == "En autorización"
    assert calcular(old, {"aprobacion_kam": "Rechazada"})["estado"]["ahora"] == "En gestión"
    d = calcular(old, {"propuesta": "Miami"})
    assert d["estado"]["ahora"] == "Nueva solución" and d["solucion_anterior"]["ahora"] == "WUR" and d["miami_desde"]["ahora"]
    # la pieza llegó antes que la línea de GSX: guarda la fecha y sigue mostrando que falta ALAC
    d = calcular({**old, "apple_enviado": "2026-12-22", "estado": "Esperando GSX"}, {"fecha_recepcion": "2026-12-23"})
    assert "estado" not in d and d["fecha_recepcion"]
    assert calcular({**old, "apple_enviado": "2026-12-22", "estado": "Esperando GSX", "fecha_recepcion": "2026-12-23"},
                    {"css_linea": "2026-12-24"})["estado"]["ahora"] == "Recibido"


def test_aprobado_solo_para_reemplazos():
    import pytest
    from backlog_asp.domain.errores import GestionError
    with pytest.raises(GestionError):
        calcular(_caso(propuesta=None, option_jenny="In Transit", estado="En gestión", aprobacion_kam="No requiere"), {"estado": "Aprobado por ACM"})
    old = _caso(propuesta=None, option_jenny="Substitute Upgrade or/and Color change")
    assert calcular(old, {"estado": "Aprobado por ACM"})["aprobacion_kam"]["ahora"] == "Aprobada"


def test_migracion_de_lo_ya_aprobado():
    import sqlite3
    from backlog_asp.infrastructure.esquema import migrar_aprobados
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE cases(k, estado, aprobacion_kam, confirmacion_cliente, apple_enviado, css_linea, cliente_enviado, compra_fg, "
               "finalizado, miami_desde, first_seen, option_jenny, source_status, propuesta)")
    filas = [(1, "En autorización", "Aprobada", "Pendiente", None), (2, "En autorización", "Pendiente", "Pendiente", None),
             (3, "Recibido", "Aprobada", "Aprobada", None), (4, "Aprobado", "Aprobada", "Aprobada", None),
             (5, "Compra enviada", "Aprobada", "Aprobada", "2026-12-23")]
    db.executemany("INSERT INTO cases(k, estado, aprobacion_kam, confirmacion_cliente, apple_enviado, first_seen, source_status, option_jenny) "
                   "VALUES(?,?,?,?,?,'2026-12-10','abierto','FG')", filas)
    db.execute("UPDATE cases SET option_jenny='Miami' WHERE k=3")
    for _ in range(2):
        migrar_aprobados(db.execute)
    assert [r[0] for r in db.execute("SELECT estado FROM cases ORDER BY k")] == [
        "Aprobado por ACM", "En autorización", "Recibido", "Por montar en ALAC", "Esperando GSX"]
    assert db.execute("SELECT compra_fg FROM cases WHERE k=5").fetchone()[0] == "Compra enviada"
    assert [r[0] for r in db.execute("SELECT k FROM cases WHERE miami_desde='2026-12-10'")] == [3]
