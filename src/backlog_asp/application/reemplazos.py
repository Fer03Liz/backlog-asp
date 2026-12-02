"""Reemplazos (solo WUR, Upgrade y FG): sugerencias de solución, reserva de la pieza y correos internos.

Flujo: la persona elige la pieza en «Soluciones» -> el caso queda en autorización con la ACM -> el correo a la ACM
pide la aprobación -> si es Upgrade, la tienda confirma con su cliente -> la pieza se reserva para que nadie más
la use y el jefe de logística la reserva en IWM -> cuando llega (guía en KGB) la tienda ve «En espera de arribo».

La reserva es automática: al proponer el reemplazo (WUR, Upgrade o FG) con su SKU, el tablero aparta una unidad libre del
inventario propio sin esperar la aprobación. Si no hay unidades libres, la reserva queda pendiente (alerta) y se aplica
sola cuando llegue inventario. Se libera sola si el reemplazo se rechaza, se cambia de solución o de SKU.
"""
from datetime import timedelta
from email.message import EmailMessage

from ..domain.calendario import fmt, today as ctx_hoy
from ..domain.errores import GestionError
from ..domain.partes import APRUEBA_CLIENTE, norm_part
from . import bloqueos, contexto
from .auditoria import audit, now_iso
from .correos import _lista


def _caso(conn, ctx, key):
    c = next((c for c in contexto.load_cases(conn, ctx) if c["key_notif"] == key), None)
    if not c:
        raise GestionError("Caso no encontrado o ya cerrado.", 404)
    return c


def _candidatas(ctx, c, extra=None) -> list:
    """Pieza original, sustituto oficial y sustitutos de los comentarios (sin repetir)."""
    vistas, out = set(), []

    def add(parte, origen):
        n = norm_part(parte)
        if parte and n and n not in vistas:
            vistas.add(n)
            out.append((str(parte).strip().upper(), n, origen))
    add(c.get("assembly"), "Pieza original")
    for s in c.get("sustitutos_oficiales") or []:
        add(s, "Sustituto oficial")
    for x in c.get("subs_clasif") or []:
        add(x["parte"], "Sustituto en comentarios" if x["tipo"] == "sustituto" else "Reemplazo en comentarios")
    add(c.get("sku_reemplazo"), "SKU elegido")
    add(c.get("reserva_sku"), "SKU reservado")
    add(extra, "SKU consultado")
    return out


def sugerencias(conn, ctx, key: str, extra: str = None) -> dict:
    """Disponibilidad de la pieza y de sus sustitutos: inventario propio libre y lo que viene en tránsito."""
    c = _caso(conn, ctx, key)
    reservadas = {}
    for r in conn.execute("SELECT key_notif, reserva_sku FROM cases WHERE reserva_sku IS NOT NULL AND source_status='abierto'"):
        reservadas.setdefault(norm_part(r["reserva_sku"]), []).append(r["key_notif"])
    filas = []
    for parte, n, origen in _candidatas(ctx, c, extra):
        en_mano = int(ctx.inv_por_parte.get(n, 0))
        libres = max(0, en_mano - len([k for k in reservadas.get(n, []) if k != key]))   # el reparto automático cede ante una reserva
        transito = ctx.kgb_by_part.get(n)
        desc = (ctx.parts_norm.get(n) or {}).get("description")
        if not desc:
            r = conn.execute("SELECT descripcion FROM inventario WHERE part_norm=?", (n,)).fetchone()
            desc = r["descripcion"] if r else None
        mia = key in reservadas.get(n, [])
        filas.append({
            "parte": parte, "origen": origen, "descripcion": desc, "en_mano": en_mano, "libres": libres,
            "reservada_aqui": mia, "reservada_otros": len([k for k in reservadas.get(n, []) if k != key]),
            "transito_qty": int(transito["qty"]) if transito else 0, "transito_edd": transito["edd"] if transito else None,
            "guias": sorted(transito["guides"])[:5] if transito else [], "open_order": ctx.oo_llegada.get(n),
            "disponibilidad": ("En inventario" if libres else "En tránsito" if transito and transito["qty"] > 0
                               else "Open Orders" if ctx.oo_llegada.get(n) else "Sin disponibilidad"),
        })
    rank = {"En inventario": 0, "En tránsito": 1, "Open Orders": 2, "Sin disponibilidad": 3}
    filas.sort(key=lambda f: (rank[f["disponibilidad"]], f["origen"] != "Pieza original"))
    return {"key": key, "inventario_fecha": ctx.inv_fecha, "kgb_fecha": ctx.kgb_date, "candidatas": filas,
            "aplica": bool(APRUEBA_CLIENTE), "reserva": c.get("reserva_sku")}


