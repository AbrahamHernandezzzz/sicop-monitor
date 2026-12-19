"""SICOP Monitor - private local panel.

Python standard library only. Listens on 127.0.0.1 (config/config.json -> panel), never on the network.
Security: PBKDF2 password (data/panel_auth.json, created with `sicop.py set-password`),
random session tokens stored hashed, HttpOnly + SameSite=Strict cookies, CSRF token on every form,
login rate limiting, Host/Origin checks, strict Content-Security-Policy, audit log of every action.

The panel never submits anything to SICOP. "Autorizar presentación" only records the user's explicit
authorization; the offer is submitted by a person in SICOP with Firma Digital.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import secrets
import sys
import traceback
import urllib.parse
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import db  # noqa: E402
from common import (ADJUDICADA, APROBADA, AUTH_FILE, CANCELADA, CONFIG, CONVENIENCIAS, ESTADOS,  # noqa: E402
                    NO_ADJUDICADA, OFFERS_DIR, PDF_DIR, PEND_APROBACION, PEND_AUT_PRESENTACION, PRECIO_APROBADO,
                    PRECIO_PROPUESTO, PRESENTACION_PENDIENTE, PRESENTADA, RECHAZADA, RELEVANCIAS, REPORT_DIR,
                    SUBSANACION, TIPOS_SERVICIO, fmt_dt, fmt_money, now_cr, now_iso, parse_dt)

STATIC = Path(__file__).resolve().parent / "static"
from common import CODE_DIR, ROOT as DATA_HOME  # noqa: E402
AUTH_HINT = (DATA_HOME / "sicop.cmd") if (os.name == "nt" and DATA_HOME != CODE_DIR) else f'python "{CODE_DIR / "scripts" / "sicop.py"}"'
AUTH_HINT = f"{AUTH_HINT} set-password"
PCONF = CONFIG.get("panel", {})
HOST = PCONF.get("host", "127.0.0.1")
PORT = int(PCONF.get("port", 8787))
SESSION_HOURS = float(PCONF.get("sesion_horas", 8))
MAX_TRIES = int(PCONF.get("max_intentos_login", 5))
LOCK_MINUTES = int(PCONF.get("bloqueo_minutos", 15))
SOON_DAYS = int(CONFIG.get("reportes", {}).get("dias_proximos_a_vencer", 5))
COOKIE = "sicop_sid"
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://{h}" for h in ALLOWED_HOSTS}
EVIDENCE_REQUIRED = {ADJUDICADA, NO_ADJUDICADA, CANCELADA, SUBSANACION}
PRE_DECISION = {"Nueva", "En análisis", PEND_APROBACION}

e = html.escape


# ---------------------------------------------------------------- auth helpers
def load_auth() -> dict | None:
    if not AUTH_FILE.exists():
        return None
    try:
        return json.loads(AUTH_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def check_credentials(user: str, password: str) -> bool:
    auth = load_auth()
    if not auth:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(auth["salt"]), int(auth["iterations"]))
    ok_user = hmac.compare_digest(user.encode("utf-8"), str(auth["usuario"]).encode("utf-8"))
    ok_pass = hmac.compare_digest(dk.hex(), auth["hash"])
    return ok_user and ok_pass


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def ts(delta: timedelta = timedelta(0)) -> str:
    return (now_cr() + delta).strftime("%Y-%m-%dT%H:%M:%S")


# ---------------------------------------------------------------- formatting helpers
STATE_CLASS = {
    "Nueva": "s-info", "En análisis": "s-info", PEND_APROBACION: "s-warn", APROBADA: "s-ok",
    RECHAZADA: "s-mute", PEND_AUT_PRESENTACION: "s-warn", PRESENTACION_PENDIENTE: "s-warn", PRESENTADA: "s-ok",
    "En evaluación": "s-info", SUBSANACION: "s-bad", ADJUDICADA: "s-win", NO_ADJUDICADA: "s-mute",
    "Vencida": "s-mute", CANCELADA: "s-mute", "Pendiente de verificación": "s-warn",
    "Conveniente": "s-ok", "Revisar": "s-warn", "No conveniente": "s-bad",
    "Alta": "s-ok", "Media": "s-info", "Baja": "s-warn", "No relacionada": "s-mute",
}


def badge(value: str | None) -> str:
    if not value:
        return ""
    return f'<span class="badge {STATE_CLASS.get(value, "s-info")}">{e(value)}</span>'


def days_left(fecha: str | None) -> int | None:
    d = parse_dt(fecha)
    if not d:
        return None
    now = now_cr()
    return (d.date() - now.date()).days if d >= now else -1  # calendar days, as people count them


def deadline_cell(fecha: str | None) -> str:
    n = days_left(fecha)
    txt = e(fmt_dt(fecha))
    if n is None:
        return txt
    if n < 0:
        return f'{txt}<br><small class="muted">vencida</small>'
    cls = "urgent" if n <= 2 else ("soon" if n <= SOON_DAYS else "muted")
    label = "cierra hoy" if n == 0 else ("cierra mañana" if n == 1 else f"quedan {n} días")
    return f'{txt}<br><small class="{cls}">{label}</small>'


def items_list(values, empty="No especificado en la información publicada en SICOP.") -> str:
    if not values:
        return f'<p class="muted">{e(empty)}</p>'
    if isinstance(values, str):
        return f"<p>{e(values)}</p>"
    lis = []
    for v in values:
        if isinstance(v, dict) and "evento" in v:
            v = f"{fmt_dt(v.get('fecha')) if v.get('fecha') else 'Sin fecha'} — {v.get('evento')}"
        elif isinstance(v, dict):
            v = " · ".join(f"{k}: {val}" for k, val in v.items() if val not in (None, ""))
        lis.append(f"<li>{e(str(v))}</li>")
    return "<ul>" + "".join(lis) + "</ul>"


def options(values, selected: str | None, blank: str | None = "Todos") -> str:
    out = [f'<option value="">{e(blank)}</option>'] if blank is not None else []
    for v in values:
        sel = " selected" if (selected or "") == v else ""
        out.append(f'<option value="{e(v)}"{sel}>{e(v)}</option>')
    return "".join(out)


def kv(rows) -> str:
    body = "".join(f"<tr><th>{e(k)}</th><td>{v}</td></tr>" for k, v in rows)
    return f'<table class="kv">{body}</table>'


# ---------------------------------------------------------------- request handler
class Handler(BaseHTTPRequestHandler):
    server_version = "SICOP-Panel"
    sys_version = ""

    # ---- low level
    def log_message(self, fmt, *args):  # concise access log, never bodies (passwords go in POST bodies)
        sys.stderr.write(f"{ts()} {self.client_address[0]} {self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}\n")

    def security_headers(self):
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; img-src 'self' data:; "
                                                    "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")  # no-referrer makes Chromium send "Origin: null" on same-site POSTs
        self.send_header("Cache-Control", "no-store")

    def send_html(self, body: str, status: int = 200, cookies: list[str] | None = None):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for c in cookies or []:
            self.send_header("Set-Cookie", c)
        self.security_headers()
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, location: str, cookies: list[str] | None = None):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        for c in cookies or []:
            self.send_header("Set-Cookie", c)
        self.security_headers()
        self.end_headers()

    def send_file(self, path: Path, ctype: str, download_name: str | None = None):
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if download_name:
            safe = urllib.parse.quote(download_name)
            self.send_header("Content-Disposition", f"inline; filename*=UTF-8''{safe}")
        self.security_headers()
        self.end_headers()
        self.wfile.write(data)

    def text_error(self, status: int, msg: str):
        self.send_html(page_shell("Error", f'<div class="card"><h2>{status}</h2><p>{e(msg)}</p><p><a href="/">Volver</a></p></div>'), status)

    def cookie(self, name: str) -> str | None:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return None

    def form(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1_000_000:
            raise ValueError("solicitud demasiado grande")
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        return {k: v[0].strip() for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

    def ip(self) -> str:
        return self.client_address[0]

    def session(self) -> dict | None:
        tok = self.cookie(COOKIE)
        if not tok:
            return None
        conn = db.connect()
        try:
            row = conn.execute("SELECT * FROM sessions WHERE token_hash=? AND expires_at>?", (token_hash(tok), ts())).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    # ---- dispatch
    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def dispatch(self, method: str):
        try:
            if (self.headers.get("Host") or "") not in ALLOWED_HOSTS:
                return self.text_error(400, "Host no permitido. Abra el panel en http://127.0.0.1:%d" % PORT)
            url = urllib.parse.urlsplit(self.path)
            path = url.path.rstrip("/") or "/"
            query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            if path == "/static/style.css" and method == "GET":
                return self.send_file(STATIC / "style.css", "text/css; charset=utf-8")
            if path == "/login":
                return self.login_get(query) if method == "GET" else self.login_post()
            sess = self.session()
            if not sess:
                return self.redirect("/login")
            if method == "POST":
                origin = self.headers.get("Origin")
                if origin and origin not in ALLOWED_ORIGINS:
                    return self.text_error(403, "Origen no permitido.")
                form = self.form()
                if not hmac.compare_digest(form.get("csrf", ""), sess["csrf"]):
                    return self.text_error(403, "Token CSRF inválido. Recargue la página e intente de nuevo.")
                return self.route_post(path, form, sess)
            return self.route_get(path, query, sess)
        except Exception:  # never leak a traceback to the browser
            traceback.print_exc()
            try:
                self.text_error(500, "Error interno. Revise data/logs/panel.log.")
            except Exception:
                pass

    def route_get(self, path: str, q: dict, sess: dict):
        if path == "/":
            return self.page_dashboard(sess)
        if path == "/oportunidades":
            return self.page_list(q, sess)
        if path.startswith("/oportunidad/"):
            return self.page_detail(path.split("/")[2], sess, q)
        if path.startswith("/pdf/"):
            return self.serve_pdf(path.split("/")[2], sess)
        if path == "/notificaciones":
            return self.page_notifications(sess)
        if path == "/informes":
            return self.page_reports(sess)
        if path.startswith("/informe/"):
            return self.serve_report(path.split("/")[2], sess)
        if path.startswith("/oferta/"):
            parts = path.split("/")
            if len(parts) == 4:
                return self.serve_offer_file(parts[2], urllib.parse.unquote(parts[3]), sess)
        if path == "/actividad":
            return self.page_activity(sess)
        return self.text_error(404, "Página no encontrada.")

    def route_post(self, path: str, f: dict, sess: dict):
        if path == "/logout":
            return self.logout(sess)
        if path.startswith("/oportunidad/") and path.endswith("/accion"):
            return self.action(path.split("/")[2], f, sess)
        if path == "/notificaciones/leer":
            return self.mark_read(f, sess)
        if path == "/informes/generar":
            return self.generate_report(f, sess)
        return self.text_error(404, "Acción no encontrada.")

    # ---- login / logout
    def login_get(self, q: dict, msg: str = "", status: int = 200):
        if not load_auth():
            body = ('<div class="login card"><h1>SICOP Monitor</h1><p>El panel aún no tiene usuario.</p>'
                    '<p>En una terminal (PowerShell) ejecute:</p>'
                    f'<pre>{e(str(AUTH_HINT))}</pre><p>Luego recargue esta página.</p></div>')
            return self.send_html(page_shell("Configurar acceso", body), 503)
        err = f'<p class="alert bad">{e(msg)}</p>' if msg else ""
        body = f"""<form class="login card" method="post" action="/login" autocomplete="off">
