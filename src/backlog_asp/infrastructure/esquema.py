"""Esquema de la base en SQL Server. Se crea solo al arrancar (tablas e índices que falten); nunca borra datos.

Tipos: las fechas se guardan como texto ISO (AAAA-MM-DD o AAAA-MM-DDTHH:MM:SS), igual que en la versión SQLite,
para que las comparaciones y el JSON de la API no cambien. La bitácora y los comentarios no se pueden editar ni
borrar (triggers INSTEAD OF).
"""
from datetime import datetime

from .. import config
from ..domain.calendario import today
from ..domain.catalogos import DEFAULT_SETTINGS, ESTADOS_RENOMBRADOS, ROLES, ROLES_DESACTIVADOS, ROLES_RENOMBRADOS

K = "NVARCHAR(100)"      # llaves y columnas con índice
T = "NVARCHAR(400)"      # texto corto
TX = "NVARCHAR(MAX)"     # texto libre y JSON
D = "NVARCHAR(30)"       # fechas en texto ISO
N = "FLOAT"

TABLAS = {
    "users": f"""id INT IDENTITY(1,1) PRIMARY KEY, username NVARCHAR(64) NOT NULL UNIQUE, full_name {T},
        pw_hash NVARCHAR(200) NOT NULL,
        role NVARCHAR(10) NOT NULL CONSTRAINT ck_users_role CHECK(role IN ('admin','supervisor','comprador','atencion','logistica')),
        active INT NOT NULL DEFAULT 1, failed_attempts INT NOT NULL DEFAULT 0, locked_until {D},
        must_change_pw INT NOT NULL DEFAULT 0, created_at {D} NOT NULL""",
    "sessions": f"""token_hash NVARCHAR(64) PRIMARY KEY, user_id INT NOT NULL REFERENCES [{{s}}].[users](id),
        csrf NVARCHAR(64) NOT NULL, created_at {D} NOT NULL, last_seen {D} NOT NULL, expires_at {D} NOT NULL""",
    "settings": "[key] NVARCHAR(64) PRIMARY KEY, value NVARCHAR(2000) NOT NULL",
    "loads": f"""id INT IDENTITY(1,1) PRIMARY KEY, kind NVARCHAR(20) NOT NULL, file_name {T}, file_hash {K} NOT NULL,
        file_date {D}, loaded_at {D} NOT NULL, user_id INT, [rows] INT, summary {TX}, CONSTRAINT uq_loads UNIQUE(kind, file_hash)""",
    "cases": f"""key_notif {K} PRIMARY KEY,
        notifctn {T}, line_item INT, assembly {T}, description {T}, created_on {D}, po_number {T}, ship_to {K},
        list_name {T}, material_desc {T}, serial_no {T}, warranty {T}, report_date {D}, product_family {T},
        repair_strategy {T}, product_description {T},
        option_jenny {T}, eta_jenny {D}, eta_first {D}, eta_changes INT NOT NULL DEFAULT 0,
        comments_jenny {TX}, notes_jenny {TX}, tracking {TX}, subs {TX},
        first_seen {D}, last_seen {D}, source_status NVARCHAR(20) NOT NULL DEFAULT 'abierto',
        closed_on {D}, close_reason {T}, reopened INT NOT NULL DEFAULT 0, oh_since {D},
        estado NVARCHAR(60) NOT NULL DEFAULT 'Nuevo', responsable {T},
        fecha_recepcion {D}, fecha_despacho {D}, fecha_objetivo {D}, fecha_comunicada {D}, novedad_despacho {TX},
        propuesta {T}, aprobacion_kam NVARCHAR(30) NOT NULL DEFAULT 'No requiere',
        kam_solicitado {D}, kam_respuesta {D}, updated_at {D}""",
    "case_history": f"""id INT IDENTITY(1,1) PRIMARY KEY, key_notif {K} NOT NULL, load_id INT, file_date {D},
        field {T} NOT NULL, old {TX}, new {TX}""",
    "snapshots": f"""file_date {D} NOT NULL, key_notif {K} NOT NULL, option_jenny {T}, eta_jenny {D},
        PRIMARY KEY(file_date, key_notif)""",
    "comments": f"""id INT IDENTITY(1,1) PRIMARY KEY, key_notif {K} NOT NULL, user_id INT, username NVARCHAR(64),
        at {D} NOT NULL, text {TX} NOT NULL, visibilidad NVARCHAR(20) NOT NULL DEFAULT 'interno'""",
    "audit_log": f"""id INT IDENTITY(1,1) PRIMARY KEY, at {D} NOT NULL, user_id INT, username NVARCHAR(64),
        action NVARCHAR(60) NOT NULL, target {T}, detail {TX}""",
    "kgb": f"""tracking {K}, delivery_id {T}, delivery_item {T}, poso {K}, poso_item {T}, prod_id {T}, prod_norm {K},
        prod_desc {T}, status {T}, current_event {T}, event_dt {D}, edd {D}, pgi_dt {D}, sla_ind {T}, issue {TX},
        qty {N}, cust_id {T}, ship_country {T}""",
    "kgb_ceva": f"""tracking {K}, delivery_id {T}, delivery_item {T}, poso {K}, poso_item {T}, prod_id {T}, prod_norm {K},
        prod_desc {T}, status {T}, current_event {T}, event_dt {D}, edd {D}, pgi_dt {D}, sla_ind {T}, issue {TX},
        qty {N}, cust_id {T}, ship_country {T}""",
    "prices": f"""part {K} PRIMARY KEY, part_norm {K}, description {T}, stocking {N}, exchange {N}, updated_at {D},
        battery {N}, display {N}, display_backglass {N}, backglass {N}, addon {N}""",
    "parts": f"""part {K} PRIMARY KEY, part_norm {K}, description {T}, product {T}, component_group {T},
        substitute {T}, updated_at {D}""",
    # Para sugerir el motivo del backlog: nivel del TSL por parte y clase ABCNO
    "tsl": f"part {K} PRIMARY KEY, part_norm {K}, nivel {N}, updated_at {D}",
    "abcno": f"part {K} PRIMARY KEY, part_norm {K}, clase NVARCHAR(4), updated_at {D}",
    "sustitutos": f"""part_norm {K} NOT NULL, sustituto {K} NOT NULL, sustituto_norm {K} NOT NULL, prioridad {T},
        programa {T}, descripcion {T}, origen {T}, updated_at {D}, PRIMARY KEY (part_norm, sustituto_norm)""",
    "shipto": f"""ship_to {K} PRIMARY KEY, name {T}, email NVARCHAR(1000), city {T}, updated_at {D},
        cc_email NVARCHAR(1000), cliente {T}""",
    "guide_arrivals": f"tracking {K} PRIMARY KEY, arrived_on {D} NOT NULL, user_id INT, at {D} NOT NULL",
    "holidays_extra": f"day {D} PRIMARY KEY, name {T}",
    "emails_log": f"id INT IDENTITY(1,1) PRIMARY KEY, at {D} NOT NULL, user_id INT, ship_to {K}, n_cases INT, keys {TX}",
    "open_orders": f"""sales_ord {K} NOT NULL, item {K} NOT NULL, file_date {D} NOT NULL,
        cust_num {T}, ref_web {T}, cust_po {T}, tipo {T}, plant {T}, entry_date {D}, req_date {D},
        part {T}, part_norm {K}, description {T}, ord_qty {N}, remaining_qty {N}, scheduled_qty {N},
        status {T}, bloqueo {T}, recovery_raw {TX}, recovery_date {D}, salida_est {D}, llegada_est {D},
        first_seen {D}, PRIMARY KEY(sales_ord, item)""",
    "open_order_history": f"""file_date {D} NOT NULL, sales_ord {K} NOT NULL, item {K} NOT NULL, part {T},
        part_norm {K}, remaining_qty {N}, status {T}, recovery_date {D}, salida_est {D},
        PRIMARY KEY(file_date, sales_ord, item)""",
    "inventario": f"part {T}, part_norm {K}, cantidad {N}, bodega {T}, descripcion {T}, file_date {D}",
    "inventario_history": f"file_date {D} NOT NULL, part_norm {K} NOT NULL, cantidad {N}, PRIMARY KEY(file_date, part_norm)",
    # Lista de precios de Finished Good (VPN comerciales), para cotizar.
    "fg_precios": f"part {K} PRIMARY KEY, descripcion {T}, precio {N}, lob {T}, file_date {D}",
    # Órdenes de venta de SAP (consolidado ZROS): qué tiene entrega y qué unidades siguen contadas en el on hand.
    "zros": f"""orden {K} NOT NULL, item {K} NOT NULL, notif {K}, material {K}, part {K}, part_norm {K}, cantidad {N},
        rechazo {T}, entrega {K}, entrega_fecha {D}, gi {N}, tienda {T}, file_date {D}""",
    # Último reporte que se envió a Apple (Backlog_Ingram_AAAA_MM_DD): es la base del siguiente.
    "reporte_previo": f"""key_notif {K} PRIMARY KEY, soldto {T}, estado {T}, eta {D}, razon {T}, motivo {T}, observacion {TX}, file_date {D}""",
    # Archivo SEGUIMIENTO BACKLOG: proveedor de cada FG, compras a CEVA y reemplazos (WUR y Upgrade).
    "seguimiento": f"tipo {K} NOT NULL, caso {K} NOT NULL, part {K}, proveedor {T}, estado {T}, file_date {D}",
    # ONHAND de CEVA Colombia: lo que CEVA tiene disponible para vendernos (no es inventario propio).
    "ceva_onhand": f"part {T}, part_norm {K}, disponible {N}, en_mano {N}, asignado {N}, descripcion {T}, file_date {D}",
    "miami_purchases": f"""id INT IDENTITY(1,1) PRIMARY KEY, key_notif {K} NOT NULL, part {T}, part_norm {K},
        cantidad {N} NOT NULL DEFAULT 1, fecha_compra {D} NOT NULL, eta {D}, po {T}, notas {TX},
        estado NVARCHAR(20) NOT NULL DEFAULT 'Comprada' CHECK(estado IN ('Comprada','Recibida','Cancelada')),
        fecha_estado {D}, motivo {TX}, oo_sales_ord {T}, oo_item {T}, origen NVARCHAR(40) NOT NULL DEFAULT 'manual',
        user_id INT, username NVARCHAR(64), created_at {D} NOT NULL, updated_at {D}""",
    "shipto_alias": f"""ship_to {K} PRIMARY KEY, ship_to_archivo {K} NOT NULL, origen NVARCHAR(60) NOT NULL,
        username NVARCHAR(64), at {D} NOT NULL""",
    "soldto": f"""numero INT NOT NULL PRIMARY KEY, nombre {T} NOT NULL, sap_id {T}, claves {T}, updated_at {D}""",
    "shipto_soldto": f"""ship_to {K} PRIMARY KEY, soldto INT NOT NULL, username NVARCHAR(64), at {D} NOT NULL""",
    "user_shipto": f"""user_id INT NOT NULL REFERENCES [{{s}}].[users](id), ship_to {K} NOT NULL,
        PRIMARY KEY(user_id, ship_to)""",
    "solicitudes_fecha": f"""id INT IDENTITY(1,1) PRIMARY KEY, key_notif {K} NOT NULL,
        campo NVARCHAR(30) NOT NULL CHECK(campo IN ('fecha_recepcion','fecha_despacho')),
        valor_actual {D}, valor_nuevo {D}, motivo {TX} NOT NULL,
        estado NVARCHAR(20) NOT NULL DEFAULT 'Pendiente' CHECK(estado IN ('Pendiente','Aprobada','Rechazada')),
        solicitado_por NVARCHAR(64), solicitado_at {D} NOT NULL, resuelto_por NVARCHAR(64), resuelto_at {D}, respuesta {TX}""",
    "notas_leidas": f"comment_id INT PRIMARY KEY, username NVARCHAR(64), at {D} NOT NULL",
    # Una fila por caso con lo que calcula la app (fechas, alertas, estado de la tienda). La lee Power BI.
    "caso_calculado": f"""key_notif {K} PRIMARY KEY, notificacion {T}, ship_to {K}, tienda {T}, parte {T}, descripcion {T},
        equipo {T}, creado {D}, source_status NVARCHAR(20), pendiente INT, estado {T}, estado_tienda {T},
        fecha_tienda {D}, fecha_tienda_tipo {T}, opcion {T}, eta_apple {D}, llegada_estimada {D}, llegada_fuente {T},
        despacho_posible {D}, fecha_recepcion {D}, fecha_despacho {D}, novedad_despacho {TX}, limite_fr {D},
        dias_limite INT, edad INT, nivel NVARCHAR(10), alertas INT, alertas_texto {TX}, prioridad INT, super_asp INT,
        propuesta {T}, aprobacion_kam {T}, tienda_email {T}, cerrado_el {D}, calculado_at {D} NOT NULL, finalizado {D}, eta_ingram {D}""",
    # Contactos de correo de cada tienda (Para o CC); se suman al correo del archivo de tiendas.
    "contactos": f"""id INT IDENTITY(1,1) PRIMARY KEY, ship_to {K} NOT NULL, nombre {T}, cargo {T},
        email NVARCHAR(254) NOT NULL, tipo NVARCHAR(10) NOT NULL DEFAULT 'Para' CHECK(tipo IN ('Para','CC')),
        activo INT NOT NULL DEFAULT 1, creado_por NVARCHAR(64), created_at {D} NOT NULL, updated_at {D},
        CONSTRAINT uq_contactos UNIQUE(ship_to, email)""",
    # Quién tiene un caso abierto en pantalla (se renueva cada ~40 s; vence a los 2 minutos sin señal).
    "case_locks": f"""key_notif {K} PRIMARY KEY, user_id INT NOT NULL, username NVARCHAR(64) NOT NULL, nombre {T},
        since {D} NOT NULL, heartbeat {D} NOT NULL""",
    # Borradores a la ACM ya descargados: se conservan hasta que alguien pulse «Borrar».
    "correos_guardados": f"""id INT IDENTITY(1,1) PRIMARY KEY, tipo NVARCHAR(20) NOT NULL, at {D} NOT NULL,
        username NVARCHAR(64), para NVARCHAR(1000), asunto {T}, cuerpo {TX}, casos {TX}, archivo {TX} NOT NULL""",
    "lotes": f"""id INT IDENTITY(1,1) PRIMARY KEY, at {D} NOT NULL, user_id INT, username NVARCHAR(64),
        cambios {TX} NOT NULL, casos {TX} NOT NULL, comentarios {TX}, deshecho_at {D}, deshecho_por NVARCHAR(64)""",
}
# Orden de creación (las llaves foráneas van después de users) y de borrado inverso.
ORDEN = list(TABLAS)