# ---------------------------------------------------------------- reserva de la pieza
def reservar(conn, user, key: str, sku: str) -> None:
    sku = (sku or "").strip().upper()
    if not sku:
        raise GestionError("Escriba el SKU que se va a reservar.", 422)
    ctx = contexto.Context(conn)
    c = _caso(conn, ctx, key)
    bloqueos.exigir(conn, user, key)
    if c["fecha_despacho"]:
        raise GestionError("El caso ya se despachó.", 409)
    if c.get("reserva_sku") and norm_part(c["reserva_sku"]) != norm_part(sku):
        raise GestionError(f"Ya hay una reserva de {c['reserva_sku']}. Libérela antes de reservar otra pieza.", 409)
    n = norm_part(sku)
    otras = conn.execute("SELECT COUNT(*) q FROM cases WHERE source_status='abierto' AND key_notif<>? AND reserva_sku IS NOT NULL "
                         "AND UPPER(reserva_sku)=?", (key, sku)).fetchone()["q"]
    if ctx.inv_por_parte.get(n, 0) - otras < 1:
        raise GestionError(f"No hay unidades libres de {sku} en el inventario propio.", 409)
    conn.defer("UPDATE cases SET reserva_sku=?, reserva_at=?, reserva_por=?, reserva_correo=NULL, reserva_iwm=NULL, updated_at=? WHERE key_notif=?",
               (sku, ctx.today.isoformat(), bloqueos.nombre_de(user), now_iso(), key))
    audit(conn, user, "reserva", key, {"sku": sku})


AUTOMATICA = "Automática"      # reserva_por de las reservas que hace el sistema
VENCIDA = "Vencida"           # la reserva superó los días sin aprobación; no se vuelve a hacer hasta que cambie el SKU o la solución
LIBERADA = "Liberada"          # quien libera a mano una reserva evita que el sistema la vuelva a hacer


def _necesita_reserva(c) -> bool:
    return bool(c["pendiente"] and not c["fecha_despacho"] and c.get("propuesta") in APRUEBA_CLIENTE
                and c.get("aprobacion_kam") != "Rechazada" and c.get("sku_reemplazo"))