<h1>SICOP Monitor</h1><p class="muted">Panel privado de oportunidades de aire acondicionado</p>{err}
<label>Usuario<input name="usuario" required autofocus maxlength="80"></label>
<label>Contraseña<input name="password" type="password" required maxlength="200" autocomplete="current-password"></label>
<button class="btn primary" type="submit">Ingresar</button></form>"""
        return self.send_html(page_shell("Ingresar", body), status)

    def login_post(self):
        origin = self.headers.get("Origin")
        if origin and origin not in ALLOWED_ORIGINS:
            return self.text_error(403, "Origen no permitido.")
        f = self.form()
        ip = self.ip()
        with db.tx() as conn:
            since = ts(-timedelta(minutes=LOCK_MINUTES))
            fails = conn.execute("SELECT COUNT(*) FROM login_attempts WHERE ip=? AND ok=0 AND at>=?", (ip, since)).fetchone()[0]
            if fails >= MAX_TRIES:
                db.audit(conn, "login_bloqueado", f.get("usuario", "")[:80], None, f"{fails} intentos fallidos", ip)
                return self.login_get({}, f"Demasiados intentos fallidos. Espere {LOCK_MINUTES} minutos.", 429)
            ok = check_credentials(f.get("usuario", ""), f.get("password", ""))
            conn.execute("INSERT INTO login_attempts(ip, at, ok) VALUES (?,?,?)", (ip, ts(), 1 if ok else 0))
            if not ok:
                db.audit(conn, "login_fallido", f.get("usuario", "")[:80], None, "", ip)
                return self.login_get({}, "Usuario o contraseña incorrectos.", 401)
            conn.execute("DELETE FROM login_attempts WHERE ip=? AND ok=0", (ip,))
            conn.execute("DELETE FROM sessions WHERE expires_at<=?", (ts(),))
            tok = secrets.token_urlsafe(32)
            conn.execute("INSERT INTO sessions(token_hash, usuario, csrf, created_at, expires_at) VALUES (?,?,?,?,?)",
                         (token_hash(tok), f["usuario"], secrets.token_urlsafe(32), ts(), ts(timedelta(hours=SESSION_HOURS))))
            db.audit(conn, "login", f["usuario"], None, "", ip)
        cookie = f"{COOKIE}={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={int(SESSION_HOURS * 3600)}"
        return self.redirect("/", [cookie])

    def logout(self, sess: dict):
        with db.tx() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (sess["token_hash"],))
            db.audit(conn, "logout", sess["usuario"], None, "", self.ip())
        return self.redirect("/login", [f"{COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"])

    # ---- pages
    def page_dashboard(self, sess: dict):
        conn = db.connect()
        try:
            d = db.dashboard(conn)
            notes = conn.execute("SELECT * FROM notifications WHERE read_at IS NULL ORDER BY id DESC LIMIT 8").fetchall()
            last_report = conn.execute("SELECT * FROM reports ORDER BY id DESC LIMIT 1").fetchone()
            runs = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 6").fetchall()
        finally:
            conn.close()
        cards = [
            ("Nuevas hoy", d["nuevas_hoy"], "/oportunidades?nuevas=hoy", ""),
            ("Nuevas esta semana", d["nuevas_semana"], "/oportunidades?nuevas=semana", ""),
            ("Pendientes de aprobación", d["pendientes_aprobacion"], f"/oportunidades?estado={urllib.parse.quote(PEND_APROBACION)}", "warn"),
            ("Aprobadas / en preparación", d["aprobadas"], "/oportunidades?grupo=aprobadas", "ok"),
            ("Ofertas presentadas", d["presentadas"], "/oportunidades?grupo=presentadas", ""),
            ("Adjudicadas", d["adjudicadas"], f"/oportunidades?estado={urllib.parse.quote(ADJUDICADA)}", "win"),
            ("Rechazadas", d["rechazadas"], f"/oportunidades?estado={urllib.parse.quote(RECHAZADA)}", "mute"),
            ("Vencidas", d["vencidas"], "/oportunidades?estado=Vencida", "mute"),
            ("Pendiente de verificación", d["pendiente_verificacion"], "/oportunidades?estado=" + urllib.parse.quote("Pendiente de verificación"), "warn"),
        ]
        card_html = "".join(f'<a class="kpi {cls}" href="{e(href)}"><span>{e(label)}</span><strong>{n}</strong></a>'
                            for label, n, href, cls in cards)
        up_rows = "".join(
            f'<tr><td>{deadline_cell(o["fecha_limite"])}</td><td><a href="/oportunidad/{e(o["id"])}">{e(o["nombre"] or "")}</a>'
            f'<br><small class="muted">{e(o["numero_procedimiento"] or "")} · {e(o["institucion"] or "")}</small></td>'
            f'<td>{badge(o["estado"])}</td><td>{badge(o["conveniencia"])}</td></tr>' for o in d["proximas"])
        upcoming = (f'<table class="grid"><thead><tr><th>Cierre</th><th>Oportunidad</th><th>Estado</th><th>Conveniencia</th></tr></thead>'
                    f'<tbody>{up_rows}</tbody></table>') if up_rows else '<p class="muted">No hay cierres próximos pendientes.</p>'
        note_html = "".join(f'<li class="n-{e(n["nivel"] or "info")}"><small>{e(fmt_dt(n["created_at"]))}</small> '
                            f'{self.opp_link(n["opp_id"], n["mensaje"])}</li>' for n in notes) or '<li class="muted">Sin notificaciones nuevas.</li>'
        run_html = "".join(f'<tr><td>{e(r["tipo"])}</td><td>{e(fmt_dt(r["finished_at"] or r["started_at"]))}</td>'
                           f'<td><small>{e(summarize_run(r["resumen"]))}</small></td></tr>' for r in runs)
        rep = (f'<a class="btn" href="/informe/{last_report["id"]}">Último informe ({e(last_report["tipo"])}, {e(fmt_dt(last_report["created_at"]))})</a>'
               if last_report else '<span class="muted">Aún no hay informes.</span>')
        body = f"""
