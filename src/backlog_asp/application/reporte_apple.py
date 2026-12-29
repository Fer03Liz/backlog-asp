"""Reporte diario a Apple a partir del último que se envió (reglas de Ferxxo, 23 al 28-dic-2026).

`reporte_ingram` arma la plantilla y las columnas con lo que sabe cada caso. Este módulo corrige las columnas de Ingram cuando ya
se cargó el último reporte enviado (`cargas_reporte.load_reporte`):

- Missed Reason: no cambia. Las líneas nuevas llevan el del caso; si hay stock y no se despachó, «Systems / Shipment pending».
- Dispatched: solo con entrega en el ZROS para esa notificación y esa parte. Sin ella la línea sigue pendiente, aunque el
  caso esté finalizado en la pantalla.
- Stock: el inventario menos las entregas sin salida contable. La bodega de reservas (1200) es solo de los reemplazos.
- Guías: ETA un día hábil después de la llegada a Ingram y tres si van a CEVA.
- Sin solución: «To be defined», con ETA a `eta_definir_dias` días hábiles.
- `iwm_caido`: lo que tiene stock se reporta como system issue. `eta_desde`: ninguna ETA se propone antes de esa fecha.
- La ETA prometida se respeta mientras sea posterior a mañana y a `eta_desde`; si cambia, dice de qué fecha a cuál y por qué.

El orden del reparto (stock de Ingram, tránsito, on hand de CEVA) es por antigüedad del caso.
"""
import re
from collections import Counter, defaultdict
from datetime import timedelta

from ..domain.calendario import d, iso
from ..domain.casos import CEVA
from ..domain.partes import norm_part, parse_tracking
from .eta import DIAS_CEVA

APPLE, EJEC, ING, PROV, CONF, INV = ("Delay Shipping Apple", "Delay Execution Ingram", "Delay Shipping Ingram", "Delay Supplier FGs",
                                     "Delay Customer Confirmation", "No Inventory")
SISTEMA_CAIDO = "Systems / Shipment pending"
CAUSA_PROVEEDOR = "El proveedor del FG no ha entregado"
LINEA_FG = "011-0057"                         # la línea que Apple agrega para entregar un Finished Good
# Días hábiles después de la primera fecha posible: lo que está en stock sale primero y lo de Miami sin plan, de último
D_STOCK, D_CEVA, D_TRAMITE, D_ISHOP, D_MIAMI = 0, 1, 2, 3, 6
_PARTE = re.compile(r"\b[A-Z]{0,3}\d{3}-\d{4,5}\b")
_COMPRADO = re.compile(r"\bpurchased? from CEVA", re.I)
_MOVIDA = re.compile(r"\s*ETA moved from \d+/\d+ to \d+/\d+\.")


def _md(f) -> str:
    return f"{f.month}/{f.day}"


def _partes(texto) -> list:
    return _PARTE.findall(texto or "")


def datos(conn) -> dict | None:
    """Lo que necesita el reporte además del contexto; None si nunca se cargó un reporte enviado."""
    previo, zros, seguimiento, inventario, kgb, kgb_ceva, ceva = conn.select_many([
        ("SELECT * FROM reporte_previo", ()), ("SELECT * FROM zros", ()), ("SELECT * FROM seguimiento", ()),
        ("SELECT part, bodega, SUM(cantidad) q FROM inventario GROUP BY part, bodega", ()),
        ("SELECT tracking, prod_id, edd, qty FROM kgb WHERE tracking IS NOT NULL AND edd IS NOT NULL", ()),
        ("SELECT tracking, prod_id, edd, qty FROM kgb_ceva WHERE tracking IS NOT NULL AND edd IS NOT NULL", ()),
        ("SELECT part, SUM(disponible) q FROM ceva_onhand GROUP BY part", ())])
    if not previo:
        return None
    return {"previo": {r["key_notif"]: dict(r) for r in previo}, "zros": [dict(r) for r in zros], "seguimiento": [dict(r) for r in seguimiento],
            "inventario": [dict(r) for r in inventario], "kgb": [(dict(r), False) for r in kgb] + [(dict(r), True) for r in kgb_ceva],
            "ceva": [dict(r) for r in ceva]}


