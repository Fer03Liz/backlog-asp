"""Carga de archivos, historial de cargas y plantillas."""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from .... import config
from ....application import abastecimiento, acceso, administracion, calculado, cargas, cargas_reporte, ceva, deshacer_carga, finishgoods, inventario, motivos, reemplazos, tiendas
from ..dependencias import ABASTECIMIENTO, INTERNOS, date_or_none, get_db

router = APIRouter()

CARGADORES = {
    "backlog": lambda conn, data, name, fecha, user: cargas.load_backlog(conn, data, name, fecha, user),
    "kgb": lambda conn, data, name, fecha, user: abastecimiento.load_kgb(conn, data, name, fecha, user),
    "openorders": lambda conn, data, name, fecha, user: abastecimiento.load_open_orders(conn, data, name, fecha, user),
    "inventario": lambda conn, data, name, fecha, user: inventario.load_inventario(conn, data, name, fecha, user),
    "ceva": lambda conn, data, name, fecha, user: ceva.load_ceva(conn, data, name, fecha, user),
    "precios": lambda conn, data, name, fecha, user: cargas.load_prices(conn, data, name, user),
    "preciosfg": lambda conn, data, name, fecha, user: finishgoods.load_precios_fg(conn, data, name, user),
    "sustitutos": lambda conn, data, name, fecha, user: cargas.load_sustitutos(conn, data, name, user),
    "shipto": lambda conn, data, name, fecha, user: cargas.load_shipto(conn, data, name, user),
    "tsl": lambda conn, data, name, fecha, user: cargas.load_tsl(conn, data, name, user),
    "zros": lambda conn, data, name, fecha, user: cargas_reporte.load_zros(conn, data, name, fecha, user),
    "reporteapple": lambda conn, data, name, fecha, user: cargas_reporte.load_reporte(conn, data, name, fecha, user),
    "seguimiento": lambda conn, data, name, fecha, user: cargas_reporte.load_seguimiento(conn, data, name, fecha, user),
    "abcno": lambda conn, data, name, fecha, user: cargas.load_abcno(conn, data, name, user),
}


def _cargar(conn, kind, data, name, fecha, user) -> dict:
    """Toda la carga en una transacción: si algo falla, la base queda como estaba."""
    result = CARGADORES[kind](conn, data, name, fecha, user)
    if kind in ("backlog", "shipto"):
        result["tiendas_asociadas"] = tiendas.asociar_automatico(conn, user)
    if kind in ("inventario", "backlog"):      # llegó inventario o cambió el backlog: reservar lo que quedó pendiente
        reservas = reemplazos.sincronizar_reservas(conn, user)
        result["reservas"] = {k: len(v) for k, v in reservas.items()}
    if kind in ("backlog", "inventario", "openorders", "kgb", "tsl", "abcno"):
        if puestos := motivos.clasificar(conn, user):           # motivo automático de los casos que acaban de entrar
            result["motivos"] = puestos
    conn.commit()
    calculado.programar()                  # Power BI lee `caso_calculado`: se actualiza poco después de cada carga
    return result


@router.post("/api/upload/{kind}")
async def upload(kind: str, file: UploadFile = File(...), fecha: str | None = Form(None),
                 user=Depends(INTERNOS), conn=Depends(get_db)):
    if kind not in CARGADORES:
        raise HTTPException(404, "Tipo de archivo no reconocido.")
    if not acceso.puede_cargar(user["role"], kind):
        raise HTTPException(403, "Su rol no carga este archivo.")
    name = (file.filename or "archivo").replace("\\", "/").split("/")[-1][:200]
    if not name.lower().endswith((".xlsx", ".xlsm", ".csv")):
        raise HTTPException(400, "Formato no admitido. Use .xlsx o .csv.")
    data = await file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "El archivo supera el tamaño máximo permitido (25 MB).")
    fecha = date_or_none(fecha, "fecha")
    try:
        result = await run_in_threadpool(_cargar, conn, kind, data, name, fecha, user)
    except Exception:
        conn.rollback()
        raise
    return {"ok": True, "resultado": result}


def _exigir_aprobador(user):
    if user["role"] not in acceso.APROBADORES:
        raise HTTPException(403, "Solo un supervisor o un administrador deshace una carga.")


@router.get("/api/loads/backlog/deshacer")
def deshacer_previa(user=Depends(INTERNOS), conn=Depends(get_db)):
    _exigir_aprobador(user)
    return deshacer_carga.vista_previa(conn)


@router.post("/api/loads/backlog/deshacer/{carga_id}")
def deshacer(carga_id: int, user=Depends(INTERNOS), conn=Depends(get_db)):
    _exigir_aprobador(user)
    try:
        result = deshacer_carga.deshacer(conn, user, carga_id)
        reemplazos.sincronizar_reservas(conn, user)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    calculado.programar()
    return {"ok": True, "resultado": result}


@router.get("/api/loads")
def loads(user=Depends(ABASTECIMIENTO), conn=Depends(get_db)):
    return administracion.cargas(conn)


TEMPLATES = {
    "precios": ["Part", "Precio de inventario", "Precio de intercambio"],
    "shipto": ["shipto", "shipto_name", "city", "Service manager", "Coordinador"],
    "inventario": ["Parte", "Cantidad", "Bodega", "Descripción"],
}


@router.get("/api/templates/{kind}")
def template(kind: str, user=Depends(ABASTECIMIENTO)):
    if kind not in TEMPLATES:
        raise HTTPException(404, "Plantilla no encontrada.")
    return Response("﻿" + ",".join(TEMPLATES[kind]) + "\n", media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="plantilla_{kind}.csv"'})