def sincronizar_reservas(conn, user) -> dict:
    """Reserva (o libera) sola la pieza de cada reemplazo por aprobar. Devuelve las claves reservadas, pendientes y liberadas.

    Solo toca las reservas automáticas: una reserva hecha a mano no se libera sola.
    """
    ctx = contexto.Context(conn)
    casos = [c for c in contexto.load_cases(conn, ctx) if c["pendiente"] or c.get("reserva_sku")]
    out = {"reservadas": [], "pendientes": [], "liberadas": []}
    hoy = ctx.today.isoformat()
    dias = int(ctx.settings.get("reserva_vence_dias", "15"))
    limite = (ctx.today - timedelta(days=dias)).isoformat()
    # 1) liberar las reservas automáticas que ya no corresponden (rechazo, otra solución u otro SKU, caso despachado)
    vigentes = []
    for c in casos:
        actual = c.get("reserva_sku")
        if actual and c.get("reserva_por") == AUTOMATICA and (
                not _necesita_reserva(c) or norm_part(actual) != norm_part(c["sku_reemplazo"])):
            conn.defer("UPDATE cases SET reserva_sku=NULL, reserva_at=NULL, reserva_por=NULL, reserva_correo=NULL, reserva_iwm=NULL, updated_at=? "
                       "WHERE key_notif=?", (now_iso(), c["key_notif"]))
            audit(conn, user, "reserva_liberada", c["key_notif"], {"sku": actual, "origen": "automática"})
            out["liberadas"].append(c["key_notif"])
            c = {**c, "reserva_sku": None}
        elif (actual and c["pendiente"] and c.get("aprobacion_kam") != "Aprobada" and (c.get("reserva_at") or "9999") <= limite):
            # Vencimiento: pasados N días calendario sin que la ACM apruebe, la pieza vuelve al inventario libre (automática o manual)
            conn.defer("UPDATE cases SET reserva_sku=NULL, reserva_at=NULL, reserva_por=?, reserva_correo=NULL, reserva_iwm=NULL, updated_at=? "
                       "WHERE key_notif=?", (VENCIDA, now_iso(), c["key_notif"]))
            audit(conn, user, "reserva_vencida", c["key_notif"], {"sku": actual, "desde": c.get("reserva_at"), "dias": dias})
            out["liberadas"].append(c["key_notif"])
            c = {**c, "reserva_sku": None, "reserva_por": VENCIDA}
        vigentes.append(c)
    # 2) reservar lo que falta; los que llevan más tiempo esperando la ACM se atienden primero
    reservados = {}
    for c in vigentes:
        if c.get("reserva_sku") and c["pendiente"]:
            n = norm_part(c["reserva_sku"])
            reservados[n] = reservados.get(n, 0) + 1
    for c in sorted(vigentes, key=lambda c: (c.get("kam_solicitado") or "9999", c["key_notif"])):
        if not _necesita_reserva(c) or c.get("reserva_sku") or c.get("reserva_por") in (LIBERADA, VENCIDA):
            continue
        sku = c["sku_reemplazo"].strip().upper()
        n = norm_part(sku)
        if ctx.inv_por_parte.get(n, 0) - reservados.get(n, 0) < 1:
            out["pendientes"].append(c["key_notif"])
            continue
        conn.defer("UPDATE cases SET reserva_sku=?, reserva_at=?, reserva_por=?, reserva_correo=NULL, reserva_iwm=NULL, updated_at=? WHERE key_notif=?",
                   (sku, hoy, AUTOMATICA, now_iso(), c["key_notif"]))
        audit(conn, user, "reserva", c["key_notif"], {"sku": sku, "origen": "automática"})
        reservados[n] = reservados.get(n, 0) + 1
        out["reservadas"].append(c["key_notif"])
    return out


