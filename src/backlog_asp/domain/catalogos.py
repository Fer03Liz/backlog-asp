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
    # Reporte a Apple (application/reporte_apple.py)
    "iwm_caido": "1",                  # 1 = IWM caído: lo que tiene stock y no se despachó sale como «system issue»
    "eta_desde": "2027-01-05",         # primera ETA que se propone mientras no haya despachos normales (vacío = sin mínimo)
    "eta_definir_dias": "15",          # líneas sin solución («To be defined»): ETA a N días hábiles
    "bodega_reservas": "1200",         # bodega de SAP con los reemplazos reservados: no se reparte a otros casos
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
    "recordatorio_gsx_dias": "2",      # días hábiles desde el correo a ALAC sin la línea nueva en GSX antes de reclamar
    "cotizacion_email": "",            # a quién se le recuerdan las cotizaciones pendientes (varios separados por ;)
    "acm_email": "",                   # correo de la ACM para pedir aprobación de reemplazos (varios separados por ;)
    "logistica_email": "",             # jefe de logística: reserva en IWM el SKU de los reemplazos
    # Equipo de soporte de Apple que procesa los reemplazos (WUR, Upgrade, cambio de color y FG); Mariana va en copia
    "apple_soporte_email": "alac_upgrades@apple.com",
    "apple_soporte_cc": "mzomperomonte@apple.com",
    # Reembolso de iPhone Duo (V68): Customer Relations. No es el mismo buzón de los reemplazos
    "refund_email": "alac_css_escalations@apple.com",
    "refund_cc": "jgarnica@apple.com; mlarranaga@apple.com",
}
SETTINGS_ENTEROS = {"fr_tolerance_days", "despachado_grace_days", "kam_alert_days", "oh_max_days",
                    "email_transit_days", "oo_transit_days", "miami_lead_days", "ceva_lead_days", "precios_caida_max_pct",
                    "reserva_vence_dias", "eta_sin_fecha_dias", "eta_definir_dias", "cambio_solucion_dias",
                    "recordatorio_acm_dias", "recordatorio_cotizacion_dias", "recordatorio_cliente_dias", "recordatorio_gsx_dias"}

# Camino de un WUR, Upgrade o FG (27-dic-2026). El sistema lo mueve solo con cada paso que se registra (domain/seguimiento.py).
EN_AUTORIZACION, APROBADO_ACM, POR_CLIENTE, POR_ALAC, ESPERA_GSX, EN_GSX = FLUJO = (
    "En autorización", "Aprobado por ACM", "Por aprobar cliente", "Por montar en ALAC", "Esperando GSX", "Línea en GSX")
NUEVA_SOLUCION = "Nueva solución"     # la solución del caso cambió por otra: hay que hacerle el seguimiento a la nueva
ESTADOS = ["Nuevo", "En gestión", NUEVA_SOLUCION, "En cotización", *FLUJO, "En tránsito por Miami",
           "Recibido", "Despachado", "Entregado", "Sin solución"]
# Compra de un FG ya aprobado por la ACM: va en paralelo con ALAC, en su propio campo (cases.compra_fg). Sin la compra
# y sin la línea en GSX, el FG no se despacha.
COMPRAS_FG = ("Esperando compra", "Compra enviada", "No requiere compra")
COMPRA_LISTA = ("Compra enviada", "No requiere compra")
# Quién cierra un caso que sale del backlog de Apple sin que nadie lo finalice (cases.finalizado_por)
CIERRE_AUTO, CIERRE_MIAMI = "Sistema (salió del backlog)", "Miami (salió del backlog)"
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
# Por qué cambió la ETA Ingram: causa -> (ETA Delay Reason de la plantilla de Apple, frase en inglés para Observations).
# Lista corta a propósito (Ferxxo, 23-dic-2026): toda ETA que se atrasa lleva una de estas; «Other» no se usa. El quién
# (ALAC, ACM, cliente, Miami, aduana…) va en el detalle. La lista de Apple no tiene CEVA: su demora va con la del transporte.
CAUSAS_ETA = {
    "El tránsito movió la entrega": ("Delay Shipping Apple", "delivery date moved in transit"),
    "CEVA se demoró en entregar": ("Delay Shipping Apple", "CEVA delivery delay"),
    "La compra se demoró": ("Delay Execution Ingram", "late purchase"),
    "Ingram se demoró en despachar": ("Delay Shipping Ingram", "Ingram dispatch delayed"),
    "El proveedor del FG no ha entregado": ("Delay Supplier FGs", "FG supplier has not delivered"),
    "Aprobación o cotización pendiente": ("Delay Customer Confirmation", "approval pending (ALAC, ACM or customer)"),
    "Sin inventario, en busca de solución": ("No Inventory", "no inventory; solution being defined"),
}
ETA_ADELANTADA = "Se adelantó la fecha"          # no es un atraso: la pone el sistema y no lleva ETA Delay Reason
TEMAS = ["claro", "oscuro", "morado", "rosado"]
ROLES = ["admin", "supervisor", "comprador", "atencion", "logistica"]
# Roles de versiones anteriores: editor/lector pasan al rol de menor alcance; acm y tienda salen de la app (se desactivan).
ROLES_RENOMBRADOS = {"editor": "atencion", "lector": "atencion", "acm": "atencion", "tienda": "atencion"}
ROLES_DESACTIVADOS = ("acm", "tienda")