class Plan:
    """Decide estado, ETA, razón, motivo y observación de cada línea abierta."""

    def __init__(self, ctx, fuentes: dict):
        self.ctx, self.cal, self.hoy = ctx, ctx.cal, ctx.today
        self.previo = fuentes["previo"]
        self.fecha_previo = max((r["file_date"] or "")[:10] for r in self.previo.values())
        self.caido = ctx.settings.get("iwm_caido", "0") == "1"
        minimo = d((ctx.settings.get("eta_desde") or "").strip() or None)
        # Una ETA distinta a la de Apple nunca es para hoy ni mañana
        self.base = self.cal.first_business_from(max(self.hoy + timedelta(days=2), minimo or self.hoy))
        self.definir = self.cal.add_business_days(self.hoy, int(ctx.settings.get("eta_definir_dias", "15")))
        self._zros(fuentes["zros"])
        self._stock(fuentes["inventario"])
        self.oh_ceva = {r["part"].strip().upper(): int(r["q"] or 0) for r in fuentes["ceva"] if r["part"]}
        self._transito(fuentes["kgb"])
        self.proveedor, self.comprado, self.reemplazos, self.tramite = {}, {}, set(), {}
        for r in fuentes["seguimiento"]:
            if r["tipo"] == "FG" and r["proveedor"]:
                self.proveedor.setdefault(r["caso"], r["proveedor"])
            elif r["tipo"] == "CEVA" and (r["estado"] or "").strip().lower() == "comprado":
                self.comprado[r["caso"]] = r["part"]
            elif r["tipo"] in ("WUR", "UPGRADE"):
                self.reemplazos.add((r["caso"], r["part"]))
                self.tramite[r["caso"]] = (r["estado"] or "").strip().lower()
        self._iguales, self.plan, self.fijas = {}, {}, {}
        self.avisos = defaultdict(list)

    # ------------------------------------------------------------ fuentes
    def _zros(self, filas):
        self.entregas = {r["entrega"] for r in filas if r["entrega"]}
        self.ordenes, self.sin_salida, self.hay_zros = defaultdict(list), Counter(), bool(filas)
        self.conocidas = {r["part"] for r in filas} | {p.upper() for p in self.ctx.tsl}
        for r in filas:
            self.ordenes[r["notif"]].append(r)
            if r["entrega"] and not r["gi"] and not r["rechazo"]:
                self.sin_salida[r["part"]] += int(r["cantidad"] or 1)

    def _stock(self, filas):
        bodega = self.ctx.settings.get("bodega_reservas", "1200").strip()
        self.stock, self.reservado = Counter(), Counter()
        for r in filas:
            (self.reservado if (r["bodega"] or "") == bodega else self.stock)[r["part"].strip().upper()] += int(r["q"] or 0)
        if self.ctx.inv_sin_descontar:
            for parte, n in self.sin_salida.items():
                if parte in self.stock:
                    self.stock[parte] = max(0, self.stock[parte] - n)

    def _transito(self, filas):
        self.guias, self.llegadas = {}, defaultdict(Counter)
        for r, a_ceva in filas:
            guia, edd = r["tracking"].strip().upper(), d(r["edd"])
            if guia not in self.guias or edd > self.guias[guia][0]:
                self.guias[guia] = (edd, a_ceva)
            self.llegadas[(r["prod_id"] or "").strip().upper()][(edd, guia, a_ceva)] += int(r["qty"] or 0)

    # ------------------------------------------------------------ utilidades
    def iguales(self, parte) -> list:
        """La parte y sus sustitutos oficiales, por número exacto."""
        if parte not in self._iguales:
            lista = [x["parte"].upper() for x in self.ctx.sustitutos(norm_part(parte))]
            self._iguales[parte] = [parte] + [x for x in dict.fromkeys(lista) if x != parte]
        return self._iguales[parte]

    def tomar(self, parte, existencias) -> str | None:
        for x in self.iguales(parte):
            if existencias.get(x, 0) > 0:
                existencias[x] -= 1
                return x
        return None

    def mas(self, dias):
        return self.cal.add_business_days(self.base, dias) if dias else self.base

    def llegada(self, edd, a_ceva):
        f = self.cal.add_business_days(edd, DIAS_CEVA) if a_ceva else self.cal.next_business_after(edd)
        return max(f, self.base)

    def poner(self, c, estado, eta, razon, texto, tipo):
        self.plan[c["key_notif"]] = {"estado": estado, "eta": eta, "razon": razon, "texto": texto, "tipo": tipo}

    def _frase_stock(self, parte, aprobado=False, reservado=False) -> str:
        cola = "not dispatched due to system issue (IWM outage)." if self.caido else "pending dispatch."
        return f"{'Approved; ' if aprobado else ''}{parte} in Ingram stock{' (reserved)' if reservado else ''}; {cola}"

    def entrega(self, c, texto) -> tuple | None:
        """(parte, entrega, fecha) del despacho de esta línea. Una entrega anterior al último reporte, cuando esa línea seguía pendiente (o
        anterior a que entrara), es de otra unidad del mismo caso: no cuenta."""
        previo = self.previo.get(c["key_notif"])
        desde = self.fecha_previo if previo else (c.get("first_seen") or "")[:10]
        partes = set(self.iguales((c.get("assembly") or "").upper())) | set(_partes(texto))
        for r in self.ordenes.get(str(c.get("notifctn") or "").lstrip("0"), []):
            if r["entrega"] and not r["rechazo"] and r["part"] in partes and (r["entrega_fecha"] or "")[:10] >= desde:
                return r["part"], r["entrega"], d(r["entrega_fecha"])
        return None

    def eta_fg(self, c):
        ishop = "ISHOP" in (c.get("list_name") or "").upper() or "ISHOP" in (self.proveedor.get(str(c.get("notifctn"))) or "")
        return self.mas(D_ISHOP if ishop else D_TRAMITE)

    # ------------------------------------------------------------ reparto
    def armar(self, casos: list) -> dict:
        casos = sorted(casos, key=lambda c: ((c.get("created_on") or "")[:10], c["key_notif"]))
        texto = {c["key_notif"]: _MOVIDA.sub("", (self.previo.get(c["key_notif"]) or {}).get("observacion") or "").strip() for c in casos}
        self._reemplazos_con_linea(casos, texto)
        self._reservar(casos, texto)
        for c in casos:
            if c["key_notif"] in self.previo:
                self._conocida(c, texto[c["key_notif"]])
            elif (c.get("assembly") or "").upper() == LINEA_FG:
                comprado = c.get("compra_fg") in ("Compra enviada",)
                self.poner(c, "FG in Transit", self.eta_fg(c), EJEC, f"FG line added; {'purchased, delivery pending' if comprado else 'purchase order pending'}.", "FG")
        for c in casos:
            if c["key_notif"] not in self.plan:
                self._por_resolver(c)
        return self.plan

    def _reemplazos_con_linea(self, casos, texto):
        """Cuando el reemplazo aprobado ya tiene su línea, la pieza es de esa línea y la anterior queda por PNS."""
        abiertas = defaultdict(list)
        for c in casos:
            abiertas[c.get("notifctn")].append(c)
        self.original = {}                    # línea nueva -> línea que reemplaza
        for c in casos:
            parte = (c.get("assembly") or "").upper()
            if c["key_notif"] in self.previo or parte == LINEA_FG:
                continue
            for o in abiertas[c.get("notifctn")]:
                if (o["key_notif"] in self.previo and parte in _partes(texto[o["key_notif"]]) and parte != (o.get("assembly") or "").upper()
                        and o.get("option_jenny") in ("WUR", "Substitute Upgrade or/and Color change", "OH", "To be Defined")):
                    self.original[c["key_notif"]] = o["key_notif"]
        self.reemplazada = {v: k for k, v in self.original.items()}

    def _reservar(self, casos, texto):
        """La unidad que ya se le había reportado a Apple como stock sigue siendo de ese caso, si todavía está."""
        for c in casos:
            k, t = c["key_notif"], texto[c["key_notif"]]
            if "Ingram stock" not in t or k in self.reemplazada or not _partes(t) or "ispatched" in t.split(";")[0]:
                continue
            parte = _partes(t)[0]
            if parte != (c.get("assembly") or "").upper() and self.reservado.get(parte, 0) > 0 or "(reserved)" in t and self.reservado.get(parte, 0) > 0:
                self.reservado[parte] -= 1
                self.fijas[k] = (parte, True)
            elif self.stock.get(parte, 0) > 0:
                self.stock[parte] -= 1
                self.fijas[k] = (parte, False)
            elif parte not in self.conocidas:             # SAP no trae ese número: no se puede comprobar que ya no esté
                self.fijas[k] = (parte, False)
            elif (c.get("option_jenny") == "Miami" or "pproved" in t) and self.reservado.get(parte, 0) > 0:
                self.reservado[parte] -= 1
                self.fijas[k] = (parte, True)

    def _conocida(self, c, t):
        k, antes = c["key_notif"], self.previo[c["key_notif"]]
        estado, razon, opcion = antes["estado"], antes["razon"], c.get("option_jenny")
        parte, bajo = (c.get("assembly") or "").upper(), t.lower()
        salio = self.entrega(c, t)
        if salio and estado != "Dispatched":
            self.poner(c, "Dispatched", self.base, razon or ING, f"{salio[0]} dispatched {_md(salio[2])}, delivery {salio[1]}.", "despachada")
        elif estado == "Dispatched":
            t = t if "pending closure" in t else t.rstrip(".") + "; pending closure in Apple system."
            self.poner(c, estado, self.base, razon or ING, t, "despachada")
        elif k in self.reemplazada:
            nueva = self.reemplazada[k]
            self.poner(c, "Prepare to Ship", self.base, razon or ING, f"{_partes(t)[0] if _partes(t) else 'Replacement'} added on line {nueva.split('|')[-1]}; "
                       "PNS to be processed on this line.", "PNS")
        elif "PNS" in t:
            self.poner(c, estado, self.base, razon or ING, t, "PNS")
        elif self._avance(c, t):
            return
        elif opcion == "FG" or t.startswith("FG "):
            if "ssigned to CEVA" in t:
                self.poner(c, estado, self.mas(D_TRAMITE), razon or APPLE, t, "CEVA")
            elif "supplier" in bajo or c.get("eta_causa") == CAUSA_PROVEEDOR:
                if "supplier" not in bajo:
                    t = f"FG purchased; supplier {self.proveedor.get(str(c.get('notifctn')), '').title()}".rstrip().replace("Ishop", "iShop") + " has not delivered it."
                self.poner(c, "FG in Transit", self.mas(D_ISHOP), PROV, t, "FG")
            else:
                t = t.replace("purchase about to be shared, all set in Ingram systems", "purchase order pending")
                if (m := re.search(r"delivery (\d{6,})", t)) and self.hay_zros and m.group(1) not in self.entregas:
                    t = "FG line added; purchase order pending."        # esa entrega no existe en SAP
                self.poner(c, estado, self.eta_fg(c), razon if razon in (EJEC, CONF, PROV) else (CONF if estado == "Quoting" else EJEC), t, "FG")
        elif "Ingram stock" in t:
            if k not in self.fijas:
                p = _partes(t)[0] if _partes(t) else parte
                if "pending approval" in t:
                    cola = "CEVA stock available." if self.oh_ceva.get(p, 0) > 0 else "no stock, new option may be needed."
                    self.poner(c, estado, self.mas(D_TRAMITE), CONF, f"Replacement {p} pending approval; {cola}", "cliente")
                return                         # la unidad ya no está: se busca otra salida
            p, reservada = self.fijas[k]
            if re.search("pending approval|has not confirmed|pending ALAC|GSX line", t):
                self.poner(c, estado, self.mas(D_TRAMITE), CONF, t, "cliente")
            elif t.startswith("Approved") and self.tramite.get(str(c.get("notifctn")), "").startswith("pendiente enviar alac"):
                self.poner(c, estado, self.mas(D_TRAMITE), CONF, f"Approved; {p} in Ingram stock, pending ALAC request.", "cliente")
            else:
                self.poner(c, "Prepare to Ship", self.base, ING, ("Color change approved; " if "Color change" in t else "")
                           + self._frase_stock(p, t.startswith("Approved"), reservada and "(reserved)" in t), "stock")
        elif bajo.startswith("to be defined") or "solution pending" in bajo or "new solution needed" in bajo:
            return
        elif estado == "Waiting Customer Confirmation":
            self.poner(c, estado, self.mas(D_TRAMITE), CONF, t, "cliente")
        elif opcion == "Miami":
            sin_plan = re.search("No stock|Not in Miami", t)
            self.poner(c, estado, self.mas(D_MIAMI if sin_plan else D_STOCK), razon or (INV if sin_plan else APPLE), t, "Miami")
        elif "ssigned to CEVA" in t or "reserved at CEVA" in t or "released to CEVA" in t:
            self.poner(c, estado, self.mas(D_TRAMITE), razon or APPLE, t, "CEVA")
        elif _COMPRADO.search(t) and "o be purchased" not in t:
            self.poner(c, estado, self.mas(D_CEVA), razon or EJEC, t, "CEVA")
        elif "o be purchased" in t and _partes(t) and k not in self.comprado and self.oh_ceva.get(_partes(t)[-1], 0) > 0:
            self.oh_ceva[_partes(t)[-1]] -= 1
            self.poner(c, estado, self.mas(D_TRAMITE), razon or INV, t, "CEVA")
        elif estado == "Waiting Intransit AWB" or "o be purchased" in t or "in transit" in bajo:
            return
        else:
            self.poner(c, estado, self.mas(D_TRAMITE), razon or INV, t or "Solution in progress.", "otra")

    def _avance(self, c, t) -> bool:
        """Lo que el equipo registró en la pantalla después del último reporte manda sobre lo que se había dicho."""
        compra = c.get("compra_miami") or {}
        if compra.get("proveedor") == CEVA and not _COMPRADO.search(t):
            self.poner(c, "Prepare to Ship", self.mas(D_CEVA), EJEC, f"Purchased from CEVA ({(compra.get('part') or c.get('assembly') or '').upper()}); delivery pending.", "CEVA")
            return True
        if c.get("aprobacion_cliente") == "FG" and c.get("compra_fg") == "Compra enviada" and "purchase order pending" in t:
            self.poner(c, "FG in Transit", self.eta_fg(c), EJEC, "FG approved; purchased, delivery pending.", "FG")
            return True
        if c.get("aprobacion_cliente") in ("WUR", "Upgrade") and re.search("pending approval|has not confirmed|quote to be sent", t):
            p = _partes(t)[0] if _partes(t) else (c.get("sku_reemplazo") or "Replacement")
            if c.get("css_linea"):
                texto = f"Approved; {p}: GSX line added, pending dispatch."
            elif c.get("apple_enviado"):
                texto = f"Approved, sent to ALAC; {p}: waiting for the GSX line."
            elif c.get("confirmacion_cliente") == "Aprobada":
                texto = f"Approved by the customer; {p}: ALAC request pending."
            else:
                return False
            self.poner(c, "Prepare to Ship", self.mas(D_TRAMITE), CONF, texto, "ALAC")
            return True
        return False

    def _por_resolver(self, c):
        """Líneas nuevas, las que dependen de una guía y las que perdieron su solución."""
        k, parte, previo = c["key_notif"], (c.get("assembly") or "").upper(), self.previo.get(c["key_notif"])
        propias = parse_tracking(c.get("comments_jenny"))        # la guía que Apple le puso; si no hay, la que se le había asignado
        heredadas = [] if propias else parse_tracking((previo or {}).get("observacion"))
        guia = propias[0] if propias else None
        prometida = next((g for g in heredadas if g in self.guias), None)
        en_guia = "Waiting Intransit AWB"
        comprada = self.comprado.get(k)
        original = self.previo.get(self.original.get(k) or "") or {}
        t = _MOVIDA.sub("", original.get("observacion") or "")
        if not previo and (salio := self.entrega(c, "")):
            return self.poner(c, "Dispatched", self.base, ING, f"{salio[0]} dispatched {_md(salio[2])}, delivery {salio[1]}.", "despachada")
        if self.reservado.get(parte, 0) > 0 and (k in self.original or (str(c.get("notifctn")), parte) in self.reemplazos):
            self.reservado[parte] -= 1
            return self.poner(c, "Prepare to Ship", self.base, ING, self._frase_stock(parte, reservado=True), "stock")
        if _COMPRADO.search(t) and "o be purchased" not in t:
            return self.poner(c, "Prepare to Ship", self.mas(D_CEVA), EJEC if "late" in t.lower() else APPLE, t, "CEVA")
        if comprada:
            return self.poner(c, "Prepare to Ship", self.mas(D_CEVA), EJEC, f"Purchased from CEVA ({comprada}); delivery pending.", "CEVA")
        if guia in self.guias or prometida:
            numero = guia if guia in self.guias else prometida
            pieza = parte if numero == guia else next(iter(_partes((previo or {}).get("observacion"))), parte)
            edd, a_ceva = self.guias[numero]
            for q in self.llegadas[pieza]:
                if q[1] == numero and self.llegadas[pieza][q] > 0:
                    self.llegadas[pieza][q] -= 1
                    break
            inicio = "In transit" if numero == guia else f"{pieza} in transit"
            return self.poner(c, en_guia, self.llegada(edd, a_ceva), APPLE, f"{inicio}{' to CEVA' if a_ceva else ''} ({numero}), EDD {_md(edd)}.", "guia")
        if x := self.tomar(parte, self.stock):
            return self.poner(c, "Prepare to Ship", self.base, ING, self._frase_stock(x), "stock")
        antes = f"Tracking {guia} not in KGB; " if guia else ""
        vienen = sorted((self.llegada(q[0], q[2]), q, x) for x in self.iguales(parte) for q, n in self.llegadas[x].items()
                        if n > 0 and q[0] >= self.hoy - timedelta(days=4))
        tarde = not vienen or vienen[0][0] > self.mas(D_TRAMITE)
        if tarde and (x := self.tomar(parte, self.oh_ceva)):
            return self.poner(c, en_guia if guia else "Prepare to Ship", self.mas(D_TRAMITE), APPLE if guia else INV, f"{antes}{x} available at CEVA, to be purchased.", "CEVA")
        if vienen and vienen[0][0] <= self.definir:
            eta, q, x = vienen[0]
            self.llegadas[x][q] -= 1
            return self.poner(c, en_guia, eta, APPLE, f"{antes}{'next arrival ' if guia else ''}{x} in transit{' to CEVA' if q[2] else ''} ({q[1]}), EDD {_md(q[0])}.", "guia")
        pedida = any(norm_part(x) in self.ctx.oo_pedidas or norm_part(x) in self.ctx.partes_en_camino for x in self.iguales(parte))
        falta = "solution pending from Apple." if c.get("option_jenny") == "To be Defined" else \
            "no stock; part on order with Apple." if pedida else "no stock, not on order; solution needed."
        antes = antes[:1].lower() + antes[1:]
        self.poner(c, "Quoting", self.definir, APPLE if guia or (pedida and c.get("option_jenny") != "To be Defined") else INV, f"To be defined: {antes}{falta}", "definir")

    # ------------------------------------------------------------ columnas
    def columnas(self, c) -> dict:
        k, p = c["key_notif"], self.plan[c["key_notif"]]
        previo = self.previo.get(k)
        apple, antes, eta, razon, texto = d(c.get("eta_jenny")), d((previo or {}).get("eta")), p["eta"], p["razon"], p["texto"]
        # La fecha prometida se respeta mientras sirva. La de una guía o de un stock siempre se vuelve a calcular con los archivos de hoy
        if antes and antes >= self.base and p["tipo"] != "guia" and self._mismo_plan(previo, p) and self.cal.is_business(antes):
            eta = antes
        if antes and eta != antes:
            texto += f" ETA moved from {_md(antes)} to {_md(eta)}."
        elif previo and previo["file_date"][:10] == iso(self.hoy) and _MOVIDA.sub("", previo["observacion"] or "").strip() == texto:
            texto = previo["observacion"]      # el mismo día se vuelve a sacar igual a como se envió
        atrasa = apple is None or eta > apple or bool(antes and eta > antes)
        if antes == eta and previo["razon"] and not atrasa:
            atrasa, razon = previo["file_date"][:10] == iso(self.hoy), previo["razon"]
        original = self.previo.get(self.original.get(k) or "")
        if previo and previo["motivo"]:
            motivo = previo["motivo"]
        elif p["tipo"] == "stock":
            motivo = SISTEMA_CAIDO
        elif original or (c.get("assembly") or "").upper() == LINEA_FG:
            notif = str(k).split("|")[0]
            motivo = (original or {}).get("motivo") or next((r["motivo"] for x, r in self.previo.items() if x.split("|")[0] == notif and r["motivo"]), None) or c.get("motivo")
        else:
            # Un posible Miss no se clasifica solo: queda en blanco y sale en las advertencias
            motivo = c.get("motivo") or (None if c.get("posible_miss") else c.get("motivo_sugerido"))
        return {"Ingram Status": p["estado"], "New ETA Ingram": iso(eta), "ETA Delay Reason": razon if atrasa else None,
                "Missed Reason": motivo, "Observations / Action Plan": texto}

    def _mismo_plan(self, previo, p) -> bool:
        definir = lambda t: (t or "").lower().startswith("to be defined")
        return previo["estado"] == p["estado"] and definir(previo["observacion"]) == definir(p["texto"])

    def advertencias(self, casos, filas) -> list:
        out = []
        for c in casos:
            p, notif = self.plan[c["key_notif"]], str(c.get("notifctn") or "").lstrip("0")
            if p["tipo"] == "stock" and self.hay_zros:
                partes = set(_partes(p["texto"])) | set(self.iguales((c.get("assembly") or "").upper()))
                suyas = [r for r in self.ordenes.get(notif, []) if r["part"] in partes]
                if not suyas:
                    self.avisos["sin_orden"].append(c["key_notif"])
                elif all(r["rechazo"] for r in suyas):
                    self.avisos["rechazada"].append(c["key_notif"])
            if c.get("finalizado") and p["estado"] != "Dispatched":
                self.avisos["sin_entrega"].append(c["key_notif"])
        lista = lambda ks: ", ".join(ks[:40]) + (f" y {len(ks) - 40} más" if len(ks) > 40 else "")
        for clave, texto in (("rechazada", "líneas con stock tienen la orden de SAP rechazada: necesitan una orden nueva"),
                             ("sin_orden", "líneas con stock no tienen orden en SAP para esa parte"),
                             ("sin_entrega", "líneas figuran como despachadas en la pantalla, pero no tienen entrega en el ZROS: siguen pendientes")):
            if self.avisos[clave]:
                out.append(f"{len(self.avisos[clave])} {texto}: {lista(self.avisos[clave])}.")
        if self.caido:
            out.append("IWM figura como caído (Administración → iwm_caido): lo que tiene stock sale como «system issue». Ponga 0 cuando se recupere.")
        minimo = d((self.ctx.settings.get("eta_desde") or "").strip() or None)
        if minimo and minimo > self.hoy:
            out.append(f"Ninguna ETA se propone antes del {minimo:%d/%m/%Y} (Administración → eta_desde).")
        if not self.hay_zros:
            out.append("Sin ZROS cargado no se puede marcar ninguna línea como Dispatched ni descontar lo que ya salió del inventario.")
        if self.ctx.inv_fecha is None:
            out.append("Sin inventario cargado no se sabe qué líneas tienen stock.")
        return out