INDICES = [
    ("idx_cases_ship", "cases", "ship_to"), ("idx_cases_status", "cases", "source_status"),
    ("idx_hist_key", "case_history", "key_notif"), ("idx_comments_key", "comments", "key_notif"),
    ("idx_audit_at", "audit_log", "at"), ("idx_audit_target", "audit_log", "target, action"),
    ("idx_kgb_trk", "kgb", "tracking"), ("idx_kgb_prod", "kgb", "prod_norm"), ("idx_kgb_poso", "kgb", "poso"), ("idx_kgbceva_prod", "kgb_ceva", "prod_norm"),
    ("idx_prices_norm", "prices", "part_norm"), ("idx_parts_norm", "parts", "part_norm"),
    ("idx_oo_part", "open_orders", "part_norm"), ("idx_ooh_part", "open_order_history", "part_norm"),
    ("idx_inv_part", "inventario", "part_norm"), ("idx_ceva_part", "ceva_onhand", "part_norm"), ("idx_miami_key", "miami_purchases", "key_notif"),
    ("idx_miami_part", "miami_purchases", "part_norm"), ("idx_solicitudes_key", "solicitudes_fecha", "key_notif"),
    ("idx_zros_notif", "zros", "notif"), ("idx_zros_part", "zros", "part_norm"), ("idx_seguimiento_caso", "seguimiento", "caso"),
    ("idx_sessions_user", "sessions", "user_id"), ("idx_loads_kind", "loads", "kind, file_date"),
]

