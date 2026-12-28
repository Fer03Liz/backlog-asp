"""Casos, comentarios, guías y exportación."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ....application import a_miami, acceso, bloqueos, casos, contexto, finishgoods, gestion, reemplazos
from ..dependencias import ABASTECIMIENTO, EDITORS, INTERNOS, LOGISTICA, PRECIOS, current_user, date_or_none, get_db

router = APIRouter()


@router.get("/api/cases")
def list_cases(incluir_cerrados: int = 0, user=Depends(current_user), conn=Depends(get_db)):
    ctx = contexto.Context(conn)
    return {"hoy": ctx.today.isoformat(), "kgb_fecha": ctx.kgb_date,
            "casos": [acceso.sin_precios(c, user["role"]) for c in contexto.load_cases(conn, ctx, include_closed=bool(incluir_cerrados))]}


@router.get("/api/export/cases.csv")
def export_cases(user=Depends(PRECIOS), conn=Depends(get_db)):
    ctx = contexto.Context(conn)
    body = casos.exportar_csv(conn, user, ctx)
    conn.commit()
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="backlog_{ctx.today.isoformat()}.csv"'})


@router.get("/api/cases/{key}")
def case_detail(key: str, user=Depends(current_user), conn=Depends(get_db)):
    d = casos.detalle(conn, user, key)
    d["caso"] = acceso.sin_precios(d["caso"], user["role"])
    return d


class CaseUpdate(BaseModel):
    estado: str | None = None
    fecha_recepcion: str | None = None
    fecha_despacho: str | None = None
    novedad_despacho: str | None = Field(None, max_length=500)
    propuesta: str | None = None
    aprobacion_kam: str | None = None
    sku_reemplazo: str | None = Field(None, max_length=60)
    reemplazo_tipo: str | None = Field(None, max_length=40)
    confirmacion_cliente: str | None = None
    motivo: str | None = Field(None, max_length=60)
    dispatch_id: str | None = Field(None, max_length=40)
    cliente_enviado: str | None = None
    compra_fg: str | None = Field(None, max_length=30)
    css_linea: str | None = None
    pns: str | None = None
    sap_editado: str | None = None
    justificacion_subs: str | None = Field(None, max_length=500)
    eta_causa: str | None = Field(None, max_length=80)
    eta_detalle: str | None = Field(None, max_length=500)


@router.patch("/api/cases/{key}")
def update_case(key: str, body: CaseUpdate, user=Depends(EDITORS), conn=Depends(get_db)):
    n = gestion.cambiar_caso(conn, user, key, body.model_dump(exclude_unset=True))
    conn.commit()
    return {"ok": True, "cambios": n}


class FinalizarIn(BaseModel):
    keys: list[str]
    fecha: str | None = None


@router.post("/api/finalizar")
def finish_cases(body: FinalizarIn, user=Depends(EDITORS), conn=Depends(get_db)):
    """La pieza ya salió: cierra uno o varios casos."""
    if user["role"] not in acceso.FINALIZAN:
        raise HTTPException(403, "Solo atención al cliente, un supervisor o un administrador finaliza casos.")
    r = gestion.finalizar(conn, user, body.keys, body.fecha)
    conn.commit()
    return r


@router.post("/api/cases/{key}/reabrir")
def reopen_case(key: str, user=Depends(EDITORS), conn=Depends(get_db)):
    if user["role"] not in acceso.APROBADORES:
        raise HTTPException(403, "Solo un supervisor o un administrador reabre un caso.")
    gestion.reabrir(conn, user, key)
    conn.commit()
    return {"ok": True}


@router.get("/api/cases/{key}/sugerencias")
def case_suggestions(key: str, sku: str | None = None, user=Depends(ABASTECIMIENTO), conn=Depends(get_db)):
    return reemplazos.sugerencias(conn, contexto.Context(conn), key, sku)


@router.get("/api/cases/{key}/finishgoods")
def case_finished_goods(key: str, user=Depends(PRECIOS), conn=Depends(get_db)):
    """VPN de Finished Good que se parecen al equipo del cliente, para cotizar."""
    return finishgoods.sugerir_para_caso(conn, contexto.Context(conn), key)


class ReservaIn(BaseModel):
    sku: str = Field(..., max_length=60)


@router.post("/api/cases/{key}/reserva")
def reserve_part(key: str, body: ReservaIn, user=Depends(EDITORS), conn=Depends(get_db)):
    """Aparta una unidad del inventario propio para este caso; el jefe de logística la reserva en IWM."""
    reemplazos.reservar(conn, user, key, body.sku)
    conn.commit()
    return {"ok": True}


@router.post("/api/cases/{key}/reserva-iwm")
def confirm_iwm(key: str, user=Depends(LOGISTICA), conn=Depends(get_db)):
    """Logística confirma que reservó la pieza en IWM."""
    reemplazos.confirmar_iwm(conn, user, key)
    conn.commit()
    return {"ok": True}


@router.get("/api/reservas")
def reservations(user=Depends(LOGISTICA), conn=Depends(get_db)):
    return reemplazos.panel_reservas(conn, contexto.Context(conn))


@router.post("/api/cases/{key}/iwm-liberada")
def released_iwm(key: str, user=Depends(LOGISTICA), conn=Depends(get_db)):
    reemplazos.confirmar_liberada_iwm(conn, user, key)
    conn.commit()
    return {"ok": True}


@router.delete("/api/cases/{key}/reserva")
def release_part(key: str, user=Depends(EDITORS), conn=Depends(get_db)):
    reemplazos.liberar_reserva(conn, user, key)
    conn.commit()
    return {"ok": True}


@router.post("/api/cases/{key}/abrir")
def open_case(key: str, user=Depends(EDITORS), conn=Depends(get_db)):
    """Toma el caso mientras se ve en pantalla (se repite cada ~40 s)."""
    r = bloqueos.abrir(conn, user, key)
    conn.commit()
    return r


@router.post("/api/cases/{key}/tomar")
def take_case(key: str, user=Depends(EDITORS), conn=Depends(get_db)):
    """Quien lo pide queda como responsable del caso y recibe sus avisos."""
    gestion.tomar(conn, user, key)
    conn.commit()
    return {"ok": True}


@router.get("/api/a-miami")
def sent_to_miami(user=Depends(EDITORS), conn=Depends(get_db)):
    return a_miami.listar(conn)


class NotaIn(BaseModel):
    nota_venta: str | None = Field(None, max_length=40)


@router.put("/api/a-miami/{key}/nota")
def sales_order(key: str, body: NotaIn, user=Depends(EDITORS), conn=Depends(get_db)):
    a_miami.guardar_nota(conn, user, key, body.nota_venta)
    conn.commit()
    return {"ok": True}


class CancelarIn(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=2000)
    cancelada: bool = True


@router.post("/api/a-miami/cancelar")
def cancel_sales_orders(body: CancelarIn, user=Depends(EDITORS), conn=Depends(get_db)):
    n = a_miami.cancelar(conn, user, body.keys, body.cancelada)
    conn.commit()
    return {"ok": True, "casos": n}


class LiberarIn(BaseModel):
    forzar: bool = False


@router.post("/api/cases/{key}/liberar")
def release_case(key: str, body: LiberarIn, user=Depends(EDITORS), conn=Depends(get_db)):
    if body.forzar and user["role"] not in acceso.APROBADORES:
        raise HTTPException(403, "Solo un supervisor o un administrador libera un caso de otra persona.")
    bloqueos.liberar(conn, user, key, body.forzar)
    conn.commit()
    return {"ok": True}


class CommentIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    visibilidad: str = "interno"     # sin uso externo: la ACM ya no entra a la app


@router.post("/api/cases/{key}/comments")
def add_comment(key: str, body: CommentIn, user=Depends(INTERNOS), conn=Depends(get_db)):
    casos.comentar(conn, user, key, body.text, body.visibilidad)
    conn.commit()
    return {"ok": True}


@router.get("/api/guides")
def guides(user=Depends(ABASTECIMIENTO), conn=Depends(get_db)):
    return casos.guias(conn)


class ArrivalIn(BaseModel):
    fecha: str


@router.post("/api/guides/{tracking}/arrival")
def guide_arrival(tracking: str, body: ArrivalIn, user=Depends(EDITORS), conn=Depends(get_db)):
    fecha = date_or_none(body.fecha, "fecha")
    if not fecha:
        raise HTTPException(422, "Indique la fecha de llegada.")
    r = casos.llegada_guia(conn, user, tracking, fecha)
    conn.commit()
    return {"ok": True, **r}
