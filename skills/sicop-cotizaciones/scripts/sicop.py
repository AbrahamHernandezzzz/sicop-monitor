"""SICOP Monitor command line. Run with:  python scripts/sicop.py <command> [...]

Commands used by the Claude skill (see skill/sicop-cotizaciones/SKILL.md):
  init                       create the database and folders
  params                     JSON with the collector parameters (keywords, codes, known ids...)
  juntar <carpeta> <nombre>  join <nombre>_1.part, <nombre>_2.part... (page chunks saved verbatim) -> <nombre>.json
  armar <carpeta>            join base.json (SICOP facts from __sicop.base()) + analisis.json -> corrida.json
  ingest <corrida.json>      store the analysed opportunities of a search run (dedupes by N.º SICOP)
  tracked                    JSON list of opportunities the follow-up must check
  followup <seguimiento.json> apply follow-up results (status changes need evidence)
  oferta <id>                build the offer package checklist in data/ofertas/<id>/ (approved opportunities only)
  precio <id> --monto N --origen TEXTO   register a price calculated ONLY from config/tarifas.json (needs approval in the panel)
  finish <busqueda|seguimiento>  expire overdue, PDFs, report, backup, start panel; prints a summary
  pdfs [--all | --id ID]     (re)generate opportunity PDFs
  report <diario|semanal>    generate the summary PDF
  expire                     mark overdue opportunities as 'Vencida'
  backup                     copy the database to data/respaldos (keeps N copies)
  status                     dashboard counters as JSON
  set-password               create / change the panel user and password
  panel [--open]             start the local panel if it is not running
  selftest                   validate the installation (no SICOP access)
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
for _stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252: print UTF-8 instead.
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

import db  # noqa: E402
from common import (ADJUDICADA, APROBADA, AUTH_FILE, BACKUP_DIR, CANCELADA, CONFIG, CONVENIENCIAS, DB_PATH,  # noqa: E402
                    EN_ANALISIS, EN_EVALUACION, ESTADOS, LOG_DIR, NO_ADJUDICADA, NUEVA, PEND_APROBACION,
                    PEND_VERIFICACION, PRE_PRESENTACION, PRECIO_PENDIENTE, PRESENTADA, RELEVANCIAS, ROOT, RUNS_DIR,
                    SUBSANACION, TIPOS_SERVICIO, now_iso, today_iso)
from common import FOLLOW_DIR, OFFERS_DIR, PRECIO_PROPUESTO, fmt_dt, fmt_money  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
# How the user runs the CLI: the launcher in the data folder, or the script itself in a manual copy.
CMD_HINT = str(ROOT / "sicop.cmd") if (os.name == "nt" and ROOT != SCRIPTS.parent) else f'python "{SCRIPTS / "sicop.py"}"'


def out(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


# ---------------------------------------------------------------- params / known
def cmd_params(_):
    b = CONFIG["busqueda"]
    conn = db.connect()
    try:
        known = db.known_ids(conn)
    finally:
        conn.close()
    params = {
        "keywords": b["palabras_clave"],
        "codes": list(b["codigos_clasificacion"].keys()),
        "known": known,
        "closedStates": b["estados_sicop_cerrados"],
        "monthsBack": b["meses_publicacion_atras"],
        "monthsFwd": b["meses_apertura_adelante"],
    }
    # ASCII escapes (\u00f3) so the line can be pasted into JavaScript whatever the console code page is.
    print(json.dumps(params, ensure_ascii=True))


# ---------------------------------------------------------------- ingest
REQUIRED = ("id", "numero_procedimiento", "institucion", "nombre", "fecha_limite", "relevancia")


def _validate_opp(o: dict) -> list[str]:
    errs = [f"falta '{k}'" for k in REQUIRED if not o.get(k)]
    if o.get("relevancia") and o["relevancia"] not in RELEVANCIAS:
        errs.append(f"relevancia inválida '{o['relevancia']}' (use {RELEVANCIAS})")
    if o.get("relevancia") != "No relacionada":
        if o.get("tipo_servicio") not in TIPOS_SERVICIO:
            errs.append(f"tipo_servicio inválido '{o.get('tipo_servicio')}' (use {TIPOS_SERVICIO})")
        if o.get("conveniencia") not in CONVENIENCIAS:
            errs.append(f"conveniencia inválida '{o.get('conveniencia')}' (use {CONVENIENCIAS})")
        if not isinstance(o.get("analisis"), dict) or not o["analisis"].get("resumen"):
            errs.append("falta analisis.resumen")
    precio = o.get("precio") or {}
    if precio.get("monto") not in (None, "") and not precio.get("origen"):
        errs.append("precio.monto sin precio.origen: no se aceptan precios sin origen verificable")
    return errs


ANALISIS_KEYS = ("relevancia", "tipo_servicio", "conveniencia", "conveniencia_motivo", "ubicacion", "provincia",
                 "cantidad_equipos", "analisis", "precio", "presupuesto_fuente")


def _fechas_sicop(o: dict) -> list[dict]:
    """Key dates published in SICOP, so the analysis never has to retype them."""
    s = o.get("sicop") or {}
    pairs = [("Publicación en SICOP", o.get("fecha_publicacion")), ("Inicio de recepción de ofertas", o.get("inicio_recepcion")),
             ("Límite para solicitar aclaraciones", s.get("aclaraciones_hasta")), ("Límite para objetar el pliego", s.get("objeciones_hasta")),
             ("CIERRE de recepción de ofertas", o.get("fecha_limite")), ("Apertura de ofertas", o.get("fecha_apertura"))]
    return sorted(({"evento": e, "fecha": f} for e, f in pairs if f), key=lambda x: x["fecha"])



def cmd_juntar(args):
    """Rebuild a JSON written by the collector from the chunks read with get_page_text and saved verbatim as
    <nombre>_1.part, <nombre>_2.part ... (the 'SICOP-CHUNK i/n' header line is removed if it was saved too)."""
    folder = Path(args.carpeta)
    parts = sorted(folder.glob(f"{args.nombre}_*.part"), key=lambda x: int(re.sub(r"\D", "", x.stem.rsplit("_", 1)[-1]) or 0))
    if not parts:
        return out({"ok": False, "error": f"no hay archivos {args.nombre}_*.part en {folder}"})
    texts = []
    for part in parts:
        t = part.read_text(encoding="utf-8")
        t = re.sub(r"^\s*SICOP-CHUNK \d+/\d+\s*\n", "", t)
        texts.append(t.rstrip("\r\n"))
    joined = "".join(texts)
    try:
        data = json.loads(joined)
    except ValueError as exc:
        return out({"ok": False, "error": f"el JSON unido no es válido ({exc}). Revise que cada parte se copió completa y en orden."})
    dest = folder / f"{args.nombre}.json"
    dest.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for part in parts:
        part.unlink()
    n = len(data.get("oportunidades") or data.get("estados") or data.get("candidatos") or [])
    out({"ok": True, "archivo": str(dest), "partes": len(parts), "registros": n})


def cmd_armar(args):
    """base.json holds SICOP facts exactly as the collector exported them; analisis.json holds Claude's
    judgement per id ({"<id>": {relevancia, tipo_servicio, conveniencia, conveniencia_motivo, ubicacion,
    provincia, cantidad_equipos, analisis{...}, precio{...}}}). Keeping them apart means SICOP data is never
    retyped by hand. Every base opportunity needs an entry (use relevancia "No relacionada" to discard)."""
    folder = Path(args.carpeta)
    base = json.loads((folder / "base.json").read_text(encoding="utf-8"))
    ana = json.loads((folder / "analisis.json").read_text(encoding="utf-8"))
    ids = [str(o["id"]) for o in base.get("oportunidades") or []]
    faltan = [i for i in ids if i not in ana]
    sobran = [k for k in ana if k not in ids and not k.startswith("_")]
    opps = []
    for o in base.get("oportunidades") or []:
        a = ana.get(str(o["id"])) or {}
        unknown = [k for k in a if k not in ANALISIS_KEYS]
        if unknown:
            sobran.append(f"{o['id']}: campos no permitidos {unknown} (los datos de SICOP solo vienen de base.json)")
        merged = {**o, **{k: v for k, v in a.items() if k in ANALISIS_KEYS}}
        if isinstance(merged.get("analisis"), dict):
            merged["analisis"]["fechas_importantes"] = _fechas_sicop(o) + list(merged["analisis"].get("fechas_importantes") or [])
        opps.append(merged)
    if faltan or sobran:
        out({"ok": False, "sin_analisis": faltan, "sobrantes_o_invalidos": sobran})
        sys.exit(2)
    problems = {o["id"]: e for o in opps if (e := _validate_opp(o))}
    if problems:
        out({"ok": False, "errores_validacion": problems})
        sys.exit(2)
    corrida = {"generado": base.get("generado"), "resumen_busqueda": base.get("resumen_busqueda") or {},
               "vistos": base.get("vistos") or [], "oportunidades": opps}
    dest = folder / "corrida.json"
    dest.write_text(json.dumps(corrida, ensure_ascii=False, indent=1), encoding="utf-8")
    rel = [o for o in opps if o["relevancia"] != "No relacionada"]
    out({"ok": True, "archivo": str(dest), "oportunidades": len(opps), "relacionadas": len(rel),
         "no_relacionadas": len(opps) - len(rel)})


def cmd_ingest(args):
    path = Path(args.file)
    data = json.loads(path.read_text(encoding="utf-8"))
    opps = data.get("oportunidades") or []
    problems = {o.get("id", f"#{i}"): e for i, o in enumerate(opps) if (e := _validate_opp(o))}
    if problems:
        out({"ok": False, "errores_validacion": problems,
             "ayuda": "Corrija el JSON y vuelva a ejecutar ingest. No se guardó nada."})
        sys.exit(2)

    now = now_iso()
    nuevas, actualizadas, no_rel = [], [], []
    with db.tx() as conn:
        run_id = conn.execute("INSERT INTO runs(tipo, started_at, resumen) VALUES ('busqueda', ?, ?)",
                              (data.get("generado") or now, json.dumps(data.get("resumen_busqueda") or {}, ensure_ascii=False))).lastrowid
        for o in opps:
            oid = str(o["id"])
            sic = o.get("sicop") or {}
            existing = db.get_opp(conn, oid)
            db.upsert_institution(conn, o.get("institucion_cod"), o.get("institucion"))
            if existing:
                # Never overwrite analysis or decisions: only refresh SICOP facts and record changes.
                changes = []
                for field in ("fecha_limite", "fecha_apertura", "estado_sicop"):
                    if o.get(field) and o.get(field) != existing.get(field):
                        changes.append((field, existing.get(field), o.get(field)))
                for field, old, new in changes:
                    conn.execute(f"UPDATE opportunities SET {field}=?, updated_at=? WHERE id=?", (new, now, oid))
                    tipo = "cambio_fecha" if field.startswith("fecha") else "cambio_estado_sicop"
                    if db.add_event(conn, oid, tipo, f"{field}: {old} → {new}", "Detectado en la búsqueda diaria", now):
                        db.notify(conn, f"{existing['numero_procedimiento']}: {field.replace('_', ' ')} cambió de {old} a {new}",
                                  oid, tipo, "atencion")
                conn.execute("UPDATE opportunities SET last_seen=? WHERE id=?", (now, oid))
                actualizadas.append(oid)
                continue

            a = o.get("analisis") or {}
            precio = o.get("precio") or {}
            relevant = o["relevancia"] != "No relacionada"
            conn.execute(
                """INSERT INTO opportunities(id, cartel_seq, numero_procedimiento, institucion_cod, institucion, nombre,
                   tipo_procedimiento, clasificacion_objeto, tipo_servicio, relevancia, conveniencia, conveniencia_motivo,
                   ubicacion, provincia, cantidad_equipos, fecha_publicacion, inicio_recepcion, fecha_limite, fecha_apertura,
                   estado_sicop, presupuesto_oficial, moneda, presupuesto_fuente, precio_estado, precio_monto, precio_origen,
                   enlace, analisis_json, sicop_json, estado, first_seen, last_seen, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (oid, o.get("seq"), o["numero_procedimiento"], o.get("institucion_cod"), o["institucion"], o["nombre"],
                 o.get("tipo_procedimiento"), o.get("clasificacion_objeto"), o.get("tipo_servicio") or ("Otros" if not relevant else None),
                 o["relevancia"], o.get("conveniencia") or ("No conveniente" if not relevant else None), o.get("conveniencia_motivo"),
                 o.get("ubicacion"), o.get("provincia"), o.get("cantidad_equipos"), o.get("fecha_publicacion"),
                 o.get("inicio_recepcion"), o["fecha_limite"], o.get("fecha_apertura"), o.get("estado_sicop"),
                 o.get("presupuesto_oficial"), o.get("moneda") or "CRC", o.get("presupuesto_fuente"),
                 precio.get("estado") or PRECIO_PENDIENTE, precio.get("monto"), precio.get("origen"),
                 o.get("enlace"), json.dumps(a, ensure_ascii=False), json.dumps(sic, ensure_ascii=False), NUEVA, now, now, now))
            conn.execute("INSERT INTO status_history(opp_id, estado_anterior, estado_nuevo, fuente, detalle, at) VALUES (?,?,?,?,?,?)",
                         (oid, None, NUEVA, "busqueda", f"Detectada en SICOP ({', '.join(o.get('por') or []) or 'búsqueda'})", now))
            if o.get("presupuesto_oficial") is not None:
                conn.execute("INSERT INTO price_estimates(opp_id, tipo, monto, moneda, origen, estado, notas, created_at, created_by) "
                             "VALUES (?,?,?,?,?,?,?,?,?)", (oid, "oficial", o["presupuesto_oficial"], o.get("moneda") or "CRC",
                                                            o.get("presupuesto_fuente") or "SICOP", "Oficial (SICOP)", None, now, "busqueda"))
            if precio.get("monto") is not None:
                conn.execute("INSERT INTO price_estimates(opp_id, tipo, monto, moneda, origen, estado, notas, created_at, created_by) "
                             "VALUES (?,?,?,?,?,?,?,?,?)", (oid, "calculado", precio["monto"], precio.get("moneda") or "CRC",
                                                            precio.get("origen"), precio.get("estado") or "Pendiente de revisión",
                                                            precio.get("notas"), now, "claude"))
            for f in sic.get("archivos") or []:
                conn.execute("INSERT OR IGNORE INTO documents(opp_id, nombre, archivo, tipo, size_mb) VALUES (?,?,?,?,?)",
                             (oid, f.get("nombre"), f.get("archivo"), f.get("tipo"), str(f.get("mb") or "")))
            for av in sic.get("avisos") or []:
                db.add_event(conn, oid, "aviso", av.get("titulo") or av.get("tipo") or "Aviso", av.get("texto") or "", av.get("fecha"))
            if relevant:
                db.set_status(conn, oid, EN_ANALISIS, "busqueda", "Análisis automático de requisitos y documentos publicados")
                db.set_status(conn, oid, PEND_APROBACION, "busqueda",
                              f"Análisis listo. Conveniencia: {o.get('conveniencia')}. {o.get('conveniencia_motivo') or ''}".strip())
                db.notify(conn, f"Nueva oportunidad: {o['nombre'][:90]} ({o['institucion'][:60]}). Cierra {o['fecha_limite'].replace('T', ' ')}",
                          oid, "nueva", "atencion" if o.get("conveniencia") != "No conveniente" else "info")
                nuevas.append(oid)
            else:
                no_rel.append(oid)
        for vid in data.get("vistos") or []:
            conn.execute("UPDATE opportunities SET last_seen=? WHERE id=?", (now, str(vid)))
        conn.execute("UPDATE runs SET finished_at=?, resumen=?, errores=? WHERE id=?",
                     (now_iso(), json.dumps({**(data.get("resumen_busqueda") or {}), "nuevas_relacionadas": len(nuevas),
                                             "nuevas_no_relacionadas": len(no_rel), "ya_conocidas": len(actualizadas)}, ensure_ascii=False),
                      json.dumps((data.get("resumen_busqueda") or {}).get("errores") or [], ensure_ascii=False), run_id))
        db.audit(conn, "ingesta_busqueda", "sistema", None, f"{path.name}: {len(nuevas)} nuevas, {len(no_rel)} no relacionadas, {len(actualizadas)} conocidas")
    out({"ok": True, "nuevas_relacionadas": nuevas, "nuevas_no_relacionadas": no_rel, "ya_conocidas": actualizadas})