# Columnas agregadas después de crear la base: (tabla, columna, tipo). Se agregan solas al arrancar.
MIGRACIONES: list = [
    ("loads", "antes", TX),                               # backlog: lo que cambió la carga, para poder deshacerla
    ("cases", "novedad_despacho", TX), ("cases", "sku_reemplazo", T), ("users", "firma", TX),
    ("cases", "reemplazo_tipo", T),                       # motivo del Upgrade: color, almacenamiento o modelo superior
    ("cases", "confirmacion_cliente", "NVARCHAR(30)"),    # el cliente de la tienda confirma el Upgrade (vacío = no requiere)
    ("cases", "kam_enviado", D),                          # día en que se pidió la aprobación a la ACM por correo
    ("cases", "reserva_sku", T), ("cases", "reserva_at", D), ("cases", "reserva_por", "NVARCHAR(64)"),
    ("users", "tema", "NVARCHAR(20)"),                   # color de fondo que eligió la persona (catálogo TEMAS)
    ("cases", "motivo", "NVARCHAR(60)"),                  # motivo del backlog (catálogo MOTIVOS)
    ("cases", "motivo_auto", "NVARCHAR(60)"),             # lo que decidió el sistema al entrar el caso (no cambia)
    ("cases", "motivo_auto_at", D), ("cases", "motivo_auto_razon", "NVARCHAR(250)"),
    ("cases", "reserva_iwm", D),                          # día en que logística confirmó la reserva hecha en IWM
    ("cases", "reserva_correo", D),                       # día del correo al jefe de logística para reservar en IWM
    ("miami_purchases", "proveedor", "NVARCHAR(30)"),     # Miami (vacío, compras anteriores) o CEVA Colombia
    ("cases", "dispatch_id", "NVARCHAR(40)"),             # reparación de Apple (GSX), p. ej. G695280826: va en el correo a Apple
    ("cases", "apple_enviado", D),                        # día del correo a alac_upgrades con el reemplazo aprobado
    ("cases", "refund_enviado", D),                       # iPhone Duo: día del correo de reembolso a alac_css_escalations
    ("cases", "cliente_enviado", D),                      # día en que se le preguntó al cliente si acepta el reemplazo
    ("cases", "compra_fg", "NVARCHAR(30)"),               # compra del FG, en paralelo con ALAC (catálogo COMPRAS_FG)
    ("cases", "responsable_user", "NVARCHAR(64)"),        # usuario que empezó el caso: a él le llegan los avisos
    ("cases", "solucion_anterior", T), ("cases", "solucion_cambio_at", D),    # la solución que tenía y el día en que cambió
    ("cases", "miami_desde", D),                          # día en que el caso pasó a Miami
    ("cases", "nota_venta", "NVARCHAR(40)"),              # nota de venta en SAP
    ("cases", "venta_cancelada", D), ("cases", "venta_cancelada_por", "NVARCHAR(80)"),   # se canceló porque lo envía Miami
    ("cases", "css_linea", D),                            # día en que CSS agregó la parte nueva en la orden de GSX
    ("cases", "pns", D),                                  # día en que la parte original se marcó PNS (Part Not Shipped)
    ("cases", "sap_editado", D),                          # día en que se editó la nota de venta en SAP para despachar
    ("cases", "justificacion_subs", "NVARCHAR(500)"),     # Template Subs: por qué no es la opción de Apple
    ("cases", "cotizacion_desde", D),                     # día en que quedó «En cotización» (para el recordatorio)
    ("cases", "iwm_liberar", T),                          # SKU que logística debe liberar en IWM
    ("cases", "finalizado", D),                           # día en que la pieza salió de verdad; fecha_despacho es la comprometida
    ("cases", "finalizado_por", "NVARCHAR(64)"),
    ("caso_calculado", "finalizado", D),
    ("caso_calculado", "eta_ingram", D),                  # la ETA que se comunica: nunca queda en el pasado
    ("caso_calculado", "eta_anterior", D), ("caso_calculado", "eta_causa", "NVARCHAR(80)"), ("caso_calculado", "eta_detalle", "NVARCHAR(500)"),
    ("cases", "eta_ingram", D), ("cases", "eta_anterior", D), ("cases", "eta_causa", "NVARCHAR(80)"),   # último cambio de ETA y por qué
    ("cases", "eta_detalle", "NVARCHAR(500)"), ("cases", "eta_cambio_at", D),
    ("cases", "eta_manual", "INT"),                       # 1 = la fecha la puso una persona
    ("cases", "eta_edd", D),                              # entrega del tránsito (EDD del KGB) con la que se calculó la ETA Ingram
    ("cases", "soldto_apple", "NVARCHAR(40)"),            # Soldto que trae Apple en su archivo (no se cambia)
    ("tsl", "material", K),                               # número de SAP de la parte (para leer el informe de inventario de SAP)
    ("solicitudes_fecha", "causa", "NVARCHAR(80)"),       # causa del cambio de ETA que se pide
    ("soldto", "sin_casos", "INT"),                       # 1 = no debe haber tiendas con casos abiertos en este soldto (PowerMac)
]
# fecha_objetivo ("Fecha a comunicar") ya no se usa; la columna queda para no perder datos.

