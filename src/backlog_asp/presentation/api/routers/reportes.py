"""Reportes del SOW: catálogo, vista previa y descarga en Excel."""
from fastapi import APIRouter, Depends
from fastapi.responses import Response

from ....application import contexto, reportes
from ..dependencias import current_user, date_or_none, get_db

router = APIRouter()


@router.get("/api/reportes")
def report_list(user=Depends(current_user), conn=Depends(get_db)):
    return reportes.catalogo(contexto.Context(conn))


@router.get("/api/reportes/{rid}")
def report_preview(rid: str, desde: str | None = None, hasta: str | None = None,
                   user=Depends(current_user), conn=Depends(get_db)):
    return reportes.vista_previa(conn, rid, date_or_none(desde, "desde"), date_or_none(hasta, "hasta"))


@router.get("/api/reportes/{rid}/excel")
def report_excel(rid: str, desde: str | None = None, hasta: str | None = None,
                 user=Depends(current_user), conn=Depends(get_db)):
    data, nombre = reportes.descargar(conn, user, rid, date_or_none(desde, "desde"), date_or_none(hasta, "hasta"))
    conn.commit()
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"'})
