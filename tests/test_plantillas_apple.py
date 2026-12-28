"""Reconocimiento de la plantilla de Apple: like for like, iPhone Duo y asunto de la solicitud a la ACM."""
from types import SimpleNamespace

import pytest

from backlog_asp.application.correos_apple import DISTINTO, IGUAL, _que_se_aprueba, copia, tipo_fg
from backlog_asp.application.reembolsos import es_duo


@pytest.mark.parametrize("equipo, sku, esperado", [
    ("IPHONE 18 PRO MAX,ROW,256GB,BUR", "iPhone 18 Pro Max 256GB Burgundy", IGUAL),
    ("IPHONE 18 PRO MAX,ROW,256GB,BUR", "IPHONE 18 PRO MAX,NAUS,256GB,BUR", IGUAL),
    ("IPHONE 18 PRO MAX,ROW,256GB,BUR", "iPhone 18 Pro Max 256GB Black", DISTINTO),
    ("IPHONE 18 PRO MAX,ROW,256GB,BUR", "iPhone 18 Pro Max 512GB Burgundy", DISTINTO),
    ("IPHONE 18 PRO MAX,ROW,256GB", "iPhone 18 Pro Max 256GB Burgundy", None),       # sin color: decide la persona
    ("Parte sin equipo", "iPhone 18 Pro Max 256GB Burgundy", None),
])
def test_like_for_like(equipo, sku, esperado):
    ctx = SimpleNamespace(descripcion=lambda parte: sku)
    assert tipo_fg(ctx, {"sku_reemplazo": "MJXQ4LZ/A", "assembly": "LZ661-64260", "product_description": equipo}) == esperado


def test_reconoce_duo():
    assert es_duo({"product_description": "IPHONE DUO,ROW,256GB,SWHT"}) and es_duo({"description": "Display, iPhone Duo"})
    assert es_duo({"material_desc": "SVC,V68,ROW"})
    assert not es_duo({"product_description": "IPHONE 16,ROW,128GB,UMRN", "description": "Dual camera"}) and not es_duo({})


def test_asunto_y_copias():
    wur, fg = {"aprobacion_cliente": "WUR"}, {"aprobacion_cliente": "FG"}
    color = {"aprobacion_cliente": "Upgrade", "reemplazo_tipo": "Cambio de color"}
    assert _que_se_aprueba([wur, wur]) == "WUR" and _que_se_aprueba([color]) == "CAMBIO DE COLOR" and _que_se_aprueba([wur, fg]) == "REEMPLAZOS"
    assert copia("a@x.com; b@x.com", "B@x.com, c@x.com", None) == "a@x.com; b@x.com; c@x.com"