SOLO_LECTURA = [
    ("audit_log", "La bitácora es de solo lectura"),
    ("comments", "Los comentarios no se editan ni se borran"),
]


def _ddl(s: str) -> list:
    out = [f"IF SCHEMA_ID(N'{s}') IS NULL EXEC(N'CREATE SCHEMA [{s}]')"]
    for name in ORDEN:
        cols = TABLAS[name].replace("{s}", s)
        out.append(f"IF OBJECT_ID(N'[{s}].[{name}]', N'U') IS NULL CREATE TABLE [{s}].[{name}]({cols})")
    for idx, table, cols in INDICES:
        out.append(f"IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name=N'{idx}' AND object_id=OBJECT_ID(N'[{s}].[{table}]')) "
                   f"CREATE INDEX [{idx}] ON [{s}].[{table}]({cols})")
    for table, column, kind in MIGRACIONES:
        out.append(f"IF COL_LENGTH(N'[{s}].[{table}]', N'{column}') IS NULL ALTER TABLE [{s}].[{table}] ADD [{column}] {kind}")
    return out


def _triggers(s: str) -> list:
    # CREATE OR ALTER TRIGGER debe ir solo en su lote.
    return [f"CREATE OR ALTER TRIGGER [{s}].[{table}_solo_lectura] ON [{s}].[{table}] INSTEAD OF UPDATE, DELETE AS "
            f"BEGIN SET NOCOUNT ON; THROW 50001, N'{msg}', 1; END" for table, msg in SOLO_LECTURA]