# ---------------------------------------------------------------- follow-up
def _digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def cmd_tracked(_):
    estados = CONFIG["seguimiento"]["estados_a_seguir"]
    conn = db.connect()
    try:
        rows = db.tracked(conn, estados)
    finally:
        conn.close()
    out({"cedula_empresa": CONFIG["empresa"].get("cedula_juridica"), "cantidad": len(rows), "seguimiento": rows,
         "ids_para_status": [f"{r['id']}-{r['cartel_seq'] or '00'}" for r in rows]})


def cmd_followup(args):
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    cedula = _digits(CONFIG["empresa"].get("cedula_juridica"))
    now = now_iso()
    report = []
    with db.tx() as conn:
        run_id = conn.execute("INSERT INTO runs(tipo, started_at) VALUES ('seguimiento', ?)", (data.get("generado") or now,)).lastrowid
        for item in data.get("estados") or []:
            oid = str(item.get("id"))
            opp = db.get_opp(conn, oid)
            if not opp:
                report.append({"id": oid, "error": "no existe en la base"})
                continue
            num = opp["numero_procedimiento"]
            conn.execute("UPDATE opportunities SET last_checked=? WHERE id=?", (now, oid))
            if item.get("error"):
                db.add_event(conn, oid, "error_consulta", "No se pudo consultar SICOP", str(item["error"])[:300], now[:16])
                report.append({"id": oid, "error": item["error"]})
                continue
            # SICOP public facts (accepts the collector's status() output as is: 'estado' == estado_sicop)
            if "estado_sicop" not in item and item.get("estado"):
                item["estado_sicop"] = item["estado"]
            for field, key in (("estado_sicop", "estado_sicop"), ("fecha_limite", "cierre"), ("fecha_apertura", "apertura")):
                new = item.get(key)
                if new and new != opp.get(field):
                    conn.execute(f"UPDATE opportunities SET {field}=?, updated_at=? WHERE id=?", (new, now, oid))
                    tipo = "cambio_estado_sicop" if field == "estado_sicop" else "cambio_fecha"
                    if db.add_event(conn, oid, tipo, f"{field}: {opp.get(field)} → {new}", "Seguimiento automático", now[:16]):
                        db.notify(conn, f"{num}: {field.replace('_', ' ')} cambió a {new}", oid, tipo, "atencion")
            touched = False
            for av in item.get("avisos") or []:
                if db.add_event(conn, oid, "aviso", av.get("titulo") or av.get("tipo") or "Aviso", av.get("texto") or "", av.get("fecha")):
                    db.notify(conn, f"{num}: nuevo aviso en SICOP — {av.get('titulo') or av.get('tipo')}", oid, "aviso", "atencion")
                    touched = True
            for msg in item.get("buzon") or []:
                if db.add_event(conn, oid, "buzon", msg.get("asunto") or "Mensaje", msg.get("detalle") or "", msg.get("fecha")):
                    db.notify(conn, f"{num}: mensaje en buzón SICOP — {msg.get('asunto')}", oid, "buzon",
                              "urgente" if msg.get("requiere_accion") else "atencion")
                    touched = True
            if touched:
                conn.execute("UPDATE opportunities SET updated_at=? WHERE id=?", (now, oid))

            res = item.get("resultado") or {}
            tipo = (res.get("tipo") or "sin_cambios").lower()
            evid = res.get("evidencia") or ""
            detalle = res.get("detalle") or ""
            estado = opp["estado"]
            presented = estado in (PRESENTADA, EN_EVALUACION, SUBSANACION, PEND_VERIFICACION)
            new_state = None
            extra = {}
            if tipo in ("adjudicada", "no_adjudicada", "adjudicado"):
                adj_ids = [_digits(x) for x in (res.get("adjudicatarios_ids") or [res.get("adjudicatario_id")]) if x]
                if not evid or not adj_ids:
                    new_state, detalle = PEND_VERIFICACION, "SICOP indica acto final pero no hay evidencia verificable del adjudicatario. " + detalle
                elif not cedula:
                    new_state, detalle = PEND_VERIFICACION, "Falta la cédula jurídica de la empresa en config.json para comparar. " + detalle
                elif presented and cedula in adj_ids:
                    new_state = ADJUDICADA
                elif presented:
                    new_state = NO_ADJUDICADA
                extra = {"resultado": res.get("tipo"), "adjudicatario": res.get("adjudicatario"),
                         "adjudicatario_id": ", ".join(adj_ids), "resultado_evidencia": evid}
            elif tipo in ("infructuoso", "desierto"):
                if not evid:
                    new_state = PEND_VERIFICACION
                else:
                    new_state = NO_ADJUDICADA if presented else CANCELADA
                    detalle = f"Procedimiento declarado {tipo}. " + detalle
                    extra = {"resultado": tipo, "resultado_evidencia": evid}
            elif tipo in ("cancelado", "revocado", "sin_efecto"):
                new_state = CANCELADA if evid else PEND_VERIFICACION
                extra = {"resultado": tipo, "resultado_evidencia": evid} if evid else {}
            elif tipo == "en_evaluacion" and estado == PRESENTADA:
                new_state = EN_EVALUACION
            elif tipo == "subsanacion" and presented:
                new_state = SUBSANACION if evid else PEND_VERIFICACION
            elif tipo == "pendiente_verificacion":
                new_state = PEND_VERIFICACION
            if new_state and new_state != estado:
                db.set_status(conn, oid, new_state, "seguimiento", detalle.strip(), evid, extra)
                nivel = "urgente" if new_state in (SUBSANACION, ADJUDICADA, PEND_VERIFICACION) else "atencion"
                db.notify(conn, f"{num}: estado cambió de '{estado}' a '{new_state}'", oid, "cambio_estado", nivel)
                report.append({"id": oid, "de": estado, "a": new_state})
            elif extra:
                conn.execute("UPDATE opportunities SET " + ", ".join(f"{k}=?" for k in extra) + " WHERE id=?", (*extra.values(), oid))
        conn.execute("UPDATE runs SET finished_at=?, resumen=? WHERE id=?",
                     (now_iso(), json.dumps({"revisadas": len(data.get('estados') or []), "cambios": report}, ensure_ascii=False), run_id))
        db.audit(conn, "seguimiento", "sistema", None, f"{len(data.get('estados') or [])} revisadas, {len(report)} cambios")
    out({"ok": True, "cambios": report})