def aplicar(conn, ctx, casos: list, filas: list) -> tuple:
    """Reescribe en `filas` las columnas de Ingram. Devuelve (se aplicó, advertencias)."""
    fuentes = datos(conn)
    if fuentes is None:
        return False, ["No se ha cargado el último reporte enviado a Apple (Cargas → «Último reporte a Apple»): el motivo, la solución y la ETA "
                       "salen solo de lo que hay en la pantalla."]
    from .reporte_ingram import BANDERA, bandera
    plan = Plan(ctx, fuentes)
    plan.armar(casos)
    for c, f in zip(casos, filas):
        f.update(plan.columnas(c))
        previo = plan.previo.get(c["key_notif"])
        if not c.get("soldto_apple") and previo and previo["soldto"]:
            f["Soldto"] = previo["soldto"]
        nueva, apple, creado = d(f["New ETA Ingram"]), d(c.get("eta_jenny")), d(c.get("created_on"))
        aging = (nueva - creado).days if creado else None
        f.update({"Diff ETA (Days)": (nueva - apple).days if apple else None, "Aging Repair (Ingram)": aging, "Last Updated": iso(ctx.today),
                  "FLAG Resolution (Ingram)": bandera(aging, c.get("option_jenny") == "To be Defined") if nueva else BANDERA["pendiente"]})
    return True, plan.advertencias(casos, filas)
