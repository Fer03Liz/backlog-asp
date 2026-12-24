"""Catálogos y parámetros por defecto del negocio."""

DEFAULT_SETTINGS = {
    "kgb_cust_ids": "1919847",         # cliente del KGB: Ingram Micro SAS (antes 460241, Anovo)
    "fr_tolerance_days": "2",          # atendido = despacho hasta ETA + N días
    "fr_tolerance_business": "0",      # 0 = días calendario, 1 = días hábiles (confirmar con la KAM)
    "exchange_codes": "OO",            # garantías que se pagan a precio exchange
    "despachado_grace_days": "3",      # días hábiles tras la ETA antes de avisar que sigue en el reporte
    "kam_alert_days": "2",             # días esperando a la KAM antes de alertar
    "oh_max_days": "1",                # días hábiles máximos de un OH sin despachar
    "email_transit_days": "0",         # 0 = en el correo solo llevan fecha los repuestos en bodega
    "precios_caida_max_pct": "20",     # la carga de precios se rechaza si trae más de este % menos partes que la actual
    "oo_transit_days": "22",           # Open Orders: días de Apple a Colombia después del Recovery ETA
    "miami_lead_days": "7",            # Miami: días desde la compra hasta la llegada (por defecto)
    "ceva_lead_days": "2",             # CEVA Colombia: días hábiles desde la compra hasta la llegada (por defecto)
    "ceva_cust_ids": "460241",         # clientes del KGB que son de CEVA (Anovo Colombia): lo que les llega hay que comprárselo a CEVA
    "reserva_vence_dias": "15",        # días calendario tras los que una reserva sin aprobación de la ACM se libera sola
    "eta_sin_fecha_dias": "10",        # cuando Apple no da ETA, la fecha estimada son N días hábiles desde hoy
    "miss_usuarios": "",               # usuarios (además del admin) que pueden clasificar un Posible Miss como «No inventory», separados por ;
    "acm_envio_automatico": "0",       # 1 = el sistema envía solo el correo a la ACM (requiere que TI habilite el envío)
    "cambio_solucion_dias": "10",      # en tránsito: con más de estos días hábiles de edad hay que cambiar de solución (0 = no avisa)
    "recepcion_hasta": "2026-12-28",   # último día que se recibe en bodega; avisa lo que llega después (hasta el 31/12 de ese año)
    "currency": "COP",
    "email_signature": "Equipo de Planeación ASP\nIngram Micro",
    "recordatorio_acm_dias": "2",      # días hábiles sin respuesta de la ACM antes de recordarle
    "recordatorio_cotizacion_dias": "2",   # días hábiles «En cotización» antes del recordatorio
    "recordatorio_cliente_dias": "2",  # días calendario sin confirmación del cliente antes de recordarle
    "cotizacion_email": "",            # a quién se le recuerdan las cotizaciones pendientes (varios separados por ;)
    "acm_email": "",                   # correo de la ACM para pedir aprobación de reemplazos (varios separados por ;)
    "logistica_email": "",             # jefe de logística: reserva en IWM el SKU de los reemplazos
    # Equipo de soporte de Apple que procesa los reemplazos (WUR, Upgrade, cambio de color y FG); Mariana va en copia
    "apple_soporte_email": "alac_upgrades@apple.com",
    "apple_soporte_cc": "mzomperomonte@apple.com",
}
SETTINGS_ENTEROS = {"fr_tolerance_days", "despachado_grace_days", "kam_alert_days", "oh_max_days",
                    "email_transit_days", "oo_transit_days", "miami_lead_days", "ceva_lead_days", "precios_caida_max_pct",
                    "reserva_vence_dias", "eta_sin_fecha_dias", "cambio_solucion_dias",
                    "recordatorio_acm_dias", "recordatorio_cotizacion_dias", "recordatorio_cliente_dias"}

ESTADOS = ["Nuevo", "En gestión", "En cotización", "En autorización", "Aprobado",
           "Esperando compra", "Compra enviada", "En tránsito por Miami",
           "Recibido", "Despachado", "Entregado", "Sin solución"]
