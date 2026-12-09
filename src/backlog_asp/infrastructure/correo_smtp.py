"""Envío de correos por SMTP (relay de Ingram). La configuración sale del .env (SMTP_HOST, SMTP_PORT, LOGIN_USER,
LOGIN_PASSWORD, FROM_EMAIL); nunca se escribe en el código ni en la bitácora.

- Si el servidor ofrece STARTTLS, la conexión se cifra antes de iniciar sesión (la clave no viaja en claro).
- Solo inicia sesión si el servidor anuncia AUTH: un relay interno en el puerto 25 suele no pedirla.
- Modo pruebas (BACKLOG_DB_ENGINE=sqlite): no se conecta a nada; guarda el .eml en una carpeta "enviados" junto a la base
  de pruebas, para revisarlo.
"""
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage

from .. import config
from ..domain.errores import ErrorNegocio


class EnvioError(ErrorNegocio):
    """El servidor de correo no aceptó el mensaje"""


def disponible() -> bool:
    return config.DB_ENGINE == "sqlite" or bool(config.SMTP_HOST and config.SMTP_FROM)


def remitente() -> str:
    return config.SMTP_FROM 


def _guardar_prueba(msg: EmailMessage) -> str:
    from . import sqlite_pruebas
    carpeta = sqlite_pruebas.ruta_base().parent / "enviados"
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"correo_{datetime.now():%Y%m%d_%H%M%S_%f}.eml"
    ruta.write_bytes(bytes(msg))
    return str(ruta)


def enviar(msg: EmailMessage) -> dict:
    """Envía el mensaje (From ya puesto). Devuelve {"modo": "smtp"|"pruebas", ...}; si falla, lanza EnvioError."""
    if config.DB_ENGINE == "sqlite":
        return {"modo": "pruebas", "archivo": _guardar_prueba(msg)}
    if not disponible():
        raise EnvioError("El envío de correos no está configurado en el servidor (SMTP_HOST y FROM_EMAIL en el .env).", 503)
    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=config.SMTP_TIMEOUT) as s:
            s.ehlo()
            if s.has_extn("starttls"):
                s.starttls(context=ssl.create_default_context())
                s.ehlo()
            if config.SMTP_USER and config.SMTP_PASSWORD and s.has_extn("auth"):
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            rechazados = s.send_message(msg)
    except smtplib.SMTPRecipientsRefused as exc:
        raise EnvioError(f"El servidor de correo rechazó todos los destinatarios: {', '.join(exc.recipients)}.", 502) from None
    except smtplib.SMTPAuthenticationError:
        raise EnvioError("El servidor de correo rechazó el usuario o la clave (LOGIN_USER / LOGIN_PASSWORD).", 502) from None
    except (smtplib.SMTPException, OSError) as exc:
        raise EnvioError(f"No se pudo enviar el correo ({type(exc).__name__}: {exc}). No se registró como enviado.", 502) from None
    return {"modo": "smtp", "rechazados": sorted(rechazados or {})}
