"""Foto de datos para enriquecer los casos, cargada una sola vez por petición (en un solo viaje a la base)."""
import json
from collections import Counter, defaultdict
from datetime import timedelta

from ..domain.calendario import Calendar, d, iso, today
from ..domain import soldto as regla_soldto
from ..domain.casos import enrich
from ..domain import sustitutos
from ..domain.partes import norm_part, leer_equipo
from . import ceva, inventario

_CONSULTAS = [
    ("settings", "SELECT [key], value FROM settings"),
    ("festivos", "SELECT day FROM holidays_extra"),
    ("kgb", "SELECT * FROM kgb"),
    ("backlog_primera", "SELECT MIN(file_date) m FROM loads WHERE kind='backlog'"),
    ("kgb_ceva", "SELECT tracking, prod_norm, edd, current_event, sla_ind, issue, status FROM kgb_ceva"),
    ("kgb_fecha", "SELECT TOP 1 file_date FROM loads WHERE kind='kgb' ORDER BY file_date DESC, id DESC"),
    ("prices", "SELECT * FROM prices"),
    ("parts", "SELECT * FROM parts"),
    ("fg", "SELECT part, descripcion, precio FROM fg_precios"),
    ("sustitutos", "SELECT part_norm, sustituto, sustituto_norm, prioridad FROM sustitutos ORDER BY prioridad"),
    ("arrivals", "SELECT tracking, arrived_on FROM guide_arrivals"),
    ("shipto", "SELECT * FROM shipto"),
    ("alias", "SELECT ship_to, ship_to_archivo FROM shipto_alias"),
    ("soldto", "SELECT numero, nombre, sap_id, claves, sin_casos FROM soldto ORDER BY numero"),
    ("soldto_tienda", "SELECT ship_to, soldto FROM shipto_soldto"),
    ("miami", "SELECT * FROM miami_purchases WHERE estado='Comprada' ORDER BY id"),
    ("oo_llegada", "SELECT part_norm, MIN(llegada_est) m FROM open_orders WHERE llegada_est IS NOT NULL GROUP BY part_norm"),
    ("inv_fecha", "SELECT MAX(file_date) m FROM loads WHERE kind='inventario'"),
    ("oo_fecha", "SELECT MAX(file_date) m FROM loads WHERE kind='openorders'"),
    ("oo_pedidas", "SELECT DISTINCT part_norm FROM open_orders WHERE remaining_qty>0"),
    ("inv", """SELECT part_norm, SUM(cantidad) q, MAX(part) part, MAX(descripcion) descripcion FROM inventario
               WHERE COALESCE(bodega, '')<>COALESCE((SELECT value FROM settings WHERE [key]='bodega_reservas'), '1200') GROUP BY part_norm"""),
    ("inv_reservas", """SELECT part_norm, SUM(cantidad) q FROM inventario
                        WHERE bodega=(SELECT value FROM settings WHERE [key]='bodega_reservas') GROUP BY part_norm"""),
    ("inv_carga", "SELECT TOP 1 summary FROM loads WHERE kind='inventario' ORDER BY file_date DESC, id DESC"),
    ("zros_sin_salida", """SELECT part_norm, SUM(cantidad) q FROM zros
                           WHERE entrega IS NOT NULL AND COALESCE(gi, 0)=0 AND rechazo IS NULL GROUP BY part_norm"""),
    ("reservas", "SELECT reserva_sku FROM cases WHERE reserva_sku IS NOT NULL AND source_status='abierto' AND finalizado IS NULL"),
    ("inv_pendientes", """SELECT key_notif, assembly, option_jenny, eta_jenny, created_on, repair_strategy, reserva_sku, tracking
                          FROM cases WHERE source_status='abierto' AND finalizado IS NULL AND fecha_recepcion IS NULL"""),
    ("tsl", "SELECT part, part_norm, nivel FROM tsl"),
    ("abcno", "SELECT part, part_norm, clase FROM abcno"),
    ("ceva_fecha", "SELECT MAX(file_date) m FROM loads WHERE kind='ceva'"),
    ("ceva", "SELECT part_norm, SUM(disponible) q FROM ceva_onhand GROUP BY part_norm"),
]