def _migrar_roles(conn, s: str) -> None:
    """Roles nuevos (admin, supervisor, comprador, atención). Idempotente: no hace nada si ya está migrado."""
    hay = conn.execute(
        "SELECT 1 x FROM sys.check_constraints WHERE name = N'ck_users_role' AND parent_object_id = OBJECT_ID(?) "
        "AND definition LIKE N'%logistica%'", (f"[{s}].[users]",)).fetchone()
    if hay:
        return
    viejas = conn.execute(
        "SELECT name FROM sys.check_constraints WHERE parent_object_id = OBJECT_ID(?) AND definition LIKE N'%role%'",
        (f"[{s}].[users]",))
    for r in viejas:
        conn.execute(f"ALTER TABLE [{s}].[users] DROP CONSTRAINT [{r['name']}]")
    for antes in ROLES_DESACTIVADOS:                       # ACM y tiendas salen de la app: quedan inactivos
        conn.execute("UPDATE users SET active=0 WHERE role=?", (antes,))
    for antes, ahora in ROLES_RENOMBRADOS.items():
        conn.execute("UPDATE users SET role=? WHERE role=?", (ahora, antes))
    en = ", ".join(f"'{r}'" for r in ROLES)
    conn.execute(f"ALTER TABLE [{s}].[users] ADD CONSTRAINT ck_users_role CHECK(role IN ({en}))")
    conn.commit()