# ---------------------------------------------------------------- offer package (approved opportunities)
OFERTA_ESTADOS = ("Aprobada para presentar", "Pendiente de autorización de presentación", "Presentación pendiente")


def _md_list(items, empty="No especificado en la información publicada en SICOP."):
    items = [str(i) for i in (items or []) if str(i).strip()]
    return "\n".join(f"- [ ] {i}" for i in items) if items else f"- {empty}"


def cmd_oferta(args):
    """Offer package for an approved opportunity: a checklist built only from what SICOP published.
    It never submits anything: the offer is filed in SICOP by a person with Firma Digital."""
    conn = db.connect()
    try:
        o = db.get_opp(conn, args.id)
        docs = db.documents(conn, args.id) if o else []
    finally:
        conn.close()
    if not o:
        return out({"ok": False, "error": f"no existe la oportunidad {args.id}"})
    if o["estado"] not in OFERTA_ESTADOS:
        return out({"ok": False, "error": f"estado '{o['estado']}': el paquete solo se prepara para oportunidades aprobadas"})
    a = o.get("analisis") or {}
    sic = o.get("sicop") or {}
    g = sic.get("garantias") or {}
    c = sic.get("contrato") or {}
    fechas = "\n".join(f"- {fmt_dt(f.get('fecha'))} — {f.get('evento')}" for f in (a.get("fechas_importantes") or []) if isinstance(f, dict))
    lineas = "\n".join(f"| {l.get('partida', '')} | {l.get('linea', '')} | {str(l.get('desc') or '').replace('|', '/')} | {l.get('cant', '')} {l.get('unidad') or ''} | "
                        f"{fmt_money(l.get('precio_ref_unit'), l.get('moneda')) if l.get('precio_ref_unit') is not None else '—'} | |"
                        for l in (sic.get("lineas") or []))
    archivos = "\n".join(f"- [ ] Descargar y leer: {d.get('nombre') or d.get('archivo')}" for d in docs) or \
        "\n".join(f"- [ ] Descargar y leer: {f.get('nombre') or f.get('archivo')}" for f in (sic.get("archivos") or [])) or "- Ver pliego en SICOP"
    precio_txt = (f"{o.get('precio_estado')}: {fmt_money(o.get('precio_monto'), o.get('moneda'))} ({o.get('precio_origen')})"
                  if o.get("precio_monto") else (o.get("precio_estado") or PRECIO_PENDIENTE))
    md = f"""# Paquete de oferta — {o['numero_procedimiento']}

**{o['nombre']}**
{o['institucion']} · N.º SICOP {o['id']} · Estado: {o['estado']}
Enlace: {o.get('enlace') or ''}

> Generado {fmt_dt(now_iso())} con la información publicada en SICOP. Antes de presentar, lea el pliego completo:
> lo que no aparece aquí puede estar en los archivos adjuntos. Este sistema NO presenta ofertas: la oferta se
> presenta en SICOP con Firma Digital, por una persona, después de la autorización expresa en el panel.

## 1. Fechas
{fechas or '- Cierre: ' + fmt_dt(o.get('fecha_limite'))}

## 2. Documentos del pliego a revisar
{archivos}

## 3. Requisitos de la empresa (admisibilidad)
{_md_list(a.get('requisitos_empresa'))}

## 4. Requisitos técnicos
{_md_list(a.get('requisitos_tecnicos'))}

## 5. Documentación a presentar
{_md_list(a.get('documentacion'))}

## 6. Garantías, plazos y sanciones
- Garantía de participación: {(g.get('participacion') or '').strip() or '—'}
- Garantía de cumplimiento: {(g.get('cumplimiento') or '').strip() or '—'}
- Vigencia del contrato: {c.get('vigencia') or '—'} · Prórroga: {c.get('prorroga') or '—'}
- Entrega: {c.get('modalidad_entrega') or '—'}
- Vigencia de la oferta: {c.get('vigencia_oferta') or '—'}
- Multas: {sic.get('multas') or '—'}
- Cláusula penal: {sic.get('clausula_penal') or '—'}

## 7. Líneas a cotizar (precio de referencia = monto registrado por la institución, no es nuestro precio)
| Partida | Línea | Descripción | Cantidad | Ref. unitario SICOP | Nuestro precio |
|---|---|---|---|---|---|
{lineas or '| | | Ver pliego | | | |'}

## 8. Precio
- Presupuesto oficial (SICOP): {fmt_money(o.get('presupuesto_oficial'), o.get('moneda')) if o.get('presupuesto_oficial') is not None else 'No publicado'}
- Precio de nuestra oferta: {precio_txt}
- Datos que faltan para cotizar:
{_md_list(a.get('datos_faltantes'), 'Ninguno identificado')}

## 9. Riesgos y condiciones especiales
{_md_list(a.get('riesgos'), 'Ninguno identificado')}

## 10. Pasos para presentar (los hace una persona)
- [ ] Completar el precio y aprobarlo en el panel (sección Precios).
- [ ] Reunir los documentos de las secciones 3 a 5 y firmarlos digitalmente.
- [ ] Autorizar la presentación en el panel (Paso 3).
- [ ] Ingresar a SICOP con Firma Digital y presentar la oferta antes del cierre ({fmt_dt(o.get('fecha_limite'))}).
- [ ] Registrar en el panel el número de oferta que da SICOP (Paso 4).
"""
    folder = OFFERS_DIR / o["id"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "checklist_oferta.md"
    path.write_text(md, encoding="utf-8")
    with db.tx() as conn2:
        if db.add_event(conn2, o["id"], "paquete_preparado", "Paquete de oferta preparado", str(path), now_iso()[:16]):
            db.notify(conn2, f"{o['numero_procedimiento']}: paquete de oferta listo para revisar en el panel", o["id"], "paquete", "atencion")
        conn2.execute("UPDATE opportunities SET updated_at=? WHERE id=?", (now_iso(), o["id"]))
        db.audit(conn2, "paquete_oferta", "sistema", o["id"], str(path))
    out({"ok": True, "carpeta": str(folder), "archivo": str(path)})


def cmd_precio(args):
    """Price calculated by Claude ONLY from config/tarifas.json (activo=true). It is stored as a proposal that the
    user must approve in the panel; it is never an approved price."""
    tarifas_path = ROOT / "config" / "tarifas.json"
    try:
        tarifas = json.loads(tarifas_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        tarifas = {}
    if not tarifas.get("activo"):
        return out({"ok": False, "error": "config/tarifas.json no está activo: no se calculan precios (queda 'Pendiente de cotización')."})
    if args.monto <= 0 or not (args.origen or "").strip():
        return out({"ok": False, "error": "indique un monto positivo y el desglose del cálculo en --origen"})
    moneda = args.moneda if args.moneda in ("CRC", "USD") else "CRC"
    now = now_iso()
    with db.tx() as conn:
        o = db.get_opp(conn, args.id)
        if not o:
            return out({"ok": False, "error": f"no existe la oportunidad {args.id}"})
        conn.execute("INSERT INTO price_estimates(opp_id, tipo, monto, moneda, origen, estado, notas, created_at, created_by) VALUES (?,?,?,?,?,?,?,?,?)",
                     (args.id, "calculado", args.monto, moneda, "tarifas.json", PRECIO_PROPUESTO, args.origen[:800], now, "claude"))
        conn.execute("UPDATE opportunities SET precio_estado=?, precio_monto=?, precio_origen=?, moneda=?, updated_at=? WHERE id=?",
                     (PRECIO_PROPUESTO, args.monto, f"Calculado con tarifas.json (revisar): {args.origen}"[:300], moneda, now, args.id))
        db.notify(conn, f"{o['numero_procedimiento']}: precio calculado {fmt_money(args.monto, moneda)} pendiente de su aprobación", args.id, "precio", "atencion")
        db.audit(conn, "precio_calculado", "sistema", args.id, args.origen[:800])
    out({"ok": True, "id": args.id, "monto": args.monto, "estado": PRECIO_PROPUESTO})


# ---------------------------------------------------------------- maintenance
def cmd_expire(_):
    with db.tx() as conn:
        ids = db.expire_overdue(conn)
    out({"vencidas": ids})


def cmd_backup(_=None):
    import sqlite3
    keep = CONFIG.get("backups", {}).get("mantener", 30)
    dest = BACKUP_DIR / f"sicop_{now_iso().replace(':', '').replace('-', '')}.db"
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(dest)
    with dst:
        src.backup(dst)
    src.close(); dst.close()
    backups = sorted(BACKUP_DIR.glob("sicop_*.db"))
    for old in backups[:-keep]:
        old.unlink(missing_ok=True)
    return str(dest)


def cmd_pdfs(args):
    import pdfgen
    conn = db.connect()
    try:
        if getattr(args, "id", None):
            ids = [args.id]
        elif getattr(args, "all", False):
            ids = [r[0] for r in conn.execute("SELECT id FROM opportunities WHERE COALESCE(relevancia,'') <> 'No relacionada'")]
        else:
            ids = [r[0] for r in conn.execute("SELECT id FROM opportunities WHERE COALESCE(relevancia,'') <> 'No relacionada' "
                                              "AND (pdf_path IS NULL OR pdf_at IS NULL OR updated_at > pdf_at)")]
    finally:
        conn.close()
    made = [str(pdfgen.opportunity_pdf(i)) for i in ids]
    return made


def cmd_report(args):
    import pdfgen
    return str(pdfgen.summary_report(args.kind))


def panel_running() -> bool:
    try:
        with socket.create_connection((CONFIG["panel"]["host"], CONFIG["panel"]["port"]), timeout=1):
            return True
    except OSError:
        return False


def cmd_panel(args=None):
    url = f"http://{CONFIG['panel']['host']}:{CONFIG['panel']['port']}"
    started = False
    if not panel_running():
        server = SCRIPTS.parent / "panel" / "server.py"  # code folder (SICOP_HOME may point elsewhere)
        log = open(LOG_DIR / "panel.log", "a", encoding="utf-8")
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
        pyw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pyw if (os.name == "nt" and pyw.exists()) else sys.executable)
        subprocess.Popen([exe, str(server)], cwd=str(SCRIPTS.parent), stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True)
        started = True
    if args is not None and getattr(args, "open", False):
        webbrowser.open(url)
    if args is not None and not getattr(args, "quiet", False):
        out({"panel": url, "iniciado_ahora": started})
    return url


def cmd_finish(args):
    kind = args.kind
    result = {"tipo": kind}
    with db.tx() as conn:
        result["vencidas"] = db.expire_overdue(conn)
    result["pdfs"] = cmd_pdfs(argparse.Namespace(all=False, id=None))
    if kind == "busqueda":
        result["informe_diario"] = cmd_report(argparse.Namespace(kind="diario"))
        weekday = CONFIG.get("reportes", {}).get("informe_semanal_dia", "viernes").lower()
        dias = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
        from common import now_cr
        if dias[now_cr().weekday()] == weekday.replace("é", "e").replace("á", "a"):
            result["informe_semanal"] = cmd_report(argparse.Namespace(kind="semanal"))
    result["respaldo"] = cmd_backup()
    if not getattr(args, "sin_panel", False):
        result["panel"] = cmd_panel(argparse.Namespace(open=False, quiet=True))
    conn = db.connect()
    try:
        result["tablero"] = {k: v for k, v in db.dashboard(conn).items() if k not in ("proximas", "por_estado")}
    finally:
        conn.close()
    out(result)


def cmd_status(_):
    conn = db.connect()
    try:
        out(db.dashboard(conn))
    finally:
        conn.close()


# ---------------------------------------------------------------- auth
def hash_password(password: str, salt: bytes | None = None, iterations: int = 310_000) -> dict:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return {"algo": "pbkdf2_sha256", "iterations": iterations, "salt": salt.hex(), "hash": dk.hex()}


def cmd_set_password(args):
    user = args.user or input("Usuario del panel: ").strip()
    pw = os.environ.get("SICOP_PANEL_PASSWORD") or getpass.getpass("Contraseña (mínimo 10 caracteres): ")
    if len(pw) < 10:
        print("La contraseña debe tener al menos 10 caracteres."); sys.exit(2)
    if not os.environ.get("SICOP_PANEL_PASSWORD"):
        if getpass.getpass("Repita la contraseña: ") != pw:
            print("Las contraseñas no coinciden."); sys.exit(2)
    AUTH_FILE.write_text(json.dumps({"usuario": user, **hash_password(pw), "actualizado": now_iso()}, indent=2), encoding="utf-8")
    try:
        os.chmod(AUTH_FILE, 0o600)
    except OSError:
        pass
    with db.tx() as conn:
        conn.execute("DELETE FROM sessions")
        db.audit(conn, "cambio_credenciales_panel", user)
    print(f"Credenciales guardadas (hash PBKDF2) en {AUTH_FILE}. Se cerraron las sesiones abiertas.")


# ---------------------------------------------------------------- selftest
def cmd_selftest(_):
    checks = {}
    try:
        import reportlab  # noqa: F401
        checks["reportlab"] = "ok"
    except ImportError:
        checks["reportlab"] = "FALTA: python -m pip install reportlab"
    db.init_db()
    checks["base_de_datos"] = str(DB_PATH)
    checks["credenciales_panel"] = "ok" if AUTH_FILE.exists() else f"FALTA: {CMD_HINT} set-password"
    emp = CONFIG["empresa"]
    checks["cedula_empresa"] = "ok" if _digits(emp.get("cedula_juridica")) else "PENDIENTE en config/config.json (necesaria para seguimiento de adjudicaciones)"
    checks["perfil_empresa"] = "PENDIENTE (completar config/perfil_empresa.md)" if "PENDIENTE" in (ROOT / "config" / "perfil_empresa.md").read_text(encoding="utf-8") else "ok"
    checks["colector_js"] = "ok" if (SCRIPTS / "sicop_collector.js").exists() else "FALTA"
    checks["panel"] = "en ejecución" if panel_running() else f"detenido ({CMD_HINT} panel --open)"
    out(checks)


def main():
    p = argparse.ArgumentParser(description="SICOP Monitor")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("params")
    sp = sub.add_parser("armar"); sp.add_argument("carpeta")
    sp = sub.add_parser("juntar"); sp.add_argument("carpeta"); sp.add_argument("nombre")
    sp = sub.add_parser("ingest"); sp.add_argument("file")
    sub.add_parser("tracked")
    sp = sub.add_parser("followup"); sp.add_argument("file")
    sp = sub.add_parser("finish"); sp.add_argument("kind", choices=["busqueda", "seguimiento"])
    sp.add_argument("--sin-panel", action="store_true", help="no iniciar el panel (pruebas)")
    sp = sub.add_parser("pdfs"); sp.add_argument("--all", action="store_true"); sp.add_argument("--id")
    sp = sub.add_parser("oferta"); sp.add_argument("id")
    sp = sub.add_parser("precio"); sp.add_argument("id"); sp.add_argument("--monto", type=float, required=True)
    sp.add_argument("--moneda", default="CRC"); sp.add_argument("--origen", required=True)
    sp = sub.add_parser("report"); sp.add_argument("kind", choices=["diario", "semanal"])
    sub.add_parser("expire")
    sub.add_parser("backup")
    sub.add_parser("status")
    sp = sub.add_parser("set-password"); sp.add_argument("--user")
    sp = sub.add_parser("panel"); sp.add_argument("--open", action="store_true")
    sub.add_parser("selftest")
    args = p.parse_args()
    db.init_db()
    if args.cmd == "init":
        out({"ok": True, "datos": str(ROOT), "codigo": str(SCRIPTS.parent), "db": str(DB_PATH), "corridas": str(RUNS_DIR),
             "seguimiento": str(FOLLOW_DIR), "ofertas": str(OFFERS_DIR), "hoy": today_iso(), "comando": CMD_HINT,
             "panel": f"http://{CONFIG['panel']['host']}:{CONFIG['panel']['port']}"})
    elif args.cmd == "params":
        cmd_params(args)
    elif args.cmd == "juntar":
        cmd_juntar(args)
    elif args.cmd == "armar":
        cmd_armar(args)
    elif args.cmd == "ingest":
        cmd_ingest(args)
    elif args.cmd == "tracked":
        cmd_tracked(args)
    elif args.cmd == "followup":
        cmd_followup(args)
    elif args.cmd == "finish":
        cmd_finish(args)
    elif args.cmd == "oferta":
        cmd_oferta(args)
    elif args.cmd == "precio":
        cmd_precio(args)
    elif args.cmd == "pdfs":
        out({"pdfs": cmd_pdfs(args)})
    elif args.cmd == "report":
        out({"informe": cmd_report(args)})
    elif args.cmd == "expire":
        cmd_expire(args)
    elif args.cmd == "backup":
        out({"respaldo": cmd_backup()})
    elif args.cmd == "status":
        cmd_status(args)
    elif args.cmd == "set-password":
        cmd_set_password(args)
    elif args.cmd == "panel":
        cmd_panel(args)
    elif args.cmd == "selftest":
        cmd_selftest(args)


if __name__ == "__main__":
    main()