class Context:
    def sustitutos(self, pnorm: str) -> list:
        """Sustitutos oficiales de una parte (norm), encadenados: [{parte, norm, prioridad, nivel, via}].

        Solo salen del listado oficial de Apple (SOW 6.1.8): sin listado cargado no hay sustitutos, y el sustituto
        del Parts Data no se usa nunca. El listado vale en los dos sentidos y se encadena (ver domain/sustitutos):
        todos los sustitutos de un primario se sustituyen entre sí y a los sustitutos de cada uno."""
        cadenas = self.__dict__.setdefault("_cadenas", {})
        if pnorm not in cadenas:
            cadenas[pnorm] = sustitutos.encadenar(self.sust_por_parte, pnorm)
        return cadenas[pnorm]

    def soldto_de(self, ship_to, nombre=None) -> dict | None:
        """{numero, nombre, sap_id} del soldto de la tienda, o None si no se puede decidir sin adivinar."""
        clave = (ship_to, nombre)
        if clave not in self._soldto_cache:
            nombres = [n for n in (nombre, (self.shipto.get(ship_to) or {}).get("name")) if n]
            numero = regla_soldto.resolver(nombres, list(self.soldtos.values()), self.soldto_manual.get(ship_to))
            self._soldto_cache[clave] = self.soldtos.get(numero)
        return self._soldto_cache[clave]

    def descripcion(self, parte):
        """Descripción del número de parte según los maestros: primero el número exacto (con su prefijo) y luego sin él."""
        exacta, n = str(parte or "").strip().upper(), norm_part(parte)
        for fuente, llave in ((self.prices, exacta), (self.parts, exacta), (self.kgb_desc, exacta), (self.inv_desc, exacta),
                              (self.prices_norm, n), (self.parts_norm, n), (self.kgb_desc, n), (self.inv_desc, n),
                              (self.fg_desc, exacta)):
            fila = fuente.get(llave)
            texto = fila.get("description") if isinstance(fila, dict) else fila
            if texto:
                return texto
        return None

    def __init__(self, conn):
        f = dict(zip((k for k, _ in _CONSULTAS), conn.select_many([(sql, ()) for _, sql in _CONSULTAS])))
        self.settings = {r["key"]: r["value"] for r in f["settings"]}
        self.today = today()
        self.cal = Calendar(r["day"] for r in f["festivos"])
        self.tol = int(self.settings.get("fr_tolerance_days", "2"))
        self.tol_business = self.settings.get("fr_tolerance_business", "0") == "1"
        self.grace = int(self.settings.get("despachado_grace_days", "3"))
        self.kam_days = int(self.settings.get("kam_alert_days", "2"))
        self.oh_max = int(self.settings.get("oh_max_days", "1"))
        self.dias_cambio = int(self.settings.get("cambio_solucion_dias", "10"))
        self.recepcion_hasta = d((self.settings.get("recepcion_hasta") or "").strip() or None)
        self.exchange_codes = {c.strip().upper() for c in self.settings.get("exchange_codes", "OO").split(",") if c.strip()}
        self.currency = self.settings.get("currency", "USD")

        self.kgb_by_trk = defaultdict(list)
        self.kgb_by_part = {}
        for r in f["kgb"]:
            r = dict(r)
            if r["tracking"]:
                self.kgb_by_trk[r["tracking"]].append(r)
            p = self.kgb_by_part.setdefault(r["prod_norm"], {"qty": 0.0, "edd": None, "guides": set()})
            p["qty"] += r["qty"] or 0
            if r["edd"] and (p["edd"] is None or r["edd"] < p["edd"]):
                p["edd"] = r["edd"]
            if r["tracking"]:
                p["guides"].add(r["tracking"])
        # Guías que viajan con cliente CEVA Colombia (Anovo): no entran al cruce de partes, solo a «guía por reportar»
        self.kgb_ceva_by_trk = defaultdict(list)
        for r in f["kgb_ceva"]:
            if r["tracking"]:
                self.kgb_ceva_by_trk[r["tracking"]].append(dict(r))
        # Partes que Apple ya despachó hacia Ingram o CEVA Colombia (para el motivo). «Ship Backlog» todavía no salió
        self.partes_en_camino = {r["prod_norm"] for r in (*f["kgb"], *f["kgb_ceva"])
                                 if r["prod_norm"] and (r["status"] or "").strip().lower() != "ship backlog"}
        self.kgb_desc = {}
        for r in f["kgb"]:
            if r["prod_desc"]:
                self.kgb_desc.setdefault((r["prod_id"] or "").strip().upper(), r["prod_desc"])
                self.kgb_desc.setdefault(r["prod_norm"], r["prod_desc"])
        self.kgb_date = f["kgb_fecha"][0]["file_date"] if f["kgb_fecha"] else None
        # El archivo de backlog es acumulativo: lo que ya estaba en el primero se ve «nuevo» ese día aunque entró antes
        self.backlog_primera = f["backlog_primera"][0]["m"] if f["backlog_primera"] else None
        self.oo_fecha = f["oo_fecha"][0]["m"] if f["oo_fecha"] else None
        self.oo_pedidas = {r["part_norm"] for r in f["oo_pedidas"]}

        self.prices, self.prices_norm = {}, {}
        for r in f["prices"]:
            self.prices[r["part"]] = dict(r)
            self.prices_norm.setdefault(r["part_norm"], dict(r))
        self.fg = {r["part"]: dict(r) for r in f["fg"]}
        self.fg_desc = {k: v["descripcion"] for k, v in self.fg.items()}
        self.parts = {r["part"]: dict(r) for r in f["parts"]}
        self.parts_norm = {}
        for p in self.parts.values():
            self.parts_norm.setdefault(p["part_norm"], p)
        # Listado oficial de sustitutos (R1, R2...): única fuente de sustitutos (SOW 6.1.8)
        self._cadenas = {}
        self.sust_por_parte = sustitutos.vecinos((r["part_norm"], r["sustituto"], r["sustituto_norm"], r["prioridad"])
                                                 for r in f["sustitutos"])
        self.primarios = defaultdict(set)              # sustituto -> primarios de los que es variante
        for r in f["sustitutos"]:
            self.primarios[r["sustituto_norm"]].add(r["part_norm"])
        self.lista_oficial = bool(f["sustitutos"])
        self.arrivals = {r["tracking"]: r["arrived_on"] for r in f["arrivals"]}

        # Tiendas: las del backlog asociadas por nombre toman los datos de la tienda de Ingram
        self.shipto = {r["ship_to"]: dict(r) for r in f["shipto"]}
        for r in f["alias"]:
            if r["ship_to"] not in self.shipto and r["ship_to_archivo"] in self.shipto:
                self.shipto[r["ship_to"]] = {**self.shipto[r["ship_to_archivo"]], "ship_to": r["ship_to"],
                                             "asociada_a": r["ship_to_archivo"]}

        # Soldto (cliente de Ingram y su SAP ID): la asignación manual manda; si no, el nombre de la tienda decide
        self.soldtos = {r["numero"]: dict(r) for r in f["soldto"]}
        self.soldto_manual = {r["ship_to"]: r["soldto"] for r in f["soldto_tienda"]}
        self._soldto_cache = {}

        self.inv_desc = {}
        for r in f["inv"]:
            if r["descripcion"]:
                self.inv_desc[r["part_norm"]] = self.inv_desc[(r["part"] or "").strip().upper()] = r["descripcion"]

        # Compras en Miami activas por caso y llegada estimada de Open Orders por parte
        self.miami_lead = int(self.settings.get("miami_lead_days", "7"))
        self.miami = {r["key_notif"]: dict(r) for r in f["miami"]}
        self.oo_llegada = {r["part_norm"]: r["m"] for r in f["oo_llegada"]}

        # Inventario propio repartido entre los casos pendientes
        self.inv_fecha = f["inv_fecha"][0]["m"] if f["inv_fecha"] else None
        self.inv_por_parte, self.inv_asignado, self.inv_libre, self.inv_reservas = {}, {}, {}, {}
        self.inv_sin_descontar = False
        pendientes = [dict(r) for r in f["inv_pendientes"]]
        if self.inv_fecha:
            self.inv_por_parte = {r["part_norm"]: r["q"] for r in f["inv"]}
            self.inv_reservas = {r["part_norm"]: r["q"] or 0 for r in f["inv_reservas"]}
            # SAP sigue contando en «Unrestricted» lo que ya tiene entrega y no tiene salida contable: esas unidades ya no están
            carga = json.loads((f["inv_carga"][0]["summary"] if f["inv_carga"] else None) or "{}")
            self.inv_sin_descontar = bool(carga.get("sin_descontar"))
            if self.inv_sin_descontar:
                for r in f["zros_sin_salida"]:
                    if r["part_norm"] in self.inv_por_parte:
                        self.inv_por_parte[r["part_norm"]] = max(0, self.inv_por_parte[r["part_norm"]] - (r["q"] or 0))
            self.inv_asignado = inventario.asignar(self, pendientes)
            # Lo que queda libre una vez repartido: un caso sin unidad no debe ver como disponible lo que ya es de otro
            tomadas = Counter(x["parte"] for x in self.inv_asignado.values())
            self.inv_libre = {p: max(0, int(q or 0) - tomadas[p]) for p, q in self.inv_por_parte.items()}
        # Equipos con color que siguen libres (sin reserva ni caso asignado): para sugerir el cambio de color
        ocupadas = Counter(norm_part(r["reserva_sku"]) for r in f["reservas"])
        ocupadas.update(x["parte"] for x in self.inv_asignado.values() if x["via"] != "reserva")
        self.equipos_libres = []
        if self.inv_fecha:
            for r in f["inv"]:
                libres = int((r["q"] or 0) - ocupadas[r["part_norm"]])
                equipo = leer_equipo(r["descripcion"]) if libres > 0 else None
                if equipo:
                    self.equipos_libres.append({"parte": (r["part"] or "").strip().upper(), "norm": r["part_norm"],
                                                "descripcion": r["descripcion"], "libres": libres, "equipo": equipo})

        # TSL y ABCNO para sugerir el motivo del backlog: por parte exacta y, si no, sin el prefijo regional
        self.tsl, self.abc = {}, {}
        for r in f["tsl"]:
            self.tsl[r["part"].upper()] = r["nivel"] or 0
            self.tsl[r["part_norm"]] = max(self.tsl.get(r["part_norm"], 0), r["nivel"] or 0)
        for r in f["abcno"]:
            self.abc[r["part"].upper()] = r["clase"]
            self.abc.setdefault(r["part_norm"], r["clase"])

        # ONHAND de CEVA Colombia (lo que nos puede vender), repartido entre los casos que no tienen otra salida
        self.ceva_fecha = f["ceva_fecha"][0]["m"] if f["ceva_fecha"] else None
        self.ceva_por_parte = ceva.disponible_por_parte(f["ceva"], self.miami.values(), self.ceva_fecha) if self.ceva_fecha else {}
        self.ceva_asignado = ceva.asignar(self, pendientes) if self.ceva_por_parte else {}
        self.ceva_lead = int(self.settings.get("ceva_lead_days", "2"))



def con_eta(casos: list, ctx) -> list:
    from . import eta                              # aquí y no arriba: eta usa correos, que importa este módulo
    return eta.con_eta(casos, ctx)


def load_cases(conn, ctx: Context, include_closed: bool = False, closed_days: int = 45) -> list:
    if include_closed:
        since = iso(ctx.today - timedelta(days=closed_days))
        rows = conn.execute("SELECT * FROM cases WHERE source_status='abierto' OR closed_on >= ?", (since,))
    else:
        rows = conn.execute("SELECT * FROM cases WHERE source_status='abierto'")
    out = con_eta([enrich(dict(r), ctx) for r in rows], ctx)
    out.sort(key=lambda x: x["prioridad"])
    return out