def migrar_motivos(ejecutar, ahora: str) -> None:
    """El motivo del backlog pasa a ser el «Missed Reason» de Apple (catalogos.MOTIVOS). Lo que se había clasificado con el
    catálogo anterior se traduce; lo que no tiene equivalente queda sin clasificar y el valor viejo en la bitácora.
    Supply chain: «Logistics / Apple transportation» si el caso era In Transit y «No inventory / No inventory» si no.
    Idempotente: solo toca los nombres del catálogo anterior."""
    import json
    from ..domain.catalogos import MOTIVOS_ANTERIORES, SUPPLY_CHAIN_ANTERIOR
    for viejo, nuevo in MOTIVOS_ANTERIORES.items():
        if nuevo is None:
            ejecutar("INSERT INTO audit_log(at, username, action, target, detail) SELECT ?, 'sistema', 'motivo_migrado', key_notif, ? "
                     "FROM cases WHERE motivo=?", (ahora, json.dumps({"antes": viejo, "ahora": None}, ensure_ascii=False), viejo))
            ejecutar("UPDATE cases SET motivo=NULL WHERE motivo=?", (viejo,))
        else:
            ejecutar("UPDATE cases SET motivo=? WHERE motivo=?", (nuevo, viejo))
            ejecutar("UPDATE cases SET motivo_auto=? WHERE motivo_auto=?", (nuevo, viejo))
    for columna in ("motivo", "motivo_auto"):
        ejecutar(f"UPDATE cases SET {columna}=CASE WHEN option_jenny='In Transit' THEN 'Logistics / Apple transportation' "
                 f"ELSE 'No inventory / No inventory' END WHERE {columna}=?", (SUPPLY_CHAIN_ANTERIOR,))


