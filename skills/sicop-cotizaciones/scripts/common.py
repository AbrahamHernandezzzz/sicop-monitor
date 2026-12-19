"""Shared paths, configuration, Costa Rica time helpers and the status catalogue."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

# CODE_DIR is the skill folder (scripts, panel, templates). It can be replaced by a plugin update, so the
# user's data never lives there: ROOT is SICOP_HOME, or the code folder if it already has its own config
# (manual copy), or %USERPROFILE%\SICOP.
CODE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = CODE_DIR / "plantillas" / "config"


def _home() -> Path:
    if os.environ.get("SICOP_HOME"):
        return Path(os.environ["SICOP_HOME"]).expanduser()
    if (CODE_DIR / "config" / "config.json").exists():
        return CODE_DIR
    return Path.home() / "SICOP"


ROOT = _home().resolve()
CONFIG_DIR = ROOT / "config"
CONFIG_FILE = CONFIG_DIR / "config.json"

# First run: copy the editable templates (never overwrite what the user filled in).
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
if TEMPLATES_DIR.is_dir():
    for _tpl in TEMPLATES_DIR.iterdir():
        if _tpl.is_file() and not (CONFIG_DIR / _tpl.name).exists():
            shutil.copyfile(_tpl, CONFIG_DIR / _tpl.name)


def _write_launchers() -> None:
    """sicop.cmd / Abrir panel SICOP.cmd in ROOT always point to the current code folder (it moves on plugin updates)."""
    if os.name != "nt" or ROOT == CODE_DIR:
        return
    script = CODE_DIR / "scripts" / "sicop.py"
    exe = Path(sys.executable)  # absolute path: works even when python is not on PATH yet
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        exe = exe.parent / "python.exe"  # the panel runs under pythonw; the launchers need a console
    files = {
        "sicop.cmd": f'@echo off\r\n"{exe}" "{script}" %*\r\n',
        "Abrir panel SICOP.cmd": f'@echo off\r\n"{exe}" "{script}" panel --open\r\n',
    }
    for name, content in files.items():
        target = ROOT / name
        try:
            if not target.exists() or target.read_text(encoding="utf-8") != content:
                target.write_text(content, encoding="utf-8", newline="")
        except OSError:
            pass


_write_launchers()


def load_config() -> dict:
    with open(CONFIG_FILE, encoding="utf-8") as fh:
        return json.load(fh)


CONFIG = load_config()
DATA_DIR = (ROOT / CONFIG.get("data_dir", "data")).resolve()
DB_PATH = DATA_DIR / "sicop.db"
PDF_DIR = DATA_DIR / "pdfs"
REPORT_DIR = DATA_DIR / "informes"
RUNS_DIR = DATA_DIR / "corridas"
BACKUP_DIR = DATA_DIR / "respaldos"
OFFERS_DIR = DATA_DIR / "ofertas"
LOG_DIR = DATA_DIR / "logs"
FOLLOW_DIR = DATA_DIR / "seguimiento"
AUTH_FILE = DATA_DIR / "panel_auth.json"

for _d in (DATA_DIR, PDF_DIR, REPORT_DIR, RUNS_DIR, BACKUP_DIR, OFFERS_DIR, LOG_DIR, FOLLOW_DIR):
    _d.mkdir(parents=True, exist_ok=True)

CR_TZ = timezone(timedelta(hours=CONFIG.get("zona_horaria_utc_offset", -6)))


def now_cr() -> datetime:
    return datetime.now(CR_TZ)


def now_iso() -> str:
    """Costa Rica local time, 'YYYY-MM-DDTHH:MM:SS' (no offset; all stored times are CR local)."""
    return now_cr().strftime("%Y-%m-%dT%H:%M:%S")


def today_iso() -> str:
    return now_cr().strftime("%Y-%m-%d")


def parse_dt(value: str | None) -> datetime | None:
    """Accepts 'YYYY-MM-DDTHH:MM[:SS]', 'YYYY-MM-DD', 'DD-MM-YYYY HH:MM[:SS]', 'DD/MM/YYYY HH:MM'."""
    if not value:
        return None
    s = str(value).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                "%Y-%m-%d", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:19], fmt).replace(tzinfo=CR_TZ)
        except ValueError:
            continue
    return None


def fmt_dt(value: str | None, with_time: bool = True) -> str:
    d = parse_dt(value)
    if not d:
        return value or "—"
    return d.strftime("%d/%m/%Y %H:%M" if with_time else "%d/%m/%Y")


def fmt_money(amount, currency: str | None = "CRC") -> str:
    if amount is None or amount == "":
        return "—"
    try:
        n = float(amount)
    except (TypeError, ValueError):
        return str(amount)
    symbol = {"CRC": "₡", "USD": "US$"}.get((currency or "CRC").upper(), (currency or "") + " ")
    s = f"{n:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{symbol}{s}"


def slug(text: str, max_len: int = 60) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    t = re.sub(r"[^A-Za-z0-9]+", "-", t).strip("-")
    return t[:max_len] or "sin-nombre"


# ---------------------------------------------------------------- statuses
NUEVA = "Nueva"
EN_ANALISIS = "En análisis"
PEND_APROBACION = "Pendiente de aprobación"
APROBADA = "Aprobada para presentar"
RECHAZADA = "Rechazada"
PEND_AUT_PRESENTACION = "Pendiente de autorización de presentación"
PRESENTACION_PENDIENTE = "Presentación pendiente"
PRESENTADA = "Oferta presentada"
EN_EVALUACION = "En evaluación"
SUBSANACION = "Requiere subsanación"
ADJUDICADA = "Adjudicada"
NO_ADJUDICADA = "No adjudicada"
VENCIDA = "Vencida"
CANCELADA = "Cancelada"
PEND_VERIFICACION = "Pendiente de verificación"

ESTADOS = [NUEVA, EN_ANALISIS, PEND_APROBACION, APROBADA, RECHAZADA, PEND_AUT_PRESENTACION,
           PRESENTACION_PENDIENTE, PRESENTADA, EN_EVALUACION, SUBSANACION, ADJUDICADA,
           NO_ADJUDICADA, VENCIDA, CANCELADA, PEND_VERIFICACION]

# States where the deadline still matters (before the offer is submitted).
PRE_PRESENTACION = {NUEVA, EN_ANALISIS, PEND_APROBACION, APROBADA, PEND_AUT_PRESENTACION, PRESENTACION_PENDIENTE}
# States that end the life of an opportunity.
FINALES = {RECHAZADA, ADJUDICADA, NO_ADJUDICADA, VENCIDA, CANCELADA}

TIPOS_SERVICIO = ["Instalación", "Reparación", "Mantenimiento", "Suministro", "Repuestos", "Otros"]
RELEVANCIAS = ["Alta", "Media", "Baja", "No relacionada"]
CONVENIENCIAS = ["Conveniente", "Revisar", "No conveniente"]

PRECIO_PENDIENTE = "Pendiente de cotización"
PRECIO_CALCULADO = "Precio calculado - pendiente de revisión"
PRECIO_PROPUESTO = "Precio propuesto - pendiente de aprobación"
PRECIO_APROBADO = "Precio aprobado"
