"""Reportes del SOW: catálogo, vista previa y descarga en Excel."""
from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ....application import contexto, reporte_ingram, reportes
from ..dependencias import EDITORS, REPORTES, date_or_none, get_db

router = APIRouter()


@router.get("/api/reportes")
def report_list(user=Depends(REPORTES), conn=Depends(get_db)):
    return reportes.catalogo(contexto.Context(conn))


@router.get("/api/reportes/{rid}")
def report_preview(rid: str, desde: str | None = None, hasta: str | None = None,
                   user=Depends(REPORTES), conn=Depends(get_db)):
    return reportes.vista_previa(conn, rid, date_or_none(desde, "desde"), date_or_none(hasta, "hasta"))


@router.get("/api/reportes/{rid}/excel")
def report_excel(rid: str, desde: str | None = None, hasta: str | None = None,
                 user=Depends(REPORTES), conn=Depends(get_db)):
    data, nombre = reportes.descargar(conn, user, rid, date_or_none(desde, "desde"), date_or_none(hasta, "hasta"))
    conn.commit()
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


@router.get("/api/reportes/backlog/participacion")
def report_participacion(user=Depends(REPORTES), conn=Depends(get_db)):
    """Porcentaje de cada motivo del backlog abierto, en un Excel aparte (interno: el reporte a Apple no lo lleva)."""
    data, nombre = reportes.descargar_participacion(conn, user)
    conn.commit()
    return Response(data, media_type=reporte_ingram.XLSX, headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


class DescargaBacklogIn(BaseModel):
    keys: list[str] | None = Field(None, max_length=5000)      # sin keys: todo el backlog; con keys: solo esos casos


@router.post("/api/backlog-excel")
def backlog_excel(body: DescargaBacklogIn, user=Depends(EDITORS), conn=Depends(get_db)):
    """Daily Backlog en la plantilla de Apple: lo seleccionado en la pantalla de Casos o, sin selección, todo."""
    data, nombre = reporte_ingram.descargar(conn, user, contexto.Context(conn), body.keys)
    conn.commit()
    return Response(data, media_type=reporte_ingram.XLSX, headers={"Content-Disposition": f'attachment; filename="{nombre}"'})