def migrar_finalizados(ejecutar, hoy: str) -> None:
    """Antes, tener fecha de despacho cerraba el caso. Ahora cierra «finalizado»: lo que ya figuraba como despachado o
    entregado con una fecha cumplida queda finalizado; un «Despachado» con fecha futura no había salido y se reabre.
    Idempotente: desde este cambio, todo caso Despachado o Entregado tiene «finalizado»."""
    ejecutar("UPDATE cases SET finalizado=fecha_despacho WHERE finalizado IS NULL AND fecha_despacho<=? "
             "AND estado IN ('Despachado','Entregado')", (hoy,))
    ejecutar("UPDATE cases SET estado=CASE WHEN fecha_recepcion IS NULL THEN ? ELSE ? END "
             "WHERE finalizado IS NULL AND estado IN ('Despachado','Entregado')", ("En gestión", "Recibido"))


def migrar_aprobados(ejecutar) -> None:
    """Estados del 27-dic-2026: «Aprobado» (y los de la compra del FG, que ahora van en compra_fg) se reemplazan por el paso en
    que va cada caso. Los casos de Miami abiertos entran a la lista de notas de venta por cancelar. Idempotente."""
    ejecutar("UPDATE cases SET compra_fg=estado WHERE compra_fg IS NULL AND estado IN ('Esperando compra','Compra enviada')", ())
    ejecutar("UPDATE cases SET estado=CASE WHEN css_linea IS NOT NULL THEN ? WHEN apple_enviado IS NOT NULL THEN ? "
             "WHEN confirmacion_cliente=? THEN ? WHEN cliente_enviado IS NOT NULL THEN ? ELSE ? END "
             "WHERE finalizado IS NULL AND aprobacion_kam=? AND estado IN ('Aprobado','Esperando compra','Compra enviada','En autorización')",
             ("Línea en GSX", "Esperando GSX", "Aprobada", "Por montar en ALAC", "Por aprobar cliente", "Aprobado por ACM", "Aprobada"))
    ejecutar("UPDATE cases SET miami_desde=first_seen WHERE miami_desde IS NULL AND source_status='abierto' "
             "AND (propuesta='Miami' OR (option_jenny='Miami' AND (propuesta IS NULL OR propuesta IN ('','Mantener'))))", ())


