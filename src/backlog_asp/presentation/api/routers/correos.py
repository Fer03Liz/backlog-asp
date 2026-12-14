"""Correos diarios a las tiendas y correo de cada tienda."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ....application import administracion, contexto, correos, correos_apple, correos_guardados, reemplazos
from ....infrastructure import correo_smtp
from ..dependencias import CORREOS, get_db

router = APIRouter()


def _descarga(tipo: str, data: bytes, nombre: str) -> Response:
    """Los correos con tabla (ACM y Apple) bajan como página .html; el de logística, que es solo texto, como borrador .eml."""
    if tipo == "logistica":
        return Response(data, media_type="message/rfc822", headers={"Content-Disposition": f'attachment; filename="{nombre}.eml"'})
    return Response(correos_apple.pagina(data), media_type="text/html; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}.html"'})


@router.get("/api/emails")
def emails(user=Depends(CORREOS), conn=Depends(get_db)):
    ctx = contexto.Context(conn)
    return {"fecha": ctx.today.isoformat(), "grupos": correos.email_groups(conn, ctx, correos.signature(conn, user))}


@router.get("/api/emails-internos")
def internal_emails(user=Depends(CORREOS), conn=Depends(get_db)):
    """Correos pendientes para la ACM (aprobar reemplazos) y para el jefe de logística (reservar en IWM)."""
    ctx = contexto.Context(conn)
    grupos = reemplazos.correos_internos(conn, ctx, correos.signature(conn, user))
    return {k: g if k in ("sin_sku", "no_listos") else {c: v for c, v in g.items() if not c.startswith("_") and c != "html"}
            for k, g in grupos.items()}


@router.get("/api/emails-guardados")
def saved_emails(user=Depends(CORREOS), conn=Depends(get_db)):
    return correos_guardados.listar(conn)


@router.get("/api/emails-guardados/{cid}/descargar")
def saved_email_download(cid: int, user=Depends(CORREOS), conn=Depends(get_db)):
    tipo, data = correos_guardados.archivo(conn, cid)
    return _descarga(tipo, data, f"correo_{tipo}_{cid}")


@router.delete("/api/emails-guardados/{cid}")
def saved_email_delete(cid: int, user=Depends(CORREOS), conn=Depends(get_db)):
    correos_guardados.borrar(conn, user, cid)
    conn.commit()
    return {"ok": True}


@router.post("/api/emails-internos/{tipo}")
def internal_email_register(tipo: str, user=Depends(CORREOS), conn=Depends(get_db)):
    if tipo not in ("acm", "logistica"):
        raise HTTPException(404, "Tipo de correo no válido.")
    ctx = contexto.Context(conn)
    grupo = reemplazos.correos_internos(conn, ctx, correos.signature(conn, user)).get(tipo)
    if not grupo:
        raise HTTPException(404, "No hay nada pendiente por enviar.")
    adjuntos = [(grupo["adjunto_nombre"], correos_apple.adjunto_acm(grupo, ctx.currency), correos_apple.XLSX)] if tipo == "acm" else []
    data = correos_apple.eml(grupo, adjuntos) if tipo == "acm" else reemplazos.eml(grupo)
    reemplazos.marcar_enviado(conn, user, tipo, grupo)
    if tipo == "acm":
        correos_guardados.guardar(conn, user, tipo, grupo, data)
    conn.commit()
    return _descarga(tipo, data, f"correo_{tipo}")


@router.get("/api/emails-apple")
def apple_emails(user=Depends(CORREOS), conn=Depends(get_db)):
    """Reemplazos aprobados listos para el correo al equipo de soporte de Apple (alac_upgrades)."""
    ctx = contexto.Context(conn)
    return {"correos": correos_apple.pendientes_apple(conn, ctx, correos.signature(conn, user)),
            "para": ctx.settings.get("apple_soporte_email"), "cc": ctx.settings.get("apple_soporte_cc")}


@router.post("/api/emails-apple/{key}")
def apple_email_register(key: str, user=Depends(CORREOS), conn=Depends(get_db)):
    """Descarga el borrador para Apple y deja el caso como enviado (no vuelve a salir en la lista)."""
    ctx = contexto.Context(conn)
    grupo = correos_apple.preparar_envio(conn, ctx, user, key, correos.signature(conn, user))
    conn.commit()
    nombre = "".join(ch for ch in grupo["notificacion"] if ch.isalnum() or ch in "-_")
    return _descarga("apple", correos_apple.eml(grupo), f"apple_{nombre}")


class EdicionIn(BaseModel):
    """Lo que el usuario cambió en pantalla; lo que llega vacío (None) se deja como lo generó el sistema."""
    para: str | None = Field(None, max_length=2000)
    cc: str | None = Field(None, max_length=2000)
    asunto: str | None = Field(None, max_length=300)
    cuerpo: str | None = Field(None, max_length=correos.MAX_CUERPO)


class EmailIn(EdicionIn):
    formato: str = "texto"   # texto | eml


def _grupo(conn, user, ship_to: str, body: EdicionIn) -> dict:
    ctx = contexto.Context(conn)
    group = next((g for g in correos.email_groups(conn, ctx, correos.signature(conn, user)) if g["ship_to"] == ship_to), None)
    if not group:
        raise HTTPException(404, "No hay casos para esa tienda.")
    return correos.editar(conn, group, body.para, body.cc, body.asunto, body.cuerpo)


@router.post("/api/emails/{ship_to}/enviar")
def email_send(ship_to: str, body: EdicionIn, user=Depends(CORREOS), conn=Depends(get_db)):
    """Envía el correo de la tienda por SMTP (con lo editado) y lo registra igual que un borrador descargado."""
    group = _grupo(conn, user, ship_to, body)
    if not group["email"]:
        raise HTTPException(422, "El correo no tiene destinatario (Para).")
    resultado = correo_smtp.enviar(correos.mensaje(group, correo_smtp.remitente()))   # si falla, no se registra nada
    correos.registrar(conn, user, group, "smtp")
    conn.commit()
    return {"ok": True, "para": group["email"], "cc": group["cc"], **resultado}


@router.post("/api/emails/{ship_to}")
def email_register(ship_to: str, body: EmailIn, user=Depends(CORREOS), conn=Depends(get_db)):
    group = _grupo(conn, user, ship_to, body)
    correos.registrar(conn, user, group, body.formato)
    conn.commit()
    if body.formato != "eml":
        return {"ok": True}
    return Response(correos.eml(group), media_type="message/rfc822",
                    headers={"Content-Disposition": f'attachment; filename="{correos.eml_name(group)}"'})


@router.post("/api/emails-lote")
def email_batch(user=Depends(CORREOS), conn=Depends(get_db)):
    """Todos los correos del día en un .zip (solo tiendas con correo registrado)."""
    ctx = contexto.Context(conn)
    groups = [g for g in correos.email_groups(conn, ctx, correos.signature(conn, user)) if g["email"]]
    if not groups:
        raise HTTPException(404, "Ninguna tienda con casos tiene correo registrado.")
    data = correos.zip_del_dia(conn, user, groups)
    conn.commit()
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="correos_{ctx.today.isoformat()}.zip"'})


class ShipToIn(BaseModel):
    email: str | None = Field(None, max_length=320)
    city: str | None = Field(None, max_length=80)


@router.put("/api/shipto/{ship_to}")
def update_shipto(ship_to: str, body: ShipToIn, user=Depends(CORREOS), conn=Depends(get_db)):
    administracion.guardar_tienda(conn, user, ship_to, body.email, body.city)
    conn.commit()
    return {"ok": True}
