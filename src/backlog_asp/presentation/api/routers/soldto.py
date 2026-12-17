"""Soldto (cliente de Ingram con su SAP ID) de cada tienda."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ....application import soldto
from ..dependencias import ADMINS, CORREOS, get_db

router = APIRouter()


@router.get("/api/soldto")
def soldto_panel(user=Depends(CORREOS), conn=Depends(get_db)):
    return soldto.panel(conn)


class SoldtoIn(BaseModel):
    nombre: str = Field(min_length=1, max_length=200)
    sap_id: str | None = Field(None, max_length=60)
    claves: str | None = Field(None, max_length=300)
    sin_casos: bool = False


@router.put("/api/soldto/{numero}")
def soldto_guardar(numero: int, body: SoldtoIn, user=Depends(ADMINS), conn=Depends(get_db)):
    try:
        soldto.guardar(conn, user, numero, body.nombre, body.sap_id, body.claves, body.sin_casos)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    conn.commit()
    return {"ok": True}


class AsignarIn(BaseModel):
    ship_to: str = Field(max_length=40)
    soldto: int


@router.post("/api/soldto/asignar")
def soldto_asignar(body: AsignarIn, user=Depends(CORREOS), conn=Depends(get_db)):
    try:
        soldto.asignar(conn, user, body.ship_to, body.soldto)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    conn.commit()
    return {"ok": True}


@router.delete("/api/soldto/asignar/{ship_to}")
def soldto_quitar(ship_to: str, user=Depends(CORREOS), conn=Depends(get_db)):
    soldto.quitar(conn, user, ship_to)
    conn.commit()
    return {"ok": True}