def sembrar_soldto(ejecutar, hoy: str) -> None:
    """Los soldto de Ingram (con su SAP ID) que aún no estén: lo que se edite en la pantalla no se pisa. Idempotente."""
    from ..domain.soldto import MAESTRO
    # El que no debe existir es PowerMac, no PCMAC (28-dic-2026): se apaga la marca que quedó sembrada en PCMAC. Solo
    # mientras PowerMac no esté creado, así corre una vez y lo que el admin decida después se respeta
    ejecutar("UPDATE soldto SET sin_casos=0 WHERE numero=7 AND sin_casos=1 "
             "AND NOT EXISTS (SELECT 1 FROM soldto WHERE UPPER(claves)='POWERMAC|POWER MAC' OR UPPER(nombre)='POWERMAC')")
    for numero, nombre, sap_id, claves, sin_casos in MAESTRO:
        # Tampoco se repite si alguien ya lo creó a mano con otro número: dos soldto con las mismas claves dejarían
        # sus tiendas sin soldto y el aviso no saldría
        ejecutar("INSERT INTO soldto(numero, nombre, sap_id, claves, updated_at) SELECT ?, ?, ?, ?, ? "
                 "WHERE NOT EXISTS (SELECT 1 FROM soldto WHERE numero=? OR UPPER(nombre)=UPPER(?) OR UPPER(claves)=UPPER(?))",
                 (numero, nombre, sap_id, claves, hoy, numero, nombre, claves))
        # Solo si nadie lo decidió todavía (NULL): lo que el admin ponga en la pantalla, incluso 0, no se pisa
        ejecutar("UPDATE soldto SET sin_casos=? WHERE numero=? AND sin_casos IS NULL", (sin_casos, numero))


def init_db(conn) -> None:
    """Crea el esquema, las tablas, índices y triggers que falten, y los parámetros por defecto."""
    if config.DB_ENGINE == "sqlite":                 # modo pruebas: las mismas tablas, escritas para SQLite
        from . import sqlite_pruebas
        return sqlite_pruebas.init_db(conn)
    s = config.DB_SCHEMA
    for sql in _ddl(s):
        conn.execute(sql)
    conn.commit()
    _migrar_roles(conn, s)
    for antes, ahora in ESTADOS_RENOMBRADOS.items():      # estados con nombre nuevo: idempotente
        conn.execute("UPDATE cases SET estado=? WHERE estado=?", (ahora, antes))
    migrar_motivos(conn.execute, datetime.now().isoformat(timespec="seconds"))
    migrar_finalizados(conn.execute, today().isoformat())
    migrar_aprobados(conn.execute)
    sembrar_soldto(conn.execute, today().isoformat())
    conn.commit()
    for sql in _triggers(s):
        conn.execute(sql)
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute("IF NOT EXISTS (SELECT 1 FROM settings WHERE [key]=?) INSERT INTO settings([key], value) VALUES(?, ?)",
                     (k, k, v))
    # Operación de Ingram: el cliente del KGB pasa de Anovo (460241) a Ingram. Solo si nadie lo había cambiado a mano.
    conn.execute("UPDATE settings SET value='1919847' WHERE [key]='kgb_cust_ids' AND value='460241'")
    conn.commit()


def drop_all(conn) -> None:
    """Borra el esquema completo. Solo para pruebas: se niega con cualquier esquema que no sea de pruebas."""
    if config.DB_ENGINE == "sqlite":
        from . import sqlite_pruebas
        return sqlite_pruebas.drop_all(conn)
    s = config.DB_SCHEMA
    if not s.startswith("backlog_test"):
        raise RuntimeError(f"drop_all solo se permite en esquemas de prueba (backlog_test*), no en '{s}'.")
    for table, _ in SOLO_LECTURA:
        conn.execute(f"IF OBJECT_ID(N'[{s}].[{table}_solo_lectura]', N'TR') IS NOT NULL DROP TRIGGER [{s}].[{table}_solo_lectura]")
    for name in reversed(ORDEN):
        conn.execute(f"IF OBJECT_ID(N'[{s}].[{name}]', N'U') IS NOT NULL DROP TABLE [{s}].[{name}]")
    conn.execute(f"IF SCHEMA_ID(N'{s}') IS NOT NULL EXEC(N'DROP SCHEMA [{s}]')")
    conn.commit()
