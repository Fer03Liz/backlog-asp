"""Compras a CEVA: qué repuestos hay que comprarle a CEVA Colombia y cuándo.

Regla de negocio (15-dic-2026): el KGB trae el tránsito de Apple a los dos clientes de Colombia.
- Lo que viaja a Ingram (cliente del KGB en `kgb_cust_ids`) llega a nuestra bodega: el caso se resuelve con ese tránsito
  y no se compra.
- Lo que viaja a CEVA (`ceva_cust_ids`, Anovo Colombia) llega a la bodega de CEVA y sus unidades no pasan a Ingram: cuando
  lleguen hay que comprárselas. La compra se hace el día en que la parte llega a CEVA (EDD del KGB) y llega a Ingram
  `ceva_lead_days` días hábiles después. Ese tránsito se guarda aparte (tabla `kgb_ceva`) al cargar el KGB.
- Lo que CEVA ya tiene en su ONHAND (application/ceva.py) se puede comprar hoy.

Cada caso pendiente consume una unidad, del más antiguo al más reciente para que no se cuente dos veces:
1. la guía que la persona escribió en los comentarios (si trae la parte o su sustituto oficial);
2. si no, la fuente que llegue antes a Ingram: tránsito de Ingram, ONHAND de CEVA (ya repartido por `ceva.asignar`) o
   tránsito de CEVA. Los empates los gana Ingram, luego el stock de CEVA.

Solo cuenta el tránsito con estado «In Transit». «Ship Backlog» (todavía no despachado) y «Ship No Pickup» (despachado sin
recoger) no son tránsito: aquí solo se cuentan como referencia.
"""
from collections import defaultdict

from ..domain.abastecimiento import SIN_ABASTO
from ..domain.calendario import d, fmt, iso
from ..domain.casos import alertas_transito
from ..domain.partes import APRUEBA_CLIENTE, norm_part
from . import contexto
from .reemplazos import aprobado

SIN_RECIBIR = ("Recibido", "En inventario", "Inventario propio")
COLUMNAS = "tracking, poso, poso_item, prod_id, prod_norm, prod_desc, status, current_event, edd, qty, cust_id"
LEJOS = d("9999-12-31")


def _lotes(conn, tabla, grupo) -> tuple:
    """Unidades en tránsito como lotes (una fila del KGB = un lote). Devuelve (lotes, filas que no son tránsito)."""
    lotes, otras = [], 0
    for r in conn.execute(f"SELECT {COLUMNAS} FROM {tabla}"):
        r = dict(r)
        if (r["status"] or "").strip().lower() != "in transit":
            otras += 1
            continue
        n = int(round(r["qty"] or 0))
        if n > 0:
            lotes.append({**r, "grupo": grupo, "libres": n})
    return lotes, otras


def reemplazos_por_comprar(ctx, casos: list) -> list:
    """Reemplazos ya aprobados (ACM y cliente) cuyo SKU no está en el inventario propio, no tienen compra y CEVA lo tiene.
    Las unidades del ONHAND se reparten de la más antigua a la más reciente, sin contar las ya asignadas a otros casos."""
    usadas = defaultdict(int)
    for c in casos:
        if c.get("ceva"):
            usadas[norm_part(c["ceva"]["parte"])] += 1
    out = []
    for c in sorted(casos, key=lambda c: (c.get("created_on") or "9999", c["key_notif"])):
        sku = c.get("sku_reemplazo")
        if not (sku and aprobado(c)) or c.get("reserva_sku") or c.get("sku_propio") or c.get("compra_miami"):
            continue
        n = norm_part(sku)
        if (c.get("sku_ceva") or 0) <= usadas[n]:
            continue
        usadas[n] += 1
        out.append({"key": c["key_notif"], "tienda": c.get("list_name") or c.get("ship_to"), "parte": c.get("assembly"),
                    "sku": sku, "solucion": c.get("aprobacion_cliente"), "enviado_alac": c.get("apple_enviado")})
    return out


