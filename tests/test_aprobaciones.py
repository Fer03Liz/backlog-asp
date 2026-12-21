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