<section class="head"><div><h1>Resumen</h1><p class="muted">Última búsqueda: {e(fmt_dt(d['ultima_busqueda'])) if d['ultima_busqueda'] else 'nunca'}
 · Último seguimiento: {e(fmt_dt(d['ultimo_seguimiento'])) if d['ultimo_seguimiento'] else 'nunca'}</p></div><div>{rep}</div></section>
<section class="kpis">{card_html}</section>
<section class="cols">
 <div class="card"><h2>Próximos cierres</h2>{upcoming}</div>
 <div class="card"><h2>Notificaciones <a class="small" href="/notificaciones">ver todas ({d['notificaciones_sin_leer']} sin leer)</a></h2><ul class="notes">{note_html}</ul></div>
</section>
<section class="card"><h2>Corridas recientes</h2><table class="grid"><thead><tr><th>Tipo</th><th>Fecha</th><th>Resultado</th></tr></thead><tbody>{run_html}</tbody></table>
<p class="muted small">Oportunidades no relacionadas descartadas automáticamente: {d['no_relacionadas']}
 (<a href="/oportunidades?relevancia=No+relacionada">ver</a>)</p></section>"""
        return self.send_html(layout("Resumen", body, sess, "/"))

    def page_list(self, q: dict, sess: dict):
        where, params = [], []
        if q.get("relevancia"):
            where.append("relevancia=?"); params.append(q["relevancia"])
        elif not q.get("todas"):
            where.append("COALESCE(relevancia,'')<>'No relacionada'")
        if q.get("estado"):
            where.append("estado=?"); params.append(q["estado"])
        grupos = {"aprobadas": [APROBADA, PEND_AUT_PRESENTACION, PRESENTACION_PENDIENTE],
                  "presentadas": [PRESENTADA, "En evaluación", SUBSANACION, ADJUDICADA, NO_ADJUDICADA],
                  "activas": ["Nueva", "En análisis", PEND_APROBACION, APROBADA, PEND_AUT_PRESENTACION, PRESENTACION_PENDIENTE,
                              PRESENTADA, "En evaluación", SUBSANACION, "Pendiente de verificación"]}
        if q.get("grupo") in grupos:
            g = grupos[q["grupo"]]
            where.append(f"estado IN ({','.join('?' * len(g))})"); params.extend(g)
        if q.get("tipo"):
            where.append("tipo_servicio=?"); params.append(q["tipo"])
        if q.get("conveniencia"):
            where.append("conveniencia=?"); params.append(q["conveniencia"])
        if q.get("institucion"):
            where.append("institucion=?"); params.append(q["institucion"])
        if q.get("ubicacion"):
            where.append("(COALESCE(ubicacion,'') LIKE ? OR COALESCE(provincia,'') LIKE ?)")
            params += [f"%{q['ubicacion']}%"] * 2
        if q.get("q"):
            where.append("(nombre LIKE ? OR institucion LIKE ? OR numero_procedimiento LIKE ? OR id LIKE ?)")
            params += [f"%{q['q']}%"] * 4
        if q.get("desde"):
            where.append("substr(fecha_limite,1,10)>=?"); params.append(q["desde"])
        if q.get("hasta"):
            where.append("substr(fecha_limite,1,10)<=?"); params.append(q["hasta"])
        if q.get("pub_desde"):
            where.append("substr(fecha_publicacion,1,10)>=?"); params.append(q["pub_desde"])
        for key, op in (("pmin", ">="), ("pmax", "<=")):
            try:
                if q.get(key):
                    val = float(q[key].replace(".", "").replace(",", ".")) if "," in q[key] else float(q[key])
                    where.append(f"presupuesto_oficial {op} ?"); params.append(val)
            except ValueError:
                pass
        if q.get("nuevas") == "hoy":
            where.append("substr(first_seen,1,10)=?"); params.append(now_cr().strftime("%Y-%m-%d"))
        elif q.get("nuevas") == "semana":
            where.append("substr(first_seen,1,10)>=?"); params.append((now_cr() - timedelta(days=7)).strftime("%Y-%m-%d"))
        order = {"cierre": "fecha_limite ASC", "publicacion": "fecha_publicacion DESC", "presupuesto": "presupuesto_oficial DESC",
                 "recientes": "first_seen DESC"}.get(q.get("orden", "cierre"), "fecha_limite ASC")
        sql = "SELECT * FROM opportunities" + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {order} LIMIT 500"
        conn = db.connect()
        try:
            rows = [dict(r) for r in conn.execute(sql, params)]
            insts = [r[0] for r in conn.execute("SELECT DISTINCT institucion FROM opportunities WHERE institucion IS NOT NULL ORDER BY institucion")]
        finally:
            conn.close()
        g = lambda k: e(q.get(k, ""))  # noqa: E731
        filters = f"""<form class="filters card" method="get" action="/oportunidades">
