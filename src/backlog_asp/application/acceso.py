"""Roles internos y qué puede hacer cada uno.

- admin: todo, incluida la administración (usuarios, parámetros, festivos, bitácora, cierre de fase).
- supervisor (bodega, logística y abastecimiento, y atención al cliente): gestiona casos, registra recepción y despacho,
  aprueba solicitudes de cambio de fechas protegidas y deshace tandas ajenas. Sin administración.
- comprador: gestiona casos y registra recepción y despacho, compras en Miami y CEVA, Open Orders y precios.
- atencion (servicio al cliente): hace la gestión del backlog (todo menos el motivo), es la encargada de los correos,
  carga los archivos y ve abastecimiento, indicadores y precios. No registra compras.
- logistica: solo ve la pestaña Reservas (sin precios) y marca lo reservado o liberado en IWM.
La ACM y las tiendas ya no entran a la app: sus vistas se publican en Power BI desde la tabla `caso_calculado`.
El control está en el servidor; la interfaz solo oculta lo que el rol no puede usar.
"""
ROLES_INTERNOS = ("admin", "supervisor", "comprador", "atencion", "logistica")
NOMBRES = {"admin": "Administrador", "supervisor": "Supervisor", "comprador": "Comprador", "atencion": "Atención al cliente", "logistica": "Logística"}

EDITORES = ("admin", "supervisor", "comprador", "atencion")   # casos, recepción, despacho, guías, tandas
COMPRAS = ("admin", "supervisor", "comprador")          # registrar compras en Miami y CEVA
MOTIVO = ("admin", "supervisor", "comprador")           # clasificar el motivo del backlog
APROBADORES = ("admin", "supervisor")                   # fechas protegidas, solicitudes de cambio y reabrir casos
FINALIZAN = ("admin", "supervisor", "atencion")         # finalizar un caso (la pieza ya salió)
CORREOS = ("admin", "supervisor", "atencion")           # registrar correos y actualizar datos de tiendas
CARGAS = {                                              # quién carga cada archivo
    "backlog": ("admin", "supervisor"),
    "kgb": ("admin", "supervisor", "comprador"),
    "openorders": ("admin", "supervisor", "comprador"),
    "inventario": ("admin", "supervisor"),
    "ceva": ("admin", "supervisor", "comprador"),
    "precios": ("admin", "comprador"),
    "preciosfg": ("admin", "comprador"),
    "sustitutos": ("admin", "comprador"),
    "shipto": ("admin", "supervisor", "atencion"),
    "tsl": ("admin", "supervisor", "comprador"),
    "abcno": ("admin", "supervisor", "comprador"),
    "zros": ("admin", "supervisor", "comprador"),
    "reporteapple": ("admin", "supervisor"),
    "seguimiento": ("admin", "supervisor", "comprador"),
}
LOGISTICA = ("admin", "supervisor", "logistica")        # confirmar reservas hechas en IWM
PRECIOS = ("admin", "supervisor", "comprador", "atencion")                 # precios, valor del backlog y exportación
ABASTECIMIENTO = ("admin", "supervisor", "comprador", "atencion")          # partes, KGB, Open Orders, inventario propio, compras, guías, indicadores
REPORTES = ("admin", "supervisor")                                         # reportes del SOW (Apple los penaliza si salen mal)
CAMPOS_PRECIO = ("precio", "tipo_precio", "precio_tienda", "precio_apple", "precios_especiales")
PESTANAS = {                                            # pestañas visibles por rol (el servidor valida cada petición)
    "admin": ["casos", "reservas", "guias", "partes", "ceva", "miami", "correos", "contactos", "indicadores", "reportes", "cargas", "admin", "usuario"],
    "supervisor": ["casos", "reservas", "guias", "partes", "ceva", "miami", "correos", "contactos", "indicadores", "reportes", "cargas", "usuario"],
    "comprador": ["casos", "guias", "partes", "ceva", "miami", "indicadores", "cargas", "usuario"],
    "atencion": ["casos", "guias", "partes", "ceva", "miami", "correos", "contactos", "indicadores", "cargas", "usuario"],
    "logistica": ["reservas", "usuario"],
}
INTERNOS = ROLES_INTERNOS


def permitido(role: str, method: str, path: str) -> bool:
    return role in ROLES_INTERNOS


for _k in CARGAS:                                       # atención al cliente carga todos los archivos
    if "atencion" not in CARGAS[_k]:
        CARGAS[_k] = (*CARGAS[_k], "atencion")


def puede_cargar(role: str, kind: str) -> bool:
    return role in CARGAS.get(kind, ())


def sin_precios(caso: dict, role: str) -> dict:
    """Quita los precios de un caso para los roles que no los ven."""
    if role in PRECIOS:
        return caso
    return {k: ({} if k == "precios_especiales" else None) if k in CAMPOS_PRECIO else v for k, v in caso.items()}


def perfil(role: str) -> dict:
    """Lo que cada rol puede hacer en pantalla (el servidor lo vuelve a validar en cada petición)."""
    return {"pestanas": PESTANAS.get(role, ["casos", "usuario"]), "ver_precios": role in PRECIOS, "ver_miami": role in ABASTECIMIENTO,
            "ver_reportes": role in REPORTES, "ver_abastecimiento": role in ABASTECIMIENTO,
            "puede_editar": role in EDITORES, "puede_comprar": role in COMPRAS, "puede_motivo": role in MOTIVO,
            "puede_comentar": role in ROLES_INTERNOS,
            "puede_aprobar": role in APROBADORES, "puede_finalizar": role in FINALIZAN, "puede_correos": role in CORREOS,
            "puede_administrar": role == "admin", "cargas": [k for k, r in CARGAS.items() if role in r]}


def comentarios(conn, user, key) -> list:
    sql = """SELECT m.id, m.username, m.at, m.text, m.visibilidad, u.role autor_rol
             FROM comments m LEFT JOIN users u ON u.id = m.user_id WHERE m.key_notif=? AND m.at>=? ORDER BY m.id DESC"""
    desde = conn.execute("SELECT value FROM settings WHERE [key]=?", ("golive_at",)).fetchone()
    return [dict(r) for r in conn.execute(sql, (key, desde["value"] if desde else ""))]
