"""Contactos de correo de las tiendas."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ....application import contactos
from ..dependencias import CORREOS, INTERNOS, get_db

router = APIRouter()


@router.get("/api/contactos")
def listar(user=Depends(INTERNOS), conn=Depends(get_db)):
    return contactos.listar(conn)


class ContactoIn(BaseModel):
    ship_to: str = Field(max_length=100)
    email: str = Field(max_length=254)
    tipo: str = "Para"
    nombre: str | None = Field(None, max_length=120)
    cargo: str | None = Field(None, max_length=120)


@router.post("/api/contactos")
def crear(body: ContactoIn, user=Depends(CORREOS), conn=Depends(get_db)):
    cid = contactos.crear(conn, user, body.ship_to, body.email, body.tipo, body.nombre, body.cargo)
    conn.commit()
    return {"ok": True, "id": cid}


class ContactoUpdate(BaseModel):
    email: str | None = Field(None, max_length=254)
    tipo: str | None = None
    nombre: str | None = Field(None, max_length=120)
    cargo: str | None = Field(None, max_length=120)
    activo: bool | None = None


@router.patch("/api/contactos/{cid}")
def actualizar(cid: int, body: ContactoUpdate, user=Depends(CORREOS), conn=Depends(get_db)):
    contactos.actualizar(conn, user, cid, body.model_dump(exclude_unset=True))
    conn.commit()
    return {"ok": True}


@router.delete("/api/contactos/{cid}")
def eliminar(cid: int, user=Depends(CORREOS), conn=Depends(get_db)):
    contactos.eliminar(conn, user, cid)
    conn.commit()
    return {"ok": True}
