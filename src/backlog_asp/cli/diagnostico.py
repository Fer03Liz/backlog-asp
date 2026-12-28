"""Diagnóstico del tablero en el servidor, para TI. No cambia datos de negocio.

Uso, en la carpeta de la app y con el .env del servidor:
    poetry run backlog-diagnostico
    (o bien:  .venv\\Scripts\\python -m backlog_asp.cli.diagnostico)

Muestra el resultado y lo guarda en data/logs/diagnostico_AAAAMMDD_HHMM.txt para enviarlo. Revisa:
1. Versión: el código en disco y con cuál arrancó la app que está abierta (http://127.0.0.1:<puerto>/api/version).
   Si no coinciden, la app sigue corriendo con el código anterior y hay que reiniciarla: es la causa típica de
   «fallan algunas consultas y la pantalla tiene errores» después de un git pull.
2. Conexión y permisos del usuario de SQL Server sobre el esquema (crear tablas y columnas al arrancar requiere ALTER).
3. Tablas y columnas que faltan frente a esta versión, con el DDL para que un DBA las cree si la app no pudo.
4. Las funciones de la app que leen la base (casos, detalle, correos, indicadores, abastecimiento, reportes...), con la
   traza si alguna falla. Lo único que escribe es la tabla calculada de Power BI (caso_calculado), como la app cada
   pocos segundos; todo lo demás se deshace al final.
"""
import json
import sys
import traceback
import urllib.error
import urllib.request
from datetime import datetime

from .. import config, version

USUARIO = {"id": 0, "username": "diagnostico", "full_name": "Diagnóstico", "role": "admin", "firma": ""}
_RESTRICCIONES = ("CONSTRAINT", "PRIMARY", "UNIQUE", "CHECK", "FOREIGN")


class Informe:
    def __init__(self):
        self.lineas, self.fallas = [], 0

    def __call__(self, texto=""):
        print(texto)
        self.lineas.append(texto)

    def ok(self, que, detalle=""):
        self(f"  [OK]    {que}{f': {detalle}' if detalle else ''}")

    def falla(self, que, detalle=""):
        self.fallas += 1
        self(f"  [FALLA] {que}{f': {detalle}' if detalle else ''}")

    def aviso(self, que, detalle=""):
        self(f"  [AVISO] {que}{f': {detalle}' if detalle else ''}")


def columnas_esperadas() -> dict:
    """{tabla: [columnas]} de esta versión: las de esquema.TABLAS más las migraciones."""
    from ..infrastructure import esquema
    out = {}
    for tabla, definicion in esquema.TABLAS.items():
        nivel, actual, partes = 0, "", []
        for ch in definicion:
            nivel += ch == "("
            nivel -= ch == ")"
            if ch == "," and nivel == 0:
                partes.append(actual)
                actual = ""
            else:
                actual += ch
        partes.append(actual)
        cols = []
        for p in partes:
            nombre = p.split()[0].strip("[]") if p.split() else ""
            if nombre and nombre.upper() not in _RESTRICCIONES:
                cols.append(nombre)
        out[tabla] = cols
    for tabla, col, _ in esquema.MIGRACIONES:
        if col not in out[tabla]:
            out[tabla].append(col)
    return out


def revisar_version(inf: Informe) -> None:
    inf("1. Versión del código")
    est = version.estado()
    inf.ok("Código en disco", f"commit {est['commit_en_disco'] or 'desconocido'}, rama {est['rama'] or 'desconocida'}")
    url = f"http://{config.HOST}:{config.PORT}/api/version"
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            app = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            inf.falla("La app abierta corre una versión anterior a esta (no tiene /api/version)",
                      "ciérrela y vuelva a abrirla (iniciar.bat o el servicio) para que tome el código nuevo")
        else:
            inf.aviso("La app abierta respondió con error", f"HTTP {exc.code}")
        return
    except OSError:
        inf.aviso("No hay una app abierta en este equipo", f"{url} no responde (si debería estar abierta, revise que arrancó)")
        return
    if app.get("commit") != est["commit_en_disco"] or app.get("reinicio_pendiente"):
        inf.falla("La app abierta arrancó con otro código", f"arrancó el {app.get('arranque')} con el commit {app.get('commit')}; "
                  f"en disco está {est['commit_en_disco']}. Reiníciela para que tome los cambios")
    else:
        inf.ok("La app abierta corre este mismo código", f"arrancó el {app.get('arranque')}")