<label>Buscar<input name="q" value="{g('q')}" placeholder="nombre, institución o número"></label>
<label>Estado<select name="estado">{options(ESTADOS, q.get('estado'))}</select></label>
<label>Tipo de servicio<select name="tipo">{options(TIPOS_SERVICIO, q.get('tipo'))}</select></label>
<label>Conveniencia<select name="conveniencia">{options(CONVENIENCIAS, q.get('conveniencia'))}</select></label>
<label>Relevancia<select name="relevancia">{options(RELEVANCIAS, q.get('relevancia'), 'Relacionadas')}</select></label>
<label>Institución<select name="institucion">{options(insts, q.get('institucion'))}</select></label>
<label>Ubicación<input name="ubicacion" value="{g('ubicacion')}" placeholder="provincia, cantón..."></label>
<label>Cierre desde<input type="date" name="desde" value="{g('desde')}"></label>
<label>Cierre hasta<input type="date" name="hasta" value="{g('hasta')}"></label>
<label>Presupuesto mín.<input name="pmin" value="{g('pmin')}" inputmode="decimal"></label>
<label>Presupuesto máx.<input name="pmax" value="{g('pmax')}" inputmode="decimal"></label>
<label>Orden<select name="orden">{options(['cierre', 'recientes', 'publicacion', 'presupuesto'], q.get('orden', 'cierre'), None)}</select></label>
<div class="actions"><button class="btn primary" type="submit">Filtrar</button><a class="btn" href="/oportunidades">Limpiar</a></div></form>"""
        trs = []
        for o in rows:
            pdf = f'<a href="/pdf/{e(o["id"])}">PDF</a>' if o.get("pdf_path") else '<span class="muted">—</span>'
            trs.append(
                f'<tr><td>{deadline_cell(o["fecha_limite"])}</td>'
                f'<td><a href="/oportunidad/{e(o["id"])}"><strong>{e(o["nombre"] or "")}</strong></a>'
                f'<br><small class="muted">{e(o["numero_procedimiento"] or "")}</small></td>'
                f'<td>{e(o["institucion"] or "")}</td><td>{e(o["tipo_servicio"] or "")}</td><td>{e(o["ubicacion"] or "—")}</td>'
                f'<td class="num">{e(fmt_money(o["presupuesto_oficial"], o["moneda"])) if o["presupuesto_oficial"] is not None else "<small class=muted>No publicado</small>"}</td>'
                f'<td>{badge(o["conveniencia"])}</td><td>{badge(o["estado"])}</td><td>{pdf}</td></tr>')
        table = ('<div class="scroll"><table class="grid"><thead><tr><th>Cierre</th><th>Oportunidad</th><th>Institución</th><th>Tipo</th>'
                 '<th>Ubicación</th><th>Presupuesto</th><th>Conveniencia</th><th>Estado</th><th></th></tr></thead><tbody>'
                 + "".join(trs) + "</tbody></table></div>") if trs else '<p class="muted">No hay oportunidades con esos filtros.</p>'
        body = f'<section class="head"><h1>Oportunidades <small class="muted">({len(rows)})</small></h1></section>{filters}<section class="card">{table}</section>'
        return self.send_html(layout("Oportunidades", body, sess, "/oportunidades"))

    def page_detail(self, opp_id: str, sess: dict, q: dict):
        conn = db.connect()
        try:
            o = db.get_opp(conn, opp_id)
            if not o:
                return self.text_error(404, "Oportunidad no encontrada.")
            hist = db.history(conn, opp_id)
            evs = db.events(conn, opp_id)
            docs = db.documents(conn, opp_id)
            prices = db.prices(conn, opp_id)
            audit = conn.execute("SELECT * FROM audit_log WHERE opp_id=? ORDER BY id DESC LIMIT 30", (opp_id,)).fetchall()
        finally:
            conn.close()
        a = o.get("analisis") or {}
        s = o.get("sicop") or {}
        msg = q.get("ok") or q.get("error")
        flash = f'<p class="alert {"bad" if q.get("error") else "ok"}">{e(msg)}</p>' if msg else ""
        price_badge = badge(o.get("precio_estado"))
        info = kv([
            ("Institución", e(o["institucion"] or "")),
            ("N.º de procedimiento", e(o["numero_procedimiento"] or "") + f' <small class="muted">(N.º SICOP {e(o["id"])})</small>'),
            ("Tipo de procedimiento", e(o.get("tipo_procedimiento") or "—")),
            ("Ubicación", e(o.get("ubicacion") or "No especificada en SICOP")),
            ("Publicación", e(fmt_dt(o.get("fecha_publicacion")))),
            ("Fecha y hora límite", deadline_cell(o.get("fecha_limite"))),
            ("Apertura de ofertas", e(fmt_dt(o.get("fecha_apertura")))),
            ("Estado en SICOP", e(o.get("estado_sicop") or "—")),
            ("Tipo de servicio", e(o.get("tipo_servicio") or "—")),
            ("Cantidad de equipos", e(o.get("cantidad_equipos") or "No especificada")),
            ("Presupuesto oficial", (e(fmt_money(o["presupuesto_oficial"], o.get("moneda"))) + f' <small class="muted">({e(o.get("presupuesto_fuente") or "SICOP")})</small>')
             if o.get("presupuesto_oficial") is not None else '<span class="muted">No publicado en SICOP</span>'),
            ("Precio de nuestra oferta", f'{price_badge} {e(fmt_money(o["precio_monto"], o.get("moneda"))) if o.get("precio_monto") is not None else ""}'
             + (f' <small class="muted">({e(o.get("precio_origen") or "")})</small>' if o.get("precio_origen") else "")),
            ("Enlace", f'<a href="{e(o.get("enlace") or "#")}" target="_blank" rel="noopener noreferrer">Abrir en SICOP</a>' if o.get("enlace") else "—"),
        ])
        sections = [
            ("Resumen", items_list(a.get("resumen"))),
            ("Qué necesita la institución", items_list(a.get("que_necesita"))),
            ("Trabajo a realizar", items_list(a.get("trabajo_a_realizar"))),
            ("Qué incluye", items_list(a.get("incluye"))),
            ("Materiales y equipos", items_list(a.get("materiales_equipos"))),
            ("Requisitos técnicos", items_list(a.get("requisitos_tecnicos"))),
            ("Requisitos de la empresa", items_list(a.get("requisitos_empresa"))),
            ("Documentación solicitada", items_list(a.get("documentacion"))),
            ("Fechas importantes", items_list(a.get("fechas_importantes"))),
            ("Riesgos y condiciones especiales", items_list(a.get("riesgos"))),
            ("Datos que faltan o no se pudieron verificar", items_list(a.get("datos_faltantes"), "Ninguno identificado.")),
        ]
        analysis = "".join(f"<h3>{e(t)}</h3>{c}" for t, c in sections)
        lines = s.get("lineas") or []
        line_rows = "".join(
            f'<tr><td>{e(str(l.get("partida") or ""))}.{e(str(l.get("linea") or ""))}</td><td>{e(l.get("desc") or "")}</td>'
            f'<td class="num">{e(str(l.get("cant") or ""))} {e(l.get("unidad") or "")}</td>'
            f'<td class="num">{e(fmt_money(l.get("precio_ref_unit"), l.get("moneda"))) if l.get("precio_ref_unit") not in (None, "", 0) else "—"}</td></tr>'
            for l in lines)
        lines_html = (f'<div class="scroll"><table class="grid"><thead><tr><th>Línea</th><th>Descripción</th><th>Cantidad</th>'
                      f'<th>Precio ref. unitario (SICOP)</th></tr></thead><tbody>{line_rows}</tbody></table></div>') if line_rows else '<p class="muted">Sin líneas publicadas.</p>'
        c = s.get("contrato") or {}
        gtz = s.get("garantias") or {}
        cond = kv([(k, e(str(v))) for k, v in (
            ("Vigencia del contrato", c.get("vigencia")), ("Prórroga", c.get("prorroga")), ("Modalidad de entrega", c.get("modalidad_entrega")),
            ("Detalle de entrega", c.get("detalle_entrega")), ("Vigencia de la oferta", c.get("vigencia_oferta")),
            ("Garantía de participación", gtz.get("participacion")), ("Garantía de cumplimiento", gtz.get("cumplimiento")),
            ("Multas", s.get("multas")), ("Cláusula penal", s.get("clausula_penal"))) if v])
        price_rows = "".join(
            f'<tr><td>{e(p["tipo"])}</td><td class="num">{e(fmt_money(p["monto"], p["moneda"]))}</td><td>{e(p["estado"] or "")}</td>'
            f'<td><small>{e(p["origen"] or "")}{(" · " + e(p["notas"])) if p["notas"] else ""}</small></td><td><small>{e(fmt_dt(p["created_at"]))} · {e(p["created_by"] or "")}</small></td></tr>'
            for p in prices)
        prices_html = (f'<table class="grid"><thead><tr><th>Tipo</th><th>Monto</th><th>Estado</th><th>Origen / notas</th><th>Registro</th></tr></thead>'
                       f'<tbody>{price_rows}</tbody></table>') if price_rows else '<p class="muted">Sin precios registrados. Estado: Pendiente de cotización.</p>'
        doc_rows = "".join(f'<li>{e(d["nombre"] or d["archivo"] or "")} <small class="muted">{e(d["archivo"] or "")} {e(d["size_mb"] or "")} MB</small></li>' for d in docs)
        offer_dir = OFFERS_DIR / opp_id
        offer_files = sorted(p for p in offer_dir.iterdir() if p.is_file()) if offer_dir.is_dir() else []
        offer_html = "".join(f'<li><a href="/oferta/{e(opp_id)}/{urllib.parse.quote(p.name)}">{e(p.name)}</a></li>' for p in offer_files)
        ev_rows = "".join(f'<tr><td><small>{e(fmt_dt(x["fecha_evento"] or x["at"]))}</small></td><td>{e(x["tipo"] or "")}</td>'
                          f'<td>{e(x["titulo"] or "")}<br><small class="muted">{e((x["detalle"] or "")[:400])}</small></td></tr>' for x in evs)
        hist_rows = "".join(f'<tr><td><small>{e(fmt_dt(h["at"]))}</small></td><td>{e(h["estado_anterior"] or "—")} → <strong>{e(h["estado_nuevo"])}</strong></td>'
                            f'<td><small>{e(h["fuente"] or "")}</small></td><td><small>{e(h["detalle"] or "")}{("<br>Evidencia: " + e(h["evidencia"])) if h["evidencia"] else ""}</small></td></tr>'
                            for h in hist)
        audit_rows = "".join(f'<tr><td><small>{e(fmt_dt(x["at"]))}</small></td><td>{e(x["usuario"] or "")}</td><td>{e(x["accion"])}</td>'
                             f'<td><small>{e(x["detalle"] or "")}</small></td></tr>' for x in audit)
        pdf_link = f'<a class="btn" href="/pdf/{e(opp_id)}">Descargar PDF</a>' if o.get("pdf_path") else '<span class="muted small">PDF pendiente (se genera en la próxima corrida)</span>'
        body = f"""