# Pasos de la compra de un FG ya aprobado por la ACM (23-dic-2026): no aplican a WUR ni Upgrade.
ESTADOS_FG = ("Esperando compra", "Compra enviada")
# Nombres anteriores de los estados: la base los actualiza sola al arrancar (infrastructure/esquema.py).
ESTADOS_RENOMBRADOS = {"Cotización enviada": "En cotización", "Pendiente aprobación ACM": "En autorización"}
APROBACION_KAM = ["No requiere", "Pendiente", "Aprobada", "Rechazada"]
PROPUESTAS = ["", "Mantener", "FG", "Upgrade", "WUR", "Miami", "CEVA Colombia", "In Transit", "Sustituto", "Otra"]
# Proveedores a los que el equipo compra la pieza (se registran como compras en el detalle del caso). CEVA Colombia vende
# lo que tiene en su ONHAND y no requiere aprobación de Apple.
PROVEEDORES = ["Miami", "CEVA Colombia"]
# Segundos sin señal tras los cuales un caso abierto deja de considerarse en uso (la pantalla avisa cada ~40 s).
LOCK_SEGUNDOS = 120
# Reemplazos (solo WUR, Upgrade y FG): primero los aprueba la ACM; el Upgrade, además, lo confirma el cliente.
TIPOS_UPGRADE = ["Cambio de color", "Mayor almacenamiento", "Modelo superior"]
# Motivo por el que un caso entró (o sigue) en el backlog; lo confirma una persona, el sistema solo sugiere.
# Es exactamente la lista «Missed Reason» de la plantilla de Apple (columna AD del reporte de Jenny): así el reporte sale
# sin traducciones. La aprobación pendiente de la ACM no es un motivo: es un estado.
MOTIVOS = ["Demand_Increased / TSL < Demand", "Demand_Increased / TSL=0", "Logistics / Apple transportation",
           "Logistics / DC Apple", "No inventory / No inventory", "Systems / Parts substitution", "Systems / Shipment pending"]
# Motivos del catálogo anterior -> Missed Reason de Apple. Supply chain depende de si la parte ya viene en camino
# (se resuelve al migrar). Los dos últimos no tienen equivalente: el caso queda por clasificar y el valor viejo en la bitácora.
MOTIVOS_ANTERIORES = {"Pico de demanda": "Demand_Increased / TSL < Demand", "Demanda de un obsoleto": "Demand_Increased / TSL=0",
                      "Sin TSL": "Demand_Increased / TSL=0", "Miss (estaba en el TSL y no se pidió)": "No inventory / No inventory",
                      "Novedad de recepción": None, "Crédito (cuenta retenida)": None}
SUPPLY_CHAIN_ANTERIOR = "Supply chain"
# Por qué cambió la ETA Ingram: causa -> (ETA Delay Reason de la plantilla de Apple, frase en inglés para Observations)
ETA_ADELANTADA = "Se adelantó la fecha"
ETA_OTRA = "Otra (explicar)"
CAUSAS_ETA = {
    "ALAC se demoró en responder": ("Other (See Observations)", "waiting for ALAC response"),
    "La ACM se demoró en aprobar": ("Other (See Observations)", "waiting for ACM approval"),
    "El cliente se demoró en confirmar": ("Delay Customer Confirmation", "waiting for customer confirmation"),
    "La cotización se demoró": ("Delay Quote", "quotation delayed"),
    "La compra se demoró": ("Delay Execution Ingram", "purchase delayed"),
    "CEVA se demoró en despachar": ("Other (See Observations)", "CEVA Colombia shipment delayed"),
    "Miami se demoró en despachar": ("Other (See Observations)", "Miami shipment delayed"),
    "Apple se demoró en despachar": ("Delay Shipping Apple", "Apple shipment delayed"),
    "La guía llega después de lo previsto": ("Delay Shipping Apple", "in-transit shipment arrives later than expected"),
    "Demora en aduana": ("Customs / Import Delay", "customs delay"),
    "Ingram se demoró en despachar": ("Delay Shipping Ingram", "Ingram dispatch delayed"),
    "Apple no ha definido la solución": ("Other (See Observations)", "solution still to be defined by Apple"),
    ETA_ADELANTADA: ("Other (See Observations)", "date moved up"),
    ETA_OTRA: ("Other (See Observations)", "see Ingram comments"),
}
TEMAS = ["claro", "oscuro", "morado", "rosado"]
ROLES = ["admin", "supervisor", "comprador", "atencion", "logistica"]
# Roles de versiones anteriores: editor/lector pasan al rol de menor alcance; acm y tienda salen de la app (se desactivan).
ROLES_RENOMBRADOS = {"editor": "atencion", "lector": "atencion", "acm": "atencion", "tienda": "atencion"}
ROLES_DESACTIVADOS = ("acm", "tienda")