def revisar_base(inf: Informe, conn) -> bool:
    from ..infrastructure import esquema
    s = config.DB_SCHEMA
    inf("")
    inf("2. Conexión y permisos")
    r = conn.execute("SELECT @@VERSION v, DB_NAME() db, SUSER_SNAME() login, SCHEMA_ID(?) sid", (s,)).fetchone()
    inf.ok("Conectado", f"base {r['db']}, usuario {r['login']}")
    inf(f"          {(r['v'] or '').splitlines()[0]}")
    if r["sid"] is None:
        inf.falla(f"El esquema '{s}' no existe", "la app lo crea al arrancar si el usuario tiene permiso CREATE SCHEMA")
        return False
    p = conn.execute(
        "SELECT HAS_PERMS_BY_NAME(?, 'SCHEMA', 'SELECT') sel, HAS_PERMS_BY_NAME(?, 'SCHEMA', 'INSERT') ins, "
        "HAS_PERMS_BY_NAME(?, 'SCHEMA', 'UPDATE') upd, HAS_PERMS_BY_NAME(?, 'SCHEMA', 'DELETE') del, "
        "HAS_PERMS_BY_NAME(?, 'SCHEMA', 'ALTER') alt, HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'CREATE TABLE') ct",
        (s, s, s, s, s)).fetchone()
    for k, que in (("sel", "leer"), ("ins", "insertar"), ("upd", "actualizar"), ("del", "borrar")):
        (inf.ok if p[k] else inf.falla)(f"Permiso para {que} en el esquema {s}")
    if p["alt"] and p["ct"]:
        inf.ok("Permiso para crear tablas y columnas (las migraciones del arranque)")
    else:
        inf.falla("Sin permiso para crear tablas o columnas en el esquema",
                  "la app no puede agregar lo nuevo al arrancar; un DBA debe correr el DDL del punto 3 o dar ALTER sobre el esquema")

    inf("")
    inf("3. Tablas y columnas de esta versión")
    hay = {}
    for row in conn.execute("SELECT t.name tabla, c.name col FROM sys.tables t JOIN sys.columns c ON c.object_id = t.object_id "
                            "WHERE t.schema_id = SCHEMA_ID(?)", (s,)):
        hay.setdefault(row["tabla"].lower(), set()).add(row["col"].lower())
    faltan_tablas, faltan_cols = [], []
    for tabla, cols in columnas_esperadas().items():
        if tabla.lower() not in hay:
            faltan_tablas.append(tabla)
            continue
        faltan_cols += [(tabla, c) for c in cols if c.lower() not in hay[tabla.lower()]]
    if not faltan_tablas and not faltan_cols:
        inf.ok("Están todas", f"{len(hay)} tablas")
    else:
        if faltan_tablas:
            inf.falla("Faltan tablas", ", ".join(faltan_tablas))
        if faltan_cols:
            inf.falla("Faltan columnas", ", ".join(f"{t}.{c}" for t, c in faltan_cols))
        inf("          DDL para crearlas (lo mismo que hace la app al arrancar si tiene permiso):")
        for sql in esquema._ddl(s):
            if any(f"[{t}]" in sql and "CREATE TABLE" in sql for t in faltan_tablas) or \
               any(f"[{t}]" in sql and f"N'{c}'" in sql for t, c in faltan_cols):
                inf(f"          {sql};")
    rol = conn.execute("SELECT 1 x FROM sys.check_constraints WHERE name = N'ck_users_role' AND parent_object_id = OBJECT_ID(?) "
                       "AND definition LIKE N'%logistica%'", (f"[{s}].[users]",)).fetchone()
    (inf.ok if rol else inf.falla)("Roles nuevos en users (admin, supervisor, comprador, atención, logística)")
    trig = {r["name"] for r in conn.execute("SELECT tr.name FROM sys.triggers tr JOIN sys.tables t ON t.object_id = tr.parent_id "
                                           "WHERE t.schema_id = SCHEMA_ID(?)", (s,))}
    for tabla, _ in esquema.SOLO_LECTURA:
        (inf.ok if f"{tabla}_solo_lectura" in trig else inf.aviso)(f"Trigger de solo lectura de {tabla}")
    return not faltan_tablas


