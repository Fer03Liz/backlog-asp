import os
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parent.parent
load_dotenv(find_dotenv(usecwd=True))
load_dotenv(PROJECT_DIR / ".env")

DATABASE_URL = os.environ.get("SQL_SERVER_STRING_CONNECTION", "")
DB_SCHEMA = os.environ.get("BACKLOG_DB_SCHEMA", "backlog")
DB_POOL_SIZE = int(os.environ.get("BACKLOG_DB_POOL_SIZE", "5"))

# Motor de la base. "mssql" (SQL Server) es el de siempre y el único del servidor. "sqlite" es solo para probar en
# este equipo sin SQL Server: usa una base local aparte y nunca se conecta a SQL Server (ver PRUEBAS.md).
DB_ENGINE = (os.environ.get("BACKLOG_DB_ENGINE") or "mssql").strip().lower()
if DB_ENGINE not in ("mssql", "sqlite"):
    raise RuntimeError(f"BACKLOG_DB_ENGINE='{DB_ENGINE}' no es válido: use mssql (SQL Server) o sqlite (pruebas).")
_sqlite_path = Path(os.environ.get("BACKLOG_SQLITE_PATH") or "data/pruebas/backlog_pruebas.db")
SQLITE_PATH = _sqlite_path if _sqlite_path.is_absolute() else PROJECT_DIR / _sqlite_path

STATIC_DIR = PACKAGE_DIR / "presentation" / "static"
_log_dir = Path(os.environ.get("BACKLOG_LOG_DIR") or "data/logs")
LOG_DIR = _log_dir if _log_dir.is_absolute() else PROJECT_DIR / _log_dir

# Archivo del go live (copia de los datos anteriores al arranque).
_arch = Path(os.environ.get("BACKLOG_ARCHIVE_DIR") or "data/archivo")
ARCHIVE_DIR = _arch if _arch.is_absolute() else PROJECT_DIR / _arch

#Credenciales SMTP  
SMTP_HOST = (os.environ.get("SMTP_HOST") or "").strip()
SMTP_PORT = int(os.environ.get("SMTP_PORT") or "25")
SMTP_USER = (os.environ.get("LOGIN_USER") or "").strip()
SMTP_PASSWORD = os.environ.get("LOGIN_PASSWORD") or ""
SMTP_FROM = (os.environ.get("FROM_EMAIL") or "").strip()
SMTP_TIMEOUT = int(os.environ.get("SMTP_TIMEOUT") or "30")

HOST = "127.0.0.1"
PORT = int(os.environ.get("BACKLOG_PORT", "8765"))
COOKIE_SECURE = os.environ.get("BACKLOG_COOKIE_SECURE") == "1"

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
SESSION_HOURS = 8          
IDLE_MINUTES = 60          
MAX_FAILED_LOGINS = 7     
LOCK_MINUTES = 15
