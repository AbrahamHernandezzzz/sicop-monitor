"""SQLite persistence: schema, status changes with history, notifications, audit log."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import timedelta

from common import DB_PATH, ESTADOS, PRE_PRESENTACION, VENCIDA, now_cr, now_iso, parse_dt

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS institutions (
  cod TEXT PRIMARY KEY,
  nombre TEXT NOT NULL,
  first_seen TEXT,
  last_seen TEXT
);

CREATE TABLE IF NOT EXISTS opportunities (
  id TEXT PRIMARY KEY,                 -- Número de SICOP (cartelNo): unique id, prevents duplicates
  cartel_seq TEXT,
  numero_procedimiento TEXT,           -- instCartelNo, e.g. 2026LD-000132-0019500001
  institucion_cod TEXT REFERENCES institutions(cod),
  institucion TEXT,
  nombre TEXT,
  tipo_procedimiento TEXT,
  clasificacion_objeto TEXT,
  tipo_servicio TEXT,
  relevancia TEXT,
  conveniencia TEXT,
  conveniencia_motivo TEXT,
  ubicacion TEXT,
  provincia TEXT,
  cantidad_equipos TEXT,
  fecha_publicacion TEXT,
  inicio_recepcion TEXT,
  fecha_limite TEXT,
  fecha_apertura TEXT,
  estado_sicop TEXT,
  presupuesto_oficial REAL,
  moneda TEXT,
  presupuesto_fuente TEXT,
  precio_estado TEXT,
  precio_monto REAL,
  precio_origen TEXT,
  enlace TEXT,
  analisis_json TEXT,
  sicop_json TEXT,
  estado TEXT NOT NULL,
  pdf_path TEXT,
  pdf_at TEXT,
  first_seen TEXT,
  last_seen TEXT,
  last_checked TEXT,
  approved_at TEXT,
  rejected_at TEXT,
  rejection_reason TEXT,
  submission_authorized_at TEXT,
  submitted_at TEXT,
  offer_number TEXT,
  resultado TEXT,
  adjudicatario TEXT,
  adjudicatario_id TEXT,
  resultado_evidencia TEXT,
  updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_opp_estado ON opportunities(estado);
CREATE INDEX IF NOT EXISTS ix_opp_limite ON opportunities(fecha_limite);

CREATE TABLE IF NOT EXISTS status_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  opp_id TEXT NOT NULL REFERENCES opportunities(id),
  estado_anterior TEXT,
  estado_nuevo TEXT NOT NULL,
  fuente TEXT,                         -- sistema / panel / seguimiento / manual
  detalle TEXT,
  evidencia TEXT,
  at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_hist_opp ON status_history(opp_id);

CREATE TABLE IF NOT EXISTS sicop_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  opp_id TEXT NOT NULL REFERENCES opportunities(id),
  tipo TEXT,                           -- aviso / cambio_fecha / cambio_estado_sicop / buzon / acto_final
  titulo TEXT,
  detalle TEXT,
  fecha_evento TEXT,
  at TEXT NOT NULL,
  UNIQUE(opp_id, tipo, titulo, fecha_evento)
);

CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  opp_id TEXT NOT NULL REFERENCES opportunities(id),
  nombre TEXT,
  archivo TEXT,
  tipo TEXT,
  size_mb TEXT,
  local_path TEXT,
  UNIQUE(opp_id, archivo)
);

CREATE TABLE IF NOT EXISTS price_estimates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  opp_id TEXT NOT NULL REFERENCES opportunities(id),
  tipo TEXT NOT NULL,                  -- oficial / calculado / propuesto
  monto REAL,
  moneda TEXT,
  origen TEXT,
  estado TEXT,
  notas TEXT,
  created_at TEXT NOT NULL,
  created_by TEXT
);

CREATE TABLE IF NOT EXISTS reports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tipo TEXT NOT NULL,                  -- diario / semanal
  periodo TEXT,
  path TEXT NOT NULL,
  resumen TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  opp_id TEXT,
  tipo TEXT,
  mensaje TEXT NOT NULL,
  nivel TEXT DEFAULT 'info',           -- info / atencion / urgente
  created_at TEXT NOT NULL,
  read_at TEXT
);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tipo TEXT NOT NULL,                  -- busqueda / seguimiento / mantenimiento
  started_at TEXT,
  finished_at TEXT,
  resumen TEXT,
  errores TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  usuario TEXT,
  accion TEXT NOT NULL,
  opp_id TEXT,
  detalle TEXT,
  ip TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  usuario TEXT NOT NULL,
  csrf TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS login_attempts (
  ip TEXT,
  at TEXT,
  ok INTEGER
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def tx():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with tx() as conn:
        conn.executescript(SCHEMA)


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    for k in ("analisis_json", "sicop_json"):
        if d.get(k):
            try:
                d[k[:-5]] = json.loads(d[k])
            except json.JSONDecodeError:
                d[k[:-5]] = None
    return d


# ---------------------------------------------------------------- writes
def notify(conn, mensaje: str, opp_id: str | None = None, tipo: str = "general", nivel: str = "info") -> None:
    conn.execute("INSERT INTO notifications(opp_id, tipo, mensaje, nivel, created_at) VALUES (?,?,?,?,?)",
                 (opp_id, tipo, mensaje, nivel, now_iso()))


def audit(conn, accion: str, usuario: str = "sistema", opp_id: str | None = None, detalle: str = "", ip: str = "") -> None:
    conn.execute("INSERT INTO audit_log(at, usuario, accion, opp_id, detalle, ip) VALUES (?,?,?,?,?,?)",
                 (now_iso(), usuario, accion, opp_id, detalle, ip))


def set_status(conn, opp_id: str, nuevo: str, fuente: str, detalle: str = "", evidencia: str = "",
               extra: dict | None = None) -> bool:
    """Change the system status of an opportunity, always recording history. Returns True if it changed."""
    if nuevo not in ESTADOS:
        raise ValueError(f"Estado no válido: {nuevo}")
    row = conn.execute("SELECT estado FROM opportunities WHERE id=?", (opp_id,)).fetchone()
    if row is None:
        raise KeyError(opp_id)
    anterior = row["estado"]
    fields = {"estado": nuevo, "updated_at": now_iso()}
    fields.update(extra or {})
    sets = ", ".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE opportunities SET {sets} WHERE id=?", (*fields.values(), opp_id))
    if anterior == nuevo:
        return False
    conn.execute("INSERT INTO status_history(opp_id, estado_anterior, estado_nuevo, fuente, detalle, evidencia, at)"
                 " VALUES (?,?,?,?,?,?,?)", (opp_id, anterior, nuevo, fuente, detalle, evidencia, now_iso()))
    return True


def add_event(conn, opp_id: str, tipo: str, titulo: str, detalle: str = "", fecha_evento: str | None = None) -> bool:
    cur = conn.execute("INSERT OR IGNORE INTO sicop_events(opp_id, tipo, titulo, detalle, fecha_evento, at)"
                       " VALUES (?,?,?,?,?,?)", (opp_id, tipo, titulo or "", detalle or "", fecha_evento or "", now_iso()))
    return cur.rowcount > 0


def upsert_institution(conn, cod: str | None, nombre: str | None) -> None:
    if not cod or not nombre:
        return
    conn.execute("INSERT INTO institutions(cod, nombre, first_seen, last_seen) VALUES (?,?,?,?) "
                 "ON CONFLICT(cod) DO UPDATE SET nombre=excluded.nombre, last_seen=excluded.last_seen",
                 (cod, nombre, now_iso(), now_iso()))


def expire_overdue(conn) -> list[str]:
    """Mark as 'Vencida' every opportunity whose deadline passed before the offer was submitted."""
    now = now_cr()
    expired = []
    placeholders = ",".join("?" * len(PRE_PRESENTACION))
    rows = conn.execute(f"SELECT id, fecha_limite, estado, relevancia FROM opportunities WHERE estado IN ({placeholders})",
                        tuple(PRE_PRESENTACION)).fetchall()
    for r in rows:
        d = parse_dt(r["fecha_limite"])
        if d and d <= now:
            set_status(conn, r["id"], VENCIDA, "sistema", "Venció la fecha límite de recepción de ofertas sin presentar oferta.")
            expired.append(r["id"])
    return expired


# ---------------------------------------------------------------- reads
def known_ids(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT id FROM opportunities ORDER BY id")]


def get_opp(conn, opp_id: str) -> dict | None:
    return row_to_dict(conn.execute("SELECT * FROM opportunities WHERE id=?", (opp_id,)).fetchone())


def history(conn, opp_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM status_history WHERE opp_id=? ORDER BY id", (opp_id,))]


def events(conn, opp_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM sicop_events WHERE opp_id=? ORDER BY fecha_evento, id", (opp_id,))]


def documents(conn, opp_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM documents WHERE opp_id=? ORDER BY id", (opp_id,))]


def prices(conn, opp_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM price_estimates WHERE opp_id=? ORDER BY id", (opp_id,))]


def tracked(conn, estados: list[str]) -> list[dict]:
    placeholders = ",".join("?" * len(estados))
    rows = conn.execute(f"SELECT id, cartel_seq, numero_procedimiento, institucion, nombre, estado, estado_sicop, "
                        f"fecha_limite, fecha_apertura, offer_number, submitted_at FROM opportunities "
                        f"WHERE estado IN ({placeholders}) ORDER BY fecha_limite", tuple(estados)).fetchall()
    return [dict(r) for r in rows]


def dashboard(conn) -> dict:
    def count(where: str, params: tuple = ()) -> int:
        return conn.execute(f"SELECT COUNT(*) FROM opportunities WHERE {where}", params).fetchone()[0]

    rel = "COALESCE(relevancia,'') <> 'No relacionada'"
    today = now_cr().strftime("%Y-%m-%d")
    week_ago = (now_cr() - timedelta(days=7)).strftime("%Y-%m-%d")
    by_state = {r[0]: r[1] for r in conn.execute(f"SELECT estado, COUNT(*) FROM opportunities WHERE {rel} GROUP BY estado")}
    upcoming = [dict(r) for r in conn.execute(
        f"SELECT id, numero_procedimiento, institucion, nombre, fecha_limite, estado, conveniencia FROM opportunities "
        f"WHERE {rel} AND estado IN ({','.join('?' * len(PRE_PRESENTACION))}) AND fecha_limite >= ? "
        f"ORDER BY fecha_limite LIMIT 8", (*PRE_PRESENTACION, now_cr().strftime('%Y-%m-%dT%H:%M')))]
    return {
        "total": count(rel),
        "nuevas_hoy": count(f"{rel} AND substr(first_seen,1,10)=?", (today,)),
        "nuevas_semana": count(f"{rel} AND substr(first_seen,1,10) >= ?", (week_ago,)),
        "pendientes_aprobacion": by_state.get("Pendiente de aprobación", 0),
        "aprobadas": sum(by_state.get(s, 0) for s in ("Aprobada para presentar", "Pendiente de autorización de presentación", "Presentación pendiente")),
        "rechazadas": by_state.get("Rechazada", 0),
        "presentadas": sum(by_state.get(s, 0) for s in ("Oferta presentada", "En evaluación", "Requiere subsanación", "Adjudicada", "No adjudicada")),
        "adjudicadas": by_state.get("Adjudicada", 0),
        "vencidas": by_state.get("Vencida", 0),
        "pendiente_verificacion": by_state.get("Pendiente de verificación", 0),
        "no_relacionadas": count("relevancia = 'No relacionada'"),
        "por_estado": by_state,
        "proximas": upcoming,
        "notificaciones_sin_leer": conn.execute("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL").fetchone()[0],
        "ultima_busqueda": (conn.execute("SELECT finished_at FROM runs WHERE tipo='busqueda' ORDER BY id DESC LIMIT 1").fetchone() or [None])[0],
        "ultimo_seguimiento": (conn.execute("SELECT finished_at FROM runs WHERE tipo='seguimiento' ORDER BY id DESC LIMIT 1").fetchone() or [None])[0],
    }