def revisar_funciones(inf: Informe, conn) -> None:
    from ..application import (abastecimiento, calculado, casos, contexto, correos, correos_apple, gestion, indicadores,
                               inventario, miami, reembolsos, reemplazos, reportes)
    inf("")
    inf("4. Funciones de la app contra la base")
    estado = {}

    def probar(que, fn):
        try:
            r = fn()
            inf.ok(que, r if isinstance(r, str) else "")
            return True
        except Exception as exc:          # noqa: BLE001 - se informa cualquier falla con su traza
            inf.falla(que, f"{type(exc).__name__}: {str(exc).splitlines()[0][:300] if str(exc) else ''}")
            for linea in "".join(traceback.format_exception(exc)).rstrip().splitlines()[-14:]:
                inf(f"          {linea}")
            conn.rollback()
            return False

    if not probar("Foto de datos (KGB, precios, sustitutos, inventario, CEVA...)", lambda: estado.update(ctx=contexto.Context(conn)) or ""):
        return
    ctx = estado["ctx"]
    probar("Casos abiertos", lambda: f"{len(estado.setdefault('casos', contexto.load_cases(conn, ctx)))} casos")
    if estado.get("casos"):
        probar("Detalle de un caso", lambda: casos.detalle(conn, USUARIO, estado["casos"][0]["key_notif"]) and "")
        probar("Soluciones de un caso", lambda: reemplazos.sugerencias(conn, ctx, estado["casos"][0]["key_notif"]) and "")
    probar("Correo diario a las tiendas", lambda: f"{len(correos.email_groups(conn, ctx, 'Diagnóstico'))} tiendas")
    probar("Correos a la ACM y a logística", lambda: ", ".join(reemplazos.correos_internos(conn, ctx, "Diagnóstico")) or "nada pendiente")
    probar("Correos a Apple (alac_upgrades)", lambda: f"{len(correos_apple.pendientes_apple(conn, ctx, 'Diagnóstico'))} pendientes")
    probar("Reembolsos de iPhone Duo", lambda: f"{len(reembolsos.pendientes(conn, ctx)['correos'])} pendientes")
    probar("Indicadores", lambda: indicadores.kpis(conn, ctx) and "")
    probar("Abastecimiento por parte", lambda: abastecimiento.por_parte(conn, ctx) and "")
    probar("KGB a Colombia", lambda: abastecimiento.kgb_historial(conn) and "")
    probar("Compras (Miami y CEVA Colombia)", lambda: miami.listado(conn, ctx) and "")
    probar("Inventario propio", lambda: inventario.resumen(conn, ctx) and "")
    probar("Solicitudes y avisos", lambda: (gestion.solicitudes(conn), gestion.avisos(conn, USUARIO)) and "")
    for r in reportes.catalogo(ctx)["reportes"]:
        probar(f"Reporte «{r['id']}»", lambda rid=r["id"]: reportes.vista_previa(conn, rid) and "")
    conn.rollback()                          # nada de lo anterior debe quedar escrito
    probar("Tabla de Power BI (caso_calculado)", lambda: f"{calculado.refrescar(conn)} filas")


def main() -> None:
    inf = Informe()
    inf(f"Diagnóstico del tablero de backlog ASP · {datetime.now():%Y-%m-%d %H:%M}")
    inf(f"Motor {config.DB_ENGINE}, esquema {config.DB_SCHEMA}, carpeta {config.PROJECT_DIR}")
    inf("")
    revisar_version(inf)
    from ..infrastructure import database
    try:
        conn = database.connect()
    except Exception as exc:                  # noqa: BLE001
        inf("")
        inf.falla("No se pudo conectar a la base", f"{type(exc).__name__}: {exc}")
    else:
        try:
            if config.DB_ENGINE == "sqlite":
                inf("")
                inf.aviso("Modo pruebas (SQLite)", "no se revisan permisos ni columnas de SQL Server")
                completo = True
            else:
                completo = revisar_base(inf, conn)
            if completo:
                revisar_funciones(inf, conn)
        finally:
            conn.rollback()
            conn.close()
    inf("")
    inf("Resultado: " + ("sin fallas." if not inf.fallas else f"{inf.fallas} falla(s). Envíe este archivo a quien mantiene la app."))
    try:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        archivo = config.LOG_DIR / f"diagnostico_{datetime.now():%Y%m%d_%H%M}.txt"
        archivo.write_text("\n".join(inf.lineas) + "\n", encoding="utf-8")
        print(f"\nGuardado en {archivo}")
        if version.ruta_log().exists():
            print(f"Errores de la app: {version.ruta_log()}")
    except OSError as exc:
        print(f"\nNo se pudo guardar el informe: {exc}")
    sys.exit(1 if inf.fallas else 0)


if __name__ == "__main__":
    main()