<section class="head"><div><p class="muted"><a href="/oportunidades">← Oportunidades</a></p>
<h1>{e(o['nombre'] or '')}</h1><p>{badge(o['estado'])} {badge(o.get('conveniencia'))} {badge(o.get('relevancia'))}</p>
<p class="muted">{e(o.get('conveniencia_motivo') or '')}</p></div><div class="stack">{pdf_link}
{f'<a class="btn" href="{e(o["enlace"])}" target="_blank" rel="noopener noreferrer">Ver en SICOP</a>' if o.get('enlace') else ''}</div></section>
{flash}
<section class="cols"><div class="card"><h2>Datos de la oportunidad</h2>{info}</div>
<div class="card actions-card"><h2>Decisiones</h2>{self.action_forms(o, sess)}</div></section>
<section class="card"><h2>Análisis</h2>{analysis}</section>
<section class="card"><h2>Líneas publicadas en SICOP</h2>{lines_html}</section>
<section class="card"><h2>Condiciones del contrato y garantías</h2>{cond or '<p class="muted">No especificadas.</p>'}</section>
<section class="cols"><div class="card"><h2>Precios</h2>{prices_html}{self.price_forms(o, sess)}</div>
<div class="card"><h2>Documentos</h2><h3>Publicados en SICOP</h3><ul>{doc_rows or '<li class="muted">Ninguno listado.</li>'}</ul>
<h3>Paquete de oferta preparado</h3><ul>{offer_html or '<li class="muted">Aún no preparado (se prepara cuando la oportunidad es aprobada).</li>'}</ul></div></section>
<section class="card"><h2>Avisos y cambios en SICOP</h2>{('<div class="scroll"><table class="grid"><tbody>' + ev_rows + '</tbody></table></div>') if ev_rows else '<p class="muted">Sin avisos.</p>'}</section>
<section class="card"><h2>Historial de estados</h2><div class="scroll"><table class="grid"><tbody>{hist_rows}</tbody></table></div></section>
<section class="card"><h2>Auditoría de esta oportunidad</h2>{('<div class="scroll"><table class="grid"><tbody>' + audit_rows + '</tbody></table></div>') if audit_rows else '<p class="muted">Sin acciones registradas.</p>'}</section>"""
        return self.send_html(layout(o["nombre"] or "Oportunidad", body, sess, "/oportunidades"))

    def action_forms(self, o: dict, sess: dict) -> str:
        oid = e(o["id"])
        csrf = f'<input type="hidden" name="csrf" value="{e(sess["csrf"])}">'
        st = o["estado"]
        blocks = []

        def form(action: str, inner: str, label: str, cls: str = "primary") -> str:
            return (f'<form method="post" action="/oportunidad/{oid}/accion" class="act">{csrf}'
                    f'<input type="hidden" name="accion" value="{action}">{inner}<button class="btn {cls}" type="submit">{e(label)}</button></form>')

        if st in PRE_DECISION or (st == "Pendiente de verificación" and not o.get("approved_at")):
            blocks.append('<p class="step">Paso 1 · Aprobación de la oportunidad (decide si se cotiza / contacta). No presenta ninguna oferta.</p>')
            blocks.append(form("aprobar", '<label>Comentario (opcional)<input name="nota" maxlength="500"></label>', "Aprobar oportunidad", "ok"))
            blocks.append(form("rechazar", '<label>Motivo del rechazo (obligatorio)<input name="motivo" required maxlength="500"></label>', "Rechazar", "bad"))
        elif st == APROBADA:
            blocks.append('<p class="step">Paso 2 · Claude prepara el paquete de oferta (requisitos, documentos y precio pendiente). '
                          'Cuando esté listo pasa a “Pendiente de autorización de presentación”.</p>')
            blocks.append(form("a_autorizacion", '<label>Nota (opcional)<input name="nota" maxlength="500"></label>', "Paquete listo: pasar a autorización", ""))
            blocks.append(form("rechazar", '<label>Motivo para desistir (obligatorio)<input name="motivo" required maxlength="500"></label>', "Desistir / rechazar", "bad"))
        elif st == PEND_AUT_PRESENTACION:
            ready = o.get("precio_estado") == PRECIO_APROBADO
            warn = "" if ready else '<p class="alert bad">Primero apruebe el precio de la oferta (sección Precios).</p>'
            blocks.append('<p class="step">Paso 3 · Autorización expresa para presentar la oferta. Es una decisión separada de la aprobación.</p>' + warn)
            blocks.append(form("autorizar_presentacion",
                               '<label class="check"><input type="checkbox" name="confirmo" value="si" required> Revisé precio, requisitos y documentos, '
                               'y autorizo presentar esta oferta en SICOP.</label>', "Autorizar presentación", "ok" if ready else "disabled"))
            blocks.append(form("rechazar", '<label>Motivo para no presentar (obligatorio)<input name="motivo" required maxlength="500"></label>', "No presentar", "bad"))
        elif st == PRESENTACION_PENDIENTE:
            blocks.append('<p class="step">Paso 4 · La oferta se presenta en SICOP con Firma Digital (lo hace una persona). '
                          'Después registre aquí el número de oferta.</p>')
            blocks.append(form("marcar_presentada", '<label>Número de oferta en SICOP (obligatorio)<input name="numero_oferta" required maxlength="80"></label>'
                                                    '<label>Fecha de presentación<input type="datetime-local" name="fecha"></label>', "Marcar como presentada", "ok"))
        else:
            blocks.append(f'<p class="step">Estado actual: {badge(st)}. El seguimiento automático revisa SICOP y actualiza con evidencia.</p>')
        if o.get("submission_authorized_at"):
            blocks.append(f'<p class="small muted">Presentación autorizada: {e(fmt_dt(o["submission_authorized_at"]))}</p>')
        if o.get("offer_number"):
            blocks.append(f'<p class="small">Oferta N.º {e(o["offer_number"])} · presentada {e(fmt_dt(o.get("submitted_at")))}</p>')
        if o.get("rejection_reason"):
            blocks.append(f'<p class="small muted">Motivo de rechazo: {e(o["rejection_reason"])}</p>')
        if o.get("adjudicatario"):
            blocks.append(f'<p class="small">Adjudicatario: {e(o["adjudicatario"])} {e(o.get("adjudicatario_id") or "")}</p>')
        manual = (f'<details><summary>Cambio manual de estado</summary>'
                  + form("cambio_manual",
                         f'<label>Nuevo estado<select name="estado" required>{options(ESTADOS, None, "Seleccione...")}</select></label>'
                         '<label>Detalle (obligatorio)<input name="detalle" required maxlength="500"></label>'
                         '<label>Evidencia (obligatoria para Adjudicada, No adjudicada, Cancelada y Requiere subsanación: enlace o documento oficial)'
                         '<input name="evidencia" maxlength="800"></label>'
                         '<label>Adjudicatario (si aplica)<input name="adjudicatario" maxlength="200"></label>'
                         '<label>Cédula del adjudicatario (si aplica)<input name="adjudicatario_id" maxlength="40"></label>', "Guardar cambio", "")
                  + "</details>")
        return "".join(blocks) + manual

    def price_forms(self, o: dict, sess: dict) -> str:
        oid = e(o["id"])
        csrf = f'<input type="hidden" name="csrf" value="{e(sess["csrf"])}">'
        out = (f'<details><summary>Proponer precio de oferta</summary><form method="post" action="/oportunidad/{oid}/accion" class="act">{csrf}'
               '<input type="hidden" name="accion" value="proponer_precio">'
               '<label>Monto total<input name="monto" required inputmode="decimal" placeholder="1500000.00"></label>'
               f'<label>Moneda<select name="moneda">{options(["CRC", "USD"], o.get("moneda") or "CRC", None)}</select></label>'
               '<label>Base del cálculo (obligatorio)<input name="notas" required maxlength="500" placeholder="cotización de proveedor, tarifas..."></label>'
               '<button class="btn" type="submit">Guardar precio propuesto</button></form></details>')
        if o.get("precio_estado") == PRECIO_PROPUESTO:
            out += (f'<form method="post" action="/oportunidad/{oid}/accion" class="act">{csrf}<input type="hidden" name="accion" value="aprobar_precio">'
                    f'<label class="check"><input type="checkbox" name="confirmo" value="si" required> Apruebo el precio {e(fmt_money(o.get("precio_monto"), o.get("moneda")))}</label>'
                    '<button class="btn ok" type="submit">Aprobar precio</button></form>')
        return out

    # ---- actions
    def action(self, opp_id: str, f: dict, sess: dict):
        user, ip = sess["usuario"], self.ip()
        acc = f.get("accion", "")
        back = f"/oportunidad/{urllib.parse.quote(opp_id)}"

        def fail(msg: str):
            return self.redirect(back + "?error=" + urllib.parse.quote(msg))

        with db.tx() as conn:
            o = db.get_opp(conn, opp_id)
            if not o:
                return self.text_error(404, "Oportunidad no encontrada.")
            st = o["estado"]
            src = f"panel ({user})"
            if acc == "aprobar":
                if st not in PRE_DECISION and st != "Pendiente de verificación":
                    return fail("La oportunidad ya no está pendiente de aprobación.")
                db.set_status(conn, opp_id, APROBADA, src, f.get("nota") or "Aprobada en el panel", extra={"approved_at": now_iso()})
                db.notify(conn, f"Aprobada: {o['nombre'][:90]}. Claude preparará el paquete de oferta y el seguimiento la vigilará.", opp_id, "aprobacion")
                msg = "Oportunidad aprobada. Entra en preparación de oferta y seguimiento automático."
            elif acc == "rechazar":
                motivo = f.get("motivo", "")
                if not motivo:
                    return fail("El motivo del rechazo es obligatorio.")
                if st not in PRE_DECISION | {APROBADA, PEND_AUT_PRESENTACION, PRESENTACION_PENDIENTE, "Pendiente de verificación"}:
                    return fail("No se puede rechazar en el estado actual.")
                db.set_status(conn, opp_id, RECHAZADA, src, motivo, extra={"rejected_at": now_iso(), "rejection_reason": motivo})
                msg = "Oportunidad rechazada."
            elif acc == "a_autorizacion":
                if st != APROBADA:
                    return fail("Solo una oportunidad aprobada puede pasar a autorización.")
                db.set_status(conn, opp_id, PEND_AUT_PRESENTACION, src, f.get("nota") or "Paquete de oferta revisado; pendiente de autorización")
                msg = "Pendiente de autorización de presentación."
            elif acc == "autorizar_presentacion":
                if st != PEND_AUT_PRESENTACION:
                    return fail("La oportunidad no está pendiente de autorización.")
                if f.get("confirmo") != "si":
                    return fail("Debe marcar la confirmación expresa.")
                if o.get("precio_estado") != PRECIO_APROBADO:
                    return fail("Apruebe primero el precio de la oferta.")
                db.set_status(conn, opp_id, PRESENTACION_PENDIENTE, src,
                              f"Autorización expresa de presentación por {user} (precio {fmt_money(o.get('precio_monto'), o.get('moneda'))})",
                              extra={"submission_authorized_at": now_iso()})
                db.notify(conn, f"Presentación autorizada: {o['numero_procedimiento']}. Debe presentarse en SICOP con Firma Digital antes de {fmt_dt(o['fecha_limite'])}.",
                          opp_id, "autorizacion", "urgente")
                msg = "Presentación autorizada. Presente la oferta en SICOP con Firma Digital y registre el número aquí."
            elif acc == "marcar_presentada":
                num = f.get("numero_oferta", "")
                if st != PRESENTACION_PENDIENTE:
                    return fail("Solo se marca como presentada una oferta con presentación autorizada.")
                if not num:
                    return fail("El número de oferta es obligatorio.")
                fecha = (f.get("fecha") or now_iso()).replace(" ", "T")
                db.set_status(conn, opp_id, PRESENTADA, src, f"Oferta N.º {num} presentada en SICOP", evidencia=f"Número de oferta SICOP {num}",
                              extra={"submitted_at": fecha, "offer_number": num})
                msg = "Oferta registrada como presentada. El seguimiento revisará su evaluación y resultado."
            elif acc == "cambio_manual":
                nuevo, detalle, evid = f.get("estado", ""), f.get("detalle", ""), f.get("evidencia", "")
                if nuevo not in ESTADOS:
                    return fail("Estado no válido.")
                if not detalle:
                    return fail("El detalle es obligatorio.")
                if nuevo in EVIDENCE_REQUIRED and not evid:
                    return fail(f"Para marcar '{nuevo}' se requiere evidencia verificable (enlace o documento oficial).")
                extra = {}
                if nuevo in (ADJUDICADA, NO_ADJUDICADA):
                    extra = {"resultado": nuevo, "resultado_evidencia": evid}
                    if f.get("adjudicatario"):
                        extra["adjudicatario"] = f["adjudicatario"]
                    if f.get("adjudicatario_id"):
                        extra["adjudicatario_id"] = f["adjudicatario_id"]
                if nuevo == RECHAZADA:
                    extra = {"rejected_at": now_iso(), "rejection_reason": detalle}
                db.set_status(conn, opp_id, nuevo, f"manual ({user})", detalle, evid, extra)
                msg = f"Estado cambiado a {nuevo}."
            elif acc == "proponer_precio":
                try:
                    raw = f.get("monto", "").replace(" ", "")
                    monto = float(raw.replace(".", "").replace(",", ".")) if "," in raw else float(raw)
                except ValueError:
                    return fail("Monto no válido.")
                if monto <= 0 or not f.get("notas"):
                    return fail("Indique un monto positivo y la base del cálculo.")
                moneda = f.get("moneda") if f.get("moneda") in ("CRC", "USD") else "CRC"
                conn.execute("INSERT INTO price_estimates(opp_id, tipo, monto, moneda, origen, estado, notas, created_at, created_by) VALUES (?,?,?,?,?,?,?,?,?)",
                             (opp_id, "propuesto", monto, moneda, "Panel", PRECIO_PROPUESTO, f["notas"], now_iso(), user))
                conn.execute("UPDATE opportunities SET precio_estado=?, precio_monto=?, precio_origen=?, moneda=?, updated_at=? WHERE id=?",
                             (PRECIO_PROPUESTO, monto, f"Propuesto por {user}: {f['notas']}"[:300], moneda, now_iso(), opp_id))
                msg = "Precio propuesto guardado (pendiente de aprobación)."
            elif acc == "aprobar_precio":
                if o.get("precio_estado") != PRECIO_PROPUESTO or f.get("confirmo") != "si":
                    return fail("No hay un precio propuesto para aprobar o falta la confirmación.")
                conn.execute("UPDATE price_estimates SET estado=? WHERE id=(SELECT MAX(id) FROM price_estimates WHERE opp_id=? AND tipo IN ('propuesto','calculado'))",
                             (PRECIO_APROBADO, opp_id))
                conn.execute("UPDATE opportunities SET precio_estado=?, updated_at=? WHERE id=?", (PRECIO_APROBADO, now_iso(), opp_id))
                msg = "Precio aprobado."
            else:
                return fail("Acción desconocida.")
            db.audit(conn, acc, user, opp_id, json.dumps({k: v for k, v in f.items() if k not in ("csrf", "accion")}, ensure_ascii=False)[:800], ip)
        refresh_pdf(opp_id)
        return self.redirect(back + "?ok=" + urllib.parse.quote(msg))

    def mark_read(self, f: dict, sess: dict):
        with db.tx() as conn:
            if f.get("id"):
                conn.execute("UPDATE notifications SET read_at=? WHERE id=? AND read_at IS NULL", (now_iso(), f["id"]))
            else:
                conn.execute("UPDATE notifications SET read_at=? WHERE read_at IS NULL", (now_iso(),))
            db.audit(conn, "notificaciones_leidas", sess["usuario"], None, f.get("id") or "todas", self.ip())
        return self.redirect("/notificaciones")

    def generate_report(self, f: dict, sess: dict):
        kind = f.get("tipo") if f.get("tipo") in ("diario", "semanal") else "diario"
        import pdfgen  # lazy: reportlab is only needed here
        path = pdfgen.summary_report(kind)
        with db.tx() as conn:
            db.audit(conn, "informe_generado", sess["usuario"], None, Path(path).name, self.ip())
        return self.redirect("/informes")

    # ---- files
    def serve_pdf(self, opp_id: str, sess: dict):
        conn = db.connect()
        try:
            o = conn.execute("SELECT pdf_path, numero_procedimiento FROM opportunities WHERE id=?", (opp_id,)).fetchone()
        finally:
            conn.close()
        if not o or not o["pdf_path"]:
            return self.text_error(404, "PDF no disponible.")
        p = Path(o["pdf_path"]).resolve()
        if PDF_DIR.resolve() not in p.parents or not p.exists():
            return self.text_error(404, "PDF no disponible.")
        return self.send_file(p, "application/pdf", p.name)

    def serve_report(self, rid: str, sess: dict):
        conn = db.connect()
        try:
            r = conn.execute("SELECT path FROM reports WHERE id=?", (rid,)).fetchone()
        finally:
            conn.close()
        if not r:
            return self.text_error(404, "Informe no encontrado.")
        p = Path(r["path"]).resolve()
        if REPORT_DIR.resolve() not in p.parents or not p.exists():
            return self.text_error(404, "Informe no disponible.")
        return self.send_file(p, "application/pdf", p.name)

    def serve_offer_file(self, opp_id: str, name: str, sess: dict):
        base = (OFFERS_DIR / opp_id).resolve()
        p = (base / name).resolve()
        if base not in p.parents or not p.is_file():
            return self.text_error(404, "Archivo no encontrado.")
        ctype = {".pdf": "application/pdf", ".md": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8",
                 ".json": "application/json; charset=utf-8", ".csv": "text/csv; charset=utf-8"}.get(p.suffix.lower(), "application/octet-stream")
        return self.send_file(p, ctype, p.name)

    # ---- other pages
    def page_notifications(self, sess: dict):
        conn = db.connect()
        try:
            rows = conn.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 300").fetchall()
        finally:
            conn.close()
        csrf = f'<input type="hidden" name="csrf" value="{e(sess["csrf"])}">'
        level_cls = {"urgente": "s-bad", "atencion": "s-warn"}

        def read_button(n) -> str:
            if n["read_at"]:
                return ""
            return (f'<form method="post" action="/notificaciones/leer">{csrf}<input type="hidden" name="id" value="{n["id"]}">'
                    '<button class="btn small" type="submit">Leída</button></form>')

        trs = "".join(
            f'<tr class="{"" if n["read_at"] else "unread"}"><td><small>{e(fmt_dt(n["created_at"]))}</small></td>'
            f'<td><span class="badge {level_cls.get(n["nivel"], "s-info")}">{e(n["nivel"] or "info")}</span></td>'
            f'<td>{self.opp_link(n["opp_id"], n["mensaje"])}</td><td>{read_button(n)}</td></tr>'
            for n in rows)
        body = (f'<section class="head"><h1>Notificaciones</h1><form method="post" action="/notificaciones/leer">{csrf}'
                f'<button class="btn" type="submit">Marcar todas como leídas</button></form></section>'
                f'<section class="card"><div class="scroll"><table class="grid"><tbody>{trs or "<tr><td class=muted>Sin notificaciones.</td></tr>"}</tbody></table></div></section>')
        return self.send_html(layout("Notificaciones", body, sess, "/notificaciones"))

    def page_reports(self, sess: dict):
        conn = db.connect()
        try:
            rows = conn.execute("SELECT * FROM reports ORDER BY id DESC LIMIT 200").fetchall()
        finally:
            conn.close()
        csrf = f'<input type="hidden" name="csrf" value="{e(sess["csrf"])}">'
        trs = "".join(f'<tr><td>{e(fmt_dt(r["created_at"]))}</td><td>{e(r["tipo"])}</td><td><small>{e(summarize_run(r["resumen"]))}</small></td>'
                      f'<td><a class="btn small" href="/informe/{r["id"]}">Abrir PDF</a></td></tr>' for r in rows)
        body = (f'<section class="head"><h1>Informes</h1><form method="post" action="/informes/generar" class="inline">{csrf}'
                f'<select name="tipo"><option value="diario">Diario</option><option value="semanal">Semanal</option></select>'
                f'<button class="btn" type="submit">Generar ahora</button></form></section>'
                f'<section class="card"><div class="scroll"><table class="grid"><thead><tr><th>Fecha</th><th>Tipo</th><th>Resumen</th><th></th></tr></thead>'
                f'<tbody>{trs or "<tr><td colspan=4 class=muted>Sin informes.</td></tr>"}</tbody></table></div></section>')
        return self.send_html(layout("Informes", body, sess, "/informes"))

    def page_activity(self, sess: dict):
        conn = db.connect()
        try:
            hist = conn.execute("SELECT h.*, o.nombre, o.numero_procedimiento FROM status_history h LEFT JOIN opportunities o ON o.id=h.opp_id "
                                "ORDER BY h.id DESC LIMIT 200").fetchall()
            audit = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 300").fetchall()
            runs = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 60").fetchall()
        finally:
            conn.close()
        h_rows = "".join(f'<tr><td><small>{e(fmt_dt(h["at"]))}</small></td><td>{self.opp_link(h["opp_id"], h["numero_procedimiento"] or h["opp_id"])}</td>'
                         f'<td>{e(h["estado_anterior"] or "—")} → <strong>{e(h["estado_nuevo"])}</strong></td><td><small>{e(h["fuente"] or "")}</small></td>'
                         f'<td><small>{e((h["detalle"] or "")[:200])}</small></td></tr>' for h in hist)
        a_rows = "".join(f'<tr><td><small>{e(fmt_dt(x["at"]))}</small></td><td>{e(x["usuario"] or "")}</td><td>{e(x["accion"])}</td>'
                         f'<td>{self.opp_link(x["opp_id"], x["opp_id"]) if x["opp_id"] else ""}</td><td><small>{e((x["detalle"] or "")[:200])}</small></td>'
                         f'<td><small>{e(x["ip"] or "")}</small></td></tr>' for x in audit)
        r_rows = "".join(f'<tr><td>{e(r["tipo"])}</td><td><small>{e(fmt_dt(r["started_at"]))}</small></td><td><small>{e(fmt_dt(r["finished_at"]))}</small></td>'
                         f'<td><small>{e(summarize_run(r["resumen"]))}</small></td><td><small>{e((r["errores"] or "")[:200])}</small></td></tr>' for r in runs)
        body = (f'<section class="head"><h1>Actividad y auditoría</h1></section>'
                f'<section class="card"><h2>Cambios de estado</h2><div class="scroll"><table class="grid"><tbody>{h_rows}</tbody></table></div></section>'
                f'<section class="card"><h2>Corridas</h2><div class="scroll"><table class="grid"><thead><tr><th>Tipo</th><th>Inicio</th><th>Fin</th><th>Resumen</th><th>Errores</th></tr></thead><tbody>{r_rows}</tbody></table></div></section>'
                f'<section class="card"><h2>Registro de auditoría</h2><div class="scroll"><table class="grid"><thead><tr><th>Fecha</th><th>Usuario</th><th>Acción</th><th>Oportunidad</th><th>Detalle</th><th>IP</th></tr></thead><tbody>{a_rows}</tbody></table></div></section>')
        return self.send_html(layout("Actividad", body, sess, "/actividad"))

    @staticmethod
    def opp_link(opp_id: str | None, text: str | None) -> str:
        if not opp_id:
            return e(text or "")
        return f'<a href="/oportunidad/{e(opp_id)}">{e(text or opp_id)}</a>'


# ---------------------------------------------------------------- page chrome
def page_shell(title: str, body: str) -> str:
    return (f'<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{e(title)} · SICOP Monitor</title><link rel="stylesheet" href="/static/style.css"></head>'
            f'<body class="bare"><main>{body}</main></body></html>')


def layout(title: str, body: str, sess: dict, active: str) -> str:
    conn = db.connect()
    try:
        unread = conn.execute("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL").fetchone()[0]
        pend = conn.execute("SELECT COUNT(*) FROM opportunities WHERE estado=?", (PEND_APROBACION,)).fetchone()[0]
    finally:
        conn.close()
    nav = [("/", "Resumen", ""), ("/oportunidades", "Oportunidades", f'<span class="pill">{pend}</span>' if pend else ""),
           ("/notificaciones", "Notificaciones", f'<span class="pill">{unread}</span>' if unread else ""),
           ("/informes", "Informes", ""), ("/actividad", "Actividad", "")]
    links = "".join(f'<a class="{"active" if href == active else ""}" href="{href}">{e(label)}{extra}</a>' for href, label, extra in nav)
    return (f'<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{e(title)} · SICOP Monitor</title><link rel="stylesheet" href="/static/style.css"></head><body>'
            f'<header class="top"><a class="brand" href="/">SICOP <span>Monitor</span></a><nav>{links}</nav>'
            f'<form method="post" action="/logout" class="logout"><input type="hidden" name="csrf" value="{e(sess["csrf"])}">'
            f'<span class="muted small">{e(sess["usuario"])}</span><button class="btn small" type="submit">Salir</button></form></header>'
            f'<main>{body}</main><footer class="muted small">Sistema privado · No presenta ofertas en SICOP: toda presentación requiere '
            f'autorización expresa y Firma Digital de una persona.</footer></body></html>')


def summarize_run(resumen: str | None) -> str:
    if not resumen:
        return ""
    try:
        d = json.loads(resumen)
    except json.JSONDecodeError:
        return resumen[:200]
    if isinstance(d, dict):
        return ", ".join(f"{k.replace('_', ' ')}: {v if not isinstance(v, (list, dict)) else len(v)}" for k, v in d.items())[:300]
    return str(d)[:300]


def refresh_pdf(opp_id: str) -> None:
    """Regenerate the opportunity PDF so it reflects the latest decision (best effort)."""
    try:
        import pdfgen
        pdfgen.opportunity_pdf(opp_id)
    except Exception:
        traceback.print_exc()


def main():
    db.init_db()
    if HOST not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("Por seguridad el panel solo escucha en 127.0.0.1 (revise config.json -> panel.host).")
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    sys.stderr.write(f"{ts()} Panel SICOP en http://{HOST}:{PORT}\n")
    sys.stderr.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
