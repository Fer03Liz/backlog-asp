"""Guías por reportar, para el panel de avisos: una guía con EDD cuyo estado en el KGB no es oportuno («Ship No Pickup» o
fuera de SLA) y que todavía espera algún caso abierto. Es la misma regla de la pestaña Guías y de la alerta
GUIA_POR_REPORTAR de cada caso (domain/casos.py::motivo_reporte), pero sin cargar la foto completa de datos, porque los
avisos se consultan en cada pantalla."""
import json
from collections import defaultdict

from ..domain.casos import motivo_reporte

# Solo las líneas que por sí solas obligan a reportar la guía: el resultado de motivo_reporte es el mismo que con todas
_NO_OPORTUNA = ("edd IS NOT NULL AND edd<>'' AND (LOWER(LTRIM(RTRIM(COALESCE(status,''))))='ship no pickup' "
                "OR LOWER(COALESCE(sla_ind,'')) LIKE '%out%')")
_CONSULTAS = [
    ("SELECT key_notif, assembly, list_name, tracking FROM cases "
     "WHERE source_status='abierto' AND finalizado IS NULL AND tracking IS NOT NULL AND tracking<>'[]'", ()),
    (f"SELECT tracking, edd, status, sla_ind FROM kgb WHERE tracking IS NOT NULL AND {_NO_OPORTUNA}", ()),
    (f"SELECT tracking, edd, status, sla_ind FROM kgb_ceva WHERE tracking IS NOT NULL AND {_NO_OPORTUNA}", ()),
]


def listar(conn) -> list:
    """[{guia, destino, motivo, edd, casos, partes, tiendas}] de las guías por reportar, la de EDD más próxima primero."""
    casos, ingram, ceva = conn.select_many(_CONSULTAS)
    filas = {"Ingram": defaultdict(list), "CEVA": defaultdict(list)}
    for destino, rows in (("Ingram", ingram), ("CEVA", ceva)):
        for r in rows:
            filas[destino][r["tracking"]].append(r)
    agg = {}
    for c in casos:
        for tk in json.loads(c["tracking"] or "[]"):
            destino = "Ingram" if tk in filas["Ingram"] else ("CEVA" if tk in filas["CEVA"] else None)
            if not destino:
                continue
            g = agg.setdefault(tk, {"guia": tk, "destino": destino, "casos": 0, "partes": set(), "tiendas": set()})
            g["casos"] += 1
            g["partes"].add(c["assembly"])
            g["tiendas"].add(c["list_name"])
    out = []
    for tk, g in agg.items():
        rows = filas[g["destino"]][tk]
        out.append({**g, "motivo": motivo_reporte(rows), "edd": min(r["edd"] for r in rows if r["edd"]),
                    "partes": sorted(p for p in g["partes"] if p), "tiendas": len(g["tiendas"])})
    return sorted(out, key=lambda g: (g["edd"], g["guia"]))
