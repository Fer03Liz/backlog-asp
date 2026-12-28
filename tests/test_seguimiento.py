"""Seguimiento (27-dic): pasos de la aprobación, avisos de quien empezó el caso, salida del backlog y pestaña de Miami."""
import os
from datetime import date, timedelta

import pytest

from backlog_asp.application.notificaciones import pendientes
from backlog_asp.domain.calendario import Calendar
from backlog_asp.domain.errores import GestionError
from backlog_asp.domain.gestion import calcular
from test_aprobaciones import _caso
from test_flujo import _backlog, _usuario, _xlsx, app, database, entrar  # noqa: F401  (app es la fixture)

PLAZO = {"acm": 2, "cliente": 2, "gsx": 2}


def _aplicar(c, **cambios):
    return {**c, **{k: v["ahora"] for k, v in calcular(c, cambios).items()}}


def test_camino_completo():
    c, vistos = _caso(sku_reemplazo="661-1"), []
    for paso in ({"aprobacion_kam": "Aprobada"}, {"cliente_enviado": "2026-12-20"}, {"confirmacion_cliente": "Aprobada"},
                 {"estado": "Esperando GSX"}, {"css_linea": "2026-12-22"}, {"fecha_recepcion": "2026-12-22"}):
        c = _aplicar(c, **paso)
        vistos.append(c["estado"])
    assert vistos == ["Aprobado por ACM", "Por aprobar cliente", "Por montar en ALAC", "Esperando GSX", "Línea en GSX", "Recibido"]


def test_no_se_salta_pasos():
    with pytest.raises(GestionError):
        calcular(_caso(), {"estado": "Por montar en ALAC"})                       # falta la ACM
    with pytest.raises(GestionError, match="cliente"):
        calcular(_caso(aprobacion_kam="Aprobada", estado="Aprobado por ACM"), {"estado": "Esperando GSX"})


def test_avisos_segun_el_paso():
    hoy, cal = date(2026, 12, 23), Calendar([])                                    # miércoles
    tipos = lambda **x: [a[0] for a in pendientes(_caso(**x), hoy, cal, PLAZO)]
    aprobado = {"aprobacion_kam": "Aprobada"}
    listo = {**aprobado, "confirmacion_cliente": "Aprobada"}
    assert tipos(kam_enviado="2026-12-22") == [] and tipos(kam_enviado="2026-12-21") == ["acm"]
    assert tipos(**aprobado) == ["pregunta"]
    assert tipos(**aprobado, cliente_enviado="2026-12-22") == [] and tipos(**aprobado, cliente_enviado="2026-12-21") == ["cliente"]
    assert tipos(**listo) == ["alac"]
    assert tipos(**listo, apple_enviado="2026-12-22") == [] and tipos(**listo, apple_enviado="2026-12-21") == ["gsx"]
    assert tipos(**listo, apple_enviado="2026-12-18") == ["gsx"]                    # viernes a miércoles: 3 días hábiles
    assert tipos(**listo, apple_enviado="2026-12-18", css_linea="2026-12-22") == []
    assert tipos(aprobacion_kam="Rechazada") == ["rechazo"]
    assert tipos(**{**listo, "propuesta": "FG"}, compra_fg="Esperando compra") == ["alac", "compra"]
    assert tipos(estado="Nueva solución", solucion_anterior="Miami", kam_enviado=None) == ["solucion"]