def confirmar_iwm(conn, user, key: str) -> None:
    """Logística confirma que reservó la pieza en IWM. Mientras no lo haga, la reserva del tablero la mantiene apartada."""
    row = conn.execute("SELECT reserva_sku FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not row:
        raise GestionError("Caso no encontrado.", 404)
    if not row["reserva_sku"]:
        raise GestionError("El caso no tiene una pieza reservada en el tablero.", 409)
    conn.defer("UPDATE cases SET reserva_iwm=?, updated_at=? WHERE key_notif=?", (ctx_hoy().isoformat(), now_iso(), key))
    audit(conn, user, "reserva_iwm", key, {"sku": row["reserva_sku"]})


def liberar_reserva(conn, user, key: str) -> None:
    row = conn.execute("SELECT reserva_sku FROM cases WHERE key_notif=?", (key,)).fetchone()
    if not row:
        raise GestionError("Caso no encontrado.", 404)
    if not row["reserva_sku"]:
        return
    bloqueos.exigir(conn, user, key)
    conn.defer("UPDATE cases SET reserva_sku=NULL, reserva_at=NULL, reserva_por=?, reserva_correo=NULL, reserva_iwm=NULL, updated_at=? WHERE key_notif=?",
               (LIBERADA, now_iso(), key))       # «Liberada»: el sistema no vuelve a reservar este caso hasta que cambie el SKU o la solución
    audit(conn, user, "reserva_liberada", key, {"sku": row["reserva_sku"]})


# ---------------------------------------------------------------- correos internos (ACM y logística)
def _ref(c):
    return f"Notificación {c['notifctn']}-{int(c['line_item'] or 0):02d}"


def correos_internos(conn, ctx, firma: str) -> dict:
    """Borradores para la ACM (aprobar reemplazos) y para el jefe de logística (reservar en IWM)."""
    t = ctx.today
    acm, logi = [], []
    for c in contexto.load_cases(conn, ctx):
        if not c["pendiente"]:
            continue
        if c.get("propuesta") in APRUEBA_CLIENTE and c.get("aprobacion_kam") == "Pendiente" and not c.get("kam_enviado"):
            acm.append(c)
        if c.get("reserva_sku") and not c.get("reserva_correo"):
            logi.append(c)
    out = {}
    if acm:
        lineas = []
        for c in sorted(acm, key=lambda c: (c["notifctn"] or "", c["line_item"] or 0)):
            tipo = f" ({c['reemplazo_tipo']})" if c.get("reemplazo_tipo") else ""
            lineas.append(f"- {_ref(c)} | {c.get('list_name') or c['ship_to']} | Pieza original {c.get('assembly') or '—'} | "
                          f"Reemplazo propuesto: {c.get('sku_reemplazo') or 'por definir'} | Tipo: {c['propuesta']}{tipo}")
        out["acm"] = {"para": "; ".join(_lista(ctx.settings.get("acm_email"))), "casos": [c["key_notif"] for c in acm],
                      "subject": f"Solicitud de aprobación de reemplazos – {fmt(t)}",
                      "body": "Hola,\n\nSolicitamos su aprobación para los siguientes reemplazos (WUR, Upgrade y FG):\n\n"
                              + "\n".join(lineas) + "\n\nQuedamos atentos a su respuesta.\n\nSaludos,\n" + firma}
    if logi:
        lineas = [f"- {c['reserva_sku']} | 1 unidad | {_ref(c)} | {c.get('list_name') or c['ship_to']} | "
                  f"Reemplazo de {c.get('assembly') or '—'} ({c.get('propuesta') or 'reemplazo'})"
                  for c in sorted(logi, key=lambda c: (c["notifctn"] or "", c["line_item"] or 0))]
        out["logistica"] = {"para": "; ".join(_lista(ctx.settings.get("logistica_email"))), "casos": [c["key_notif"] for c in logi],
                            "subject": f"Reserva en IWM de SKU para reemplazos – {fmt(t)}",
                            "body": "Hola,\n\nPor favor reserve en IWM los siguientes SKU. Cada reserva espera la aprobación de la ACM "
                                    "y, si es Upgrade, la confirmación del cliente:\n\n" + "\n".join(lineas)
                                    + "\n\nGracias.\n\nSaludos,\n" + firma}
    return out


def marcar_enviado(conn, user, tipo: str, grupo: dict) -> None:
    campo = "kam_enviado" if tipo == "acm" else "reserva_correo"
    for key in grupo["casos"]:
        conn.defer(f"UPDATE cases SET {campo}=? WHERE key_notif=?", (now_iso()[:10], key))
    audit(conn, user, "email_interno", tipo, {"casos": len(grupo["casos"])})


def eml(grupo: dict) -> bytes:
    msg = EmailMessage()
    if grupo["para"]:
        msg["To"] = grupo["para"]
    msg["Subject"] = grupo["subject"]
    msg["X-Unsent"] = "1"
    msg.set_content(grupo["body"])
    return bytes(msg)