def calcular(conn, ctx) -> dict:
    cal, hoy, lead = ctx.cal, ctx.today, ctx.ceva_lead
    lotes_i, _ = _lotes(conn, "kgb", "ingram")
    lotes_c, ceva_otras = _lotes(conn, "kgb_ceva", "transito_ceva")
    kgb_ceva_filas = conn.execute("SELECT COUNT(*) n FROM kgb_ceva").fetchone()["n"]
    lotes = sorted(lotes_i + lotes_c, key=lambda x: (x["edd"] or "9999", x["tracking"] or ""))
    por_parte, por_guia = defaultdict(list), defaultdict(list)
    for lote in lotes:
        por_parte[lote["prod_norm"]].append(lote)
        if lote["tracking"]:
            por_guia[lote["tracking"]].append(lote)
    stock_hoy = cal.add_business_days(cal.first_business_from(hoy), lead)

    def llegada_ingram(lote):
        """Cuándo llegaría a Ingram esta unidad si se escoge."""
        edd = d(lote["edd"])
        if lote["grupo"] == "ingram":
            return edd or LEJOS
        return cal.add_business_days(cal.first_business_from(max(edd, hoy)), lead) if edd else LEJOS

    casos = [c for c in contexto.load_cases(conn, ctx) if c["pendiente"]]
    elegibles, omitidos = [], 0
    for c in casos:
        # No esperan esta parte: ya está en bodega, va por otra solución o ya tiene una compra activa
        if (c["llegada_fuente"] in SIN_RECIBIR or c.get("option_jenny") in SIN_ABASTO or c.get("compra_miami")
                or c.get("aprobacion_cliente")
                or (c.get("propuesta") in APRUEBA_CLIENTE and c.get("aprobacion_kam") != "Rechazada")):
            omitidos += 1
            continue
        elegibles.append(c)
    elegibles.sort(key=lambda c: (c.get("created_on") or "9999", c["key_notif"]))

    asignados = []          # (caso, fuente, lote o unidad de stock, vía)
    sin_transito = defaultdict(list)
    for c in elegibles:
        pnorm = norm_part(c.get("assembly"))
        grupo_partes = [pnorm, *(x["norm"] for x in ctx.sustitutos(pnorm))]
        lote = None
        for tk in c["tracking_list"]:
            lote = next((x for x in por_guia.get(tk, []) if x["libres"] > 0 and x["prod_norm"] in grupo_partes), None)
            if lote:
                break
        stock = c.get("ceva")             # unidad del ONHAND de CEVA que ya se le repartió a este caso
        if lote:
            stock = None                  # Apple dijo en qué guía viene: manda la guía
        else:
            candidatos = [x for p in grupo_partes for x in por_parte.get(p, []) if x["libres"] > 0]
            if candidatos:
                lote = min(candidatos, key=lambda x: (llegada_ingram(x), x["grupo"] != "ingram"))
            if lote and stock:            # la fuente que llegue antes a Ingram; en empate, Ingram y luego el stock de CEVA
                if (stock_hoy, 1) < (llegada_ingram(lote), 0 if lote["grupo"] == "ingram" else 2):
                    lote = None
                else:
                    stock = None
        if stock:
            asignados.append((c, "stock_ceva", stock, stock.get("via")))
        elif lote:
            lote["libres"] -= 1
            asignados.append((c, lote["grupo"], lote, "parte" if lote["prod_norm"] == pnorm else "sustituto"))
        else:
            sin_transito[pnorm].append(c)

    # ------------------------------------------------------------ lo que se compra a CEVA
    lineas = {}
    ingram = defaultdict(lambda: {"unidades": 0, "edd": None, "casos": 0, "descripcion": None, "parte": None})
    for c, fuente, u, via in asignados:
        if fuente == "ingram":
            g = ingram[u["prod_norm"]]
            g["parte"], g["descripcion"] = u["prod_id"], u["prod_desc"]
            g["unidades"] += 1
            g["casos"] += 1
            if u["edd"] and (g["edd"] is None or u["edd"] > g["edd"]):
                g["edd"] = u["edd"]
            continue
        if fuente == "stock_ceva":
            parte, norm, desc, guia, evento = u["parte"], norm_part(u["parte"]), c.get("descripcion_pd"), None, None
            llega, comprar = None, cal.first_business_from(hoy)
        else:
            parte, norm, desc, guia, evento = u["prod_id"], u["prod_norm"], u["prod_desc"], u["tracking"], u["current_event"]
            llega = d(u["edd"])
            comprar = cal.first_business_from(max(llega, hoy)) if llega else None
        llega_i = cal.add_business_days(comprar, lead) if comprar else None
        despacho = max(cal.next_business_after(llega_i), cal.first_business_from(hoy)) if llega_i else None
        limite = d(c.get("limite_fr"))
        alertas = []
        if fuente == "transito_ceva":
            if not llega:
                alertas.append({"code": "SIN_EDD", "level": "ambar",
                                "text": "El KGB no trae fecha de llegada (EDD): no se puede programar la compra."})
            elif llega < hoy:
                alertas.append({"code": "EDD_VENCIDA", "level": "ambar",
                                "text": f"El KGB decía que llegaba el {fmt(llega)}. Confirmar con CEVA si ya está en su bodega."})
        alertas += alertas_transito(c, ctx, llega_i, despacho, [], None)
        if limite and despacho and despacho > limite:
            alertas.append({"code": "FUERA_PLAZO", "level": "ambar",
                            "text": f"El despacho posible ({fmt(despacho)}) pasa el plazo de la 1ª ETA ({fmt(limite)})."})
        habiles = cal.business_days_between(d(c.get("created_on")), despacho) if c.get("created_on") and despacho else None
        k = (norm, iso(comprar), fuente)
        ln = lineas.setdefault(k, {
            "parte": parte, "parte_norm": norm, "descripcion": desc or c.get("descripcion_pd"), "origen": fuente,
            "llega_ceva": iso(llega), "comprar_el": iso(comprar), "llega_ingram": iso(llega_i), "despacho": iso(despacho),
            "unidades": 0, "guias": set(), "eventos": set(), "casos": [], "alertas": {}})
        ln["unidades"] += 1
        if guia:
            ln["guias"].add(guia)
        if evento:
            ln["eventos"].add(evento)
        for a in alertas:
            ln["alertas"].setdefault(a["code"], a)
        ln["casos"].append({
            "key_notif": c["key_notif"], "tienda": c.get("list_name"), "parte_caso": c.get("assembly"), "via": via,
            "creado": c.get("created_on"), "limite": iso(limite), "despacho": iso(despacho), "dias_habiles": habiles,
            "alertas": [a["code"] for a in alertas], "guia": guia})
    out = []
    for ln in lineas.values():
        ln["alertas"] = list(ln["alertas"].values())
        ln["guias"], ln["eventos"] = sorted(ln["guias"]), sorted(ln["eventos"])
        ln["nivel"] = "rojo" if any(a["level"] == "rojo" for a in ln["alertas"]) else "ambar" if ln["alertas"] else "ok"
        ln["comprar_hoy"] = bool(ln["comprar_el"] and ln["comprar_el"] <= iso(hoy))
        out.append(ln)
    out.sort(key=lambda x: (x["comprar_el"] or "9999", x["origen"], x["parte"] or ""))

    ingram_l = sorted(({**g, "norm": n} for n, g in ingram.items()), key=lambda x: (x["edd"] or "9999", x["parte"] or ""))
    sin_l = sorted(({"parte": cs[0].get("assembly"), "descripcion": cs[0].get("descripcion_pd"), "casos": len(cs),
                     "mas_antiguo": min((x.get("created_on") or "9999") for x in cs)} for cs in sin_transito.values()),
                   key=lambda x: (-x["casos"], x["parte"] or ""))
    unid = lambda f: sum(x["unidades"] for x in out if f(x))
    return {
        "hoy": iso(hoy), "kgb_fecha": ctx.kgb_date, "ceva_fecha": ctx.ceva_fecha, "cierre": iso(ctx.recepcion_hasta),
        "lead_dias": lead, "cambio_dias": ctx.dias_cambio,
        "lineas": out, "ingram": ingram_l, "sin_transito": sin_l,
        "reemplazos": reemplazos_por_comprar(ctx, casos),
        "resumen": {
            "unidades_ceva": unid(lambda x: True), "partes_ceva": len({x["parte_norm"] for x in out}),
            "unidades_stock": unid(lambda x: x["origen"] == "stock_ceva"),
            "unidades_transito": unid(lambda x: x["origen"] == "transito_ceva"),
            "comprar_hoy": unid(lambda x: x["comprar_hoy"]), "rojas": unid(lambda x: x["nivel"] == "rojo"),
            "casos_ingram": sum(g["casos"] for g in ingram.values()),
            "casos_sin_transito": sum(len(v) for v in sin_transito.values()),
            "casos_evaluados": len(elegibles), "casos_omitidos": omitidos,
            "kgb_filas_ceva": kgb_ceva_filas, "ceva_sin_despachar": ceva_otras}}