@pytest.mark.skipif(os.environ.get("BACKLOG_DB_ENGINE") != "sqlite", reason="necesita la base de pruebas")
def test_salida_del_backlog_miami_y_avisos(app):  # noqa: F811
    c, H = entrar(app, "admin.test", "ClaveSegura2026")
    base = _backlog().head(6).copy()
    base["Key_Notif"] = [f"8800000{i}|01" for i in range(6)]
    base["Option"] = ["In Transit", "In Transit", "Miami", "WUR", "In Transit", "Miami"]
    k = list(base["Key_Notif"])
    otros = _backlog()                                    # el resto sigue llegando igual
    subir = lambda df, dia: c.post("/api/upload/backlog", files={"file": (f"backlog_{dia}.xlsx", _xlsx(Backlog=__import__("pandas").concat([otros, df])))}, headers=H)
    caso = lambda key: c.get(f"/api/cases/{key}").json()["caso"]
    assert subir(base, "2098_05_01").status_code == 200
    miami = c.get("/api/a-miami").json()
    assert {k[2], k[5]} <= {x["key_notif"] for x in miami["por_cancelar"]}

    # quien empieza el caso queda como responsable y recibe los avisos; los demás no
    ca, HA = entrar(app, _usuario("atencion", "Ana Seguimiento", "ClaveSegui2031"), "ClaveSegui2031")
    assert ca.patch(f"/api/cases/{k[3]}", json={"sku_reemplazo": "661-40001"}, headers=HA).status_code == 200
    assert ca.patch(f"/api/cases/{k[3]}", json={"aprobacion_kam": "Aprobada"}, headers=HA).status_code == 200
    assert caso(k[3])["responsable"] == "Ana Seguimiento" and caso(k[3])["estado"] == "Aprobado por ACM"
    mios = lambda cli: {(x["key"], x["tipo"]) for x in cli.get("/api/avisos").json()["seguimiento"]}
    assert (k[3], "pregunta") in mios(ca) and (k[3], "pregunta") not in mios(c)
    # descargar la pregunta deja el caso esperando al cliente
    g = next(x for x in ca.get("/api/recordatorios").json() if x["tipo"] == "pregunta" and k[3] in {y["key"] for y in x["casos"]})
    assert ca.post("/api/recordatorios", json={"tipo": "pregunta", "cuenta": g["cuenta"]}, headers=HA).status_code == 200
    assert caso(k[3])["estado"] == "Por aprobar cliente" and (k[3], "pregunta") not in mios(ca)
    assert c.post(f"/api/cases/{k[3]}/tomar", headers=H).status_code in (200, 423)

    # se cancela la nota de k[2]; al día siguiente k[0] ya no llega, k[1] pasa a Miami, k[2] deja de serlo y k[5] sale siendo de Miami
    assert c.put(f"/api/a-miami/{k[2]}/nota", json={"nota_venta": "0012345"}, headers=H).status_code == 200
    assert c.post("/api/a-miami/cancelar", json={"keys": [k[2]]}, headers=H).json()["casos"] == 1
    sig = base[~base["Key_Notif"].isin([k[0], k[5]])].copy()
    sig.loc[sig["Key_Notif"] == k[1], "Option"] = "Miami"
    sig.loc[sig["Key_Notif"] == k[2], "Option"] = "OH"
    r = subir(sig, "2098_05_02").json()["resultado"]
    assert r["despachadas"] == 2 and r["nueva_solucion"] == 2 and r["a_miami"] == 1
    assert caso(k[0])["estado"] == "Despachado" and "Sistema" in caso(k[0])["finalizado_por"]
    assert caso(k[5])["estado"] == "Despachado" and "Miami" in caso(k[5])["finalizado_por"]
    assert caso(k[1])["estado"] == "Nueva solución" and caso(k[1])["solucion_anterior"] == "In Transit"
    miami = c.get("/api/a-miami").json()
    assert {k[1], k[5]} <= {x["key_notif"] for x in miami["por_cancelar"]}            # k[5] sigue por cancelar aunque ya salió
    assert [x["key_notif"] for x in miami["volver_a_crear"]] == [k[2]]
    assert (k[1], "solucion") in mios(ca)                                              # sin responsable: supervisor y atención
    assert c.patch(f"/api/cases/{k[1]}", json={"estado": "En gestión"}, headers=H).status_code == 200
    assert caso(k[1])["estado"] == "En gestión"

    # vuelve a aparecer: se reabre
    subir(base[base["Key_Notif"] != k[5]].assign(Option=lambda d: d["Option"]), "2098_05_03")
    assert caso(k[0])["estado"] == "En gestión" and not caso(k[0])["finalizado"]
