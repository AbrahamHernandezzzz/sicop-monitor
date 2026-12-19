/*
 * SICOP collector. Runs INSIDE the public SICOP page
 *   https://www.sicop.go.cr/app/module/bid/public/tenders
 * using the same public (no login) endpoints that page uses. No CAPTCHA,
 * no credentials, low request rate (pauses between calls).
 *
 * How Claude uses it (see skill SKILL.md):
 *   1. Paste this file into javascript_tool once per page load. It defines window.__sicop.
 *   2. __sicop.start('candidates', {keywords:[...], codes:[...], known:[...], ...})
 *      then call __sicop.poll() every ~20 s until it says LISTO (SICOP can take 5-10 s per query).
 *      The full JSON is rendered in the page (<pre id="sicop-out">) and read with get_page_text.
 *      Use __sicop.chunk(i) (0-based) when the result has more than one chunk.
 *   3. __sicop.start('details', ['20261200740', ...])  -> details of the chosen procedures.
 *   4. __sicop.start('status', ['20261200740-00', ...]) -> public status + notices (follow-up).
 *   5. __sicop.base()  -> SICOP facts of the detailed procedures in the ingest format (synchronous, no API calls).
 * Rendering replaces the page body; the functions keep working. Reload the page to restore the UI.
 */
(() => {
  const API = 'https://prod-api.sicop.go.cr/bid/api/v1/public/';
  const CHUNK = 40000;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const pad = (n) => String(n).padStart(2, '0');
  const ddmmyyyy = (d) => pad(d.getDate()) + '/' + pad(d.getMonth() + 1) + '/' + d.getFullYear();

  // Costa Rica time (UTC-6, no DST) regardless of the PC's time zone.
  const crNow = () => new Date(Date.now() + (new Date().getTimezoneOffset() - 360) * 60000);

  // SICOP returns 'dd-mm-yyyy HH:MM:SS' (search) or 'yyyy-mm-ddTHH:MM:SS' (detail). Normalise to 'yyyy-mm-ddTHH:MM'.
  const RE_DMY = /^(\d{2})-(\d{2})-(\d{4})[ T](\d{2}):(\d{2})/;
  const RE_YMD = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/;
  const iso = (s) => {
    if (!s) return null;
    let m = String(s).match(RE_DMY);
    if (m) return `${m[3]}-${m[2]}-${m[1]}T${m[4]}:${m[5]}`;
    m = String(s).match(RE_YMD);
    if (m) return `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}`;
    return String(s);
  };
  // Lower case without accents, for comparing titles ("Climatización" == "climatizacion").
  const norm = (s) => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const crIsoNow = () => { const d = crNow(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`; };

  // HTML from SICOP -> plain text. DOMParser documents are inert (no scripts, no resource loads).
  const parser = new DOMParser();
  const strip = (html, max) => {
    if (!html) return '';
    const prepared = String(html).replace(/<\/(p|div|h\d|li|tr)>/gi, '\n').replace(/<br\s*\/?>/gi, '\n');
    const doc = parser.parseFromString(prepared, 'text/html');
    let t = ((doc.body && doc.body.textContent) || '').replace(/ /g, ' ').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n').replace(/\.{5,}/g, '...').trim();
    if (max && t.length > max) t = t.slice(0, max) + ' [...texto recortado; ver pliego completo en SICOP]';
    return t;
  };

  const errors = [];
  let calls = 0;
  const TIMEOUT_MS = 30000; // SICOP sometimes leaves a request hanging: abort and retry.
  const progress = (window.__sicopProgress = { fase: 'inactivo', hecho: 0, total: 0, ultimo: '' });
  async function req(method, path, body) {
    for (let i = 0; i < 3; i++) {
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS);
      try {
        calls++;
        const r = await fetch(API + path, {
          method, signal: ctl.signal,
          headers: body ? { 'Content-Type': 'application/json', Accept: 'application/json' } : { Accept: 'application/json' },
          body: body ? JSON.stringify(body) : undefined,
        });
        if (r.ok) return await r.json();
        const t = await r.text();
        if (r.status >= 400 && r.status < 500) return { __err: r.status + ' ' + t.slice(0, 200) };
      } catch (e) { /* timeout / network: retry */ } finally { clearTimeout(timer); }
      await sleep(2000 * (i + 1));
    }
    return { __err: 'sin respuesta de SICOP tras 3 intentos (timeout/red/5xx)' };
  }

  function render(obj) {
    const json = JSON.stringify(obj);
    const chunks = [];
    for (let i = 0; i < json.length; i += CHUNK) chunks.push(json.slice(i, i + CHUNK));
    window.__sicopChunks = chunks;
    show(0);
    return chunks.length;
  }
  function show(i) {
    const chunks = window.__sicopChunks || [];
    const main = document.createElement('main');
    const pre = document.createElement('pre');
    pre.id = 'sicop-out';
    pre.textContent = `SICOP-CHUNK ${i + 1}/${chunks.length}\n` + (chunks[i] || '');
    main.appendChild(pre);
    document.body.replaceChildren(main);
    return `chunk ${i + 1}/${chunks.length}`;
  }

  function baseFilters(o) {
    const now = crNow();
    const back = new Date(now); back.setMonth(back.getMonth() - (o.monthsBack || 4));
    const fwd = new Date(now); fwd.setMonth(fwd.getMonth() + Math.min(o.monthsFwd || 8, 11));
    return [
      { field: 'cartelTestYn', value: 'Y' },
      { field: 'openbidDtFrom', value: ddmmyyyy(now) },
      { field: 'openbidDtTo', value: ddmmyyyy(fwd) },
      { field: 'proceType', value: 'Todos' },
      { field: 'regDtFrom', value: ddmmyyyy(back) },
      { field: 'regDtTo', value: ddmmyyyy(now) },
    ];
  }

  async function search(extra, tag, o) {
    const out = [];
    for (let page = 0; page < 10; page++) {
      const j = await req('POST', 'epCartel/searchEpCartels', {
        pageNumber: page, pageSize: 50, tableSorter: { sorter: '', order: 'desc' }, tableFilters: [],
        formFilters: baseFilters(o).concat(extra),
      });
      if (j.__err) { errors.push(`${tag}: ${j.__err}`); break; }
      (j.content || []).forEach((c) => out.push(c));
      if (j.last || !j.content || j.content.length < 50) break;
      await sleep(400);
    }
    return out;
  }

  async function candidates(o = {}) {
    const keywords = o.keywords || [];
    const codes = o.codes || [];
    const known = new Set((o.known || []).map(String));
    const closed = new Set(o.closedStates || []);
    const map = new Map();
    const add = (c, tag) => {
      const id = String(c.cartelNo);
      if (!map.has(id)) map.set(id, { c, by: new Set() });
      map.get(id).by.add(tag);
    };
    // SICOP's title search matches ANY word of the phrase, by stem ("equipos de enfriamiento" returns every
    // "equipos ..." tender). Keep a keyword hit only when the title contains ALL the words of the phrase,
    // compared by stem (first 7 letters: "acondicionado" also matches "acondicionadores").
    // Classification-code hits (cateId) are kept as returned.
    const stem = (w) => (w.length > 7 ? w.slice(0, 7) : w);
    const kwHit = (c, k) => { const t = norm(c.cartelNm); return norm(k).split(/\s+/).filter((w) => w.length > 2).every((w) => t.includes(stem(w))); };
    const stats = {};
    Object.assign(progress, { fase: 'candidatos', hecho: 0, total: keywords.length + codes.length });
    for (const k of keywords) {
      progress.ultimo = 'kw:' + k;
      const res = await search([{ field: 'cartelNm', value: k }], 'kw:' + k, o);
      const ok = res.filter((c) => kwHit(c, k));
      stats['kw:' + k] = { sicop: res.length, en_titulo: ok.length };
      ok.forEach((c) => add(c, 'kw:' + k));
      progress.hecho++; await sleep(300);
    }
    for (const code of codes) {
      progress.ultimo = 'cod:' + code;
      const res = await search([{ field: 'cateId', value: code }], 'cod:' + code, o);
      stats['cod:' + code] = { sicop: res.length };
      res.forEach((c) => add(c, 'cod:' + code));
      progress.hecho++; await sleep(300);
    }

    const nowIso = crIsoNow();
    const rows = [];
    let vencidas = 0, cerradas = 0;
    for (const [id, { c, by }] of map) {
      const cierre = iso(c.biddocEndDt);
      if (cierre && cierre <= nowIso) { vencidas++; continue; }
      if (closed.has(c.cartelStatStr)) { cerradas++; continue; }
      rows.push({
        id, seq: c.cartelSeq, num: c.instCartelNo, inst: c.cartelInstNm, instCd: c.cartelInstCd,
        nombre: c.cartelNm, tipo: c.proceType, estado: c.cartelStatStr,
        pub: iso(c.regDt), inicio: iso(c.biddocStartDt), cierre, apertura: iso(c.openbidDt),
        encargado: c.executorNm, conocido: known.has(id), por: [...by],
      });
    }
    rows.sort((a, b) => (a.cierre || '').localeCompare(b.cierre || ''));
    const result = {
      tipo: 'candidatos', generado: nowIso, total_encontrados: map.size, vigentes: rows.length,
      nuevos: rows.filter((r) => !r.conocido).length, descartados_vencidos: vencidas, descartados_estado_cerrado: cerradas,
      llamadas_api: calls, por_consulta: stats, errores: errors.slice(), candidatos: rows,
    };
    window.__sicopCandidates = result;
    const n = render(result);
    return `OK candidatos: encontrados=${map.size} vigentes=${rows.length} nuevos=${result.nuevos} errores=${errors.length} chunks=${n}`;
  }

  async function detailOne(id, seq, o) {
    const condMax = o.condMax || 6000;
    const d = await req('POST', 'epCartel/findPublishedById', { cartelNo: id, cartelSeq: seq || '00' });
    if (d.__err) return { id, error: d.__err };
    const s = d.cartelSeq || seq || '00';
    const prod = await req('POST', 'epCartelProd/findByEpCartelId', {
      pageNumber: 0, pageSize: 100, tableSorter: { sorter: '', order: 'desc' }, tableFilters: [],
      formFilters: [{ field: 'cartelNo', value: id }, { field: 'cartelSeq', value: s }],
    });
    const files = await req('GET', `epCartelFile/getCartelFilesById?cartelNo=${id}&cartelSeq=${s}&docFileSeqno=`);
    const notices = await req('GET', `epNotice/getNotifyList?cartelNo=${id}&cartelSeq=${s}&cartelCate=&noticeCl=`);
    await sleep(300);
    const yn = (v) => v || null;
    return {
      id, seq: s, num: d.instCartelNo, inst: d.cartelInstNm, instCd: d.cartelInstCd,
      nombre: d.cartelNm, estado: d.cartelStatStr,
      tipo_procedimiento: [d.proceTypeNm, d.proceTypeDetailNm].filter(Boolean).join(' / '),
      clasificacion_objeto: d.ppsTypeNm, fundamento: d.cdCont || d.ceCont || null,
      recepcion: d.onlineYnNm, tipo_oferta: d.biddocTypeNm,
      pub: iso(d.regDt), inicio: iso(d.biddocStartDt), cierre: iso(d.biddocEndDt), apertura: iso(d.openbidDt),
      aclaraciones_hasta: iso(d.explainRcvEndDt), objeciones_hasta: iso(d.opinionEndDt),
      presupuesto: d.cartelBudget ?? null, presupuesto_usd: d.cartelBudgetUsd ?? d.usdBudget ?? null,
      contrato: {
        vigencia: d.contractDur ? `${d.contractDur} ${d.contractDurUnitNm || ''}`.trim() : null,
        prorroga: d.contractExtendDur ? `${d.contractExtendDur} ${d.contractExtendDurUnitNm || ''}`.trim() : null,
        modalidad_entrega: strip(d.delvMethod, 800) || null, detalle_entrega: strip(d.delvCont, 800) || null,
        plazo_acto_final: d.wbidDur ? `${d.wbidDur} ${d.wbidDurCriteriaNm || ''}`.trim() : null,
        vigencia_oferta: d.biddocValDur ? `${d.biddocValDur} ${d.biddocValDurTypeNm || ''}`.trim() : null,
        ofertas_conjuntas: yn(d.jointBidYnNm), mejora_precios: yn(d.mejoraProceYnNm), reajuste_precios: yn(d.amtReadjustYnNm),
      },
      garantias: {
        participacion: yn(d.participationGuarnRcvYnNm),
        cumplimiento: d.fulfillmentGuarnRcvYn === 'Y' ? `Sí: ${d.fulfillmentGuarnAmt ?? '?'}${d.fulfillmentGuarnAmtType === 'RAT' ? '%' : ''}, vigencia ${d.fulfillmentGuarnDur ?? '?'} días` : yn(d.fulfillmentGuarnRcvYnNm),
        colateral: yn(d.collateralGuarnRcvYnNm),
      },
      multas: strip(d.fine, 700), clausula_penal: strip(d.fineArticle, 700),
      cond_generales: strip(d.generalCondsCont, 1500),
      cond_especificas: strip(d.specCondsCont, condMax),
      admisibilidad: strip(d.adminCondsCont, condMax),
      aclaraciones: { recibidas: d.explainRcvCnt ?? null, tramitadas: d.explainTrmCnt ?? null },
      lineas: (prod.content || []).map((p) => ({
        partida: p.cate, linea: p.id && p.id.cateSeqno, codigo: p.prodId, desc: p.prodNm,
        cant: p.prodQty, unidad: p.prodUnit, precio_ref_unit: p.prodPrc, moneda: p.currencyType, presupuesto: p.budgetAmt,
      })),
      lineas_error: prod.__err || null,
      archivos: Array.isArray(files) ? files.map((f) => ({ nombre: f.docNm, archivo: f.clientFileNm, tipo: f.fileTypeNm, mb: f.fileSizeMb })) : [],
      avisos: Array.isArray(notices) ? notices.map((n) => ({ fecha: iso(n.postDt || n.inputDt), tipo: n.noticeClNm, titulo: n.noticeTitle, texto: strip(n.noticeCont, 400) })) : [],
      encargado: d.executorNm, enlace: `https://www.sicop.go.cr/moduloOferta/search/EP_SEJ_COQ601.jsp?cartelNoType=01&cartelNoNm=${encodeURIComponent(d.instCartelNo)}`,
    };
  }

  async function details(ids, o = {}) {
    const cand = (window.__sicopCandidates && window.__sicopCandidates.candidatos) || [];
    const seqOf = (id) => (cand.find((c) => c.id === String(id)) || {}).seq || '00';
    const list = ids.slice(0, o.max || 40);
    const out = [];
    Object.assign(progress, { fase: 'detalles', hecho: 0, total: list.length });
    for (const id of list) { progress.ultimo = String(id); out.push(await detailOne(String(id), seqOf(id), o)); progress.hecho++; }
    const result = { tipo: 'detalles', generado: crIsoNow(), cantidad: out.length, omitidos_por_limite: ids.length - list.length, errores: errors.slice(), detalles: out };
    window.__sicopDetails = result;
    const n = render(result);
    return `OK detalles=${out.length} con_error=${out.filter((x) => x.error).length} chunks=${n}`;
  }

  // Follow-up: current public status, dates and notices of tracked procedures.
  async function status(ids, o = {}) {
    const out = [];
    Object.assign(progress, { fase: 'estado', hecho: 0, total: ids.length });
    for (const raw of ids) {
      progress.hecho++; progress.ultimo = String(raw);
      const [id, seq] = String(raw).split('-');
      const d = await req('POST', 'epCartel/findPublishedById', { cartelNo: id, cartelSeq: seq || '00' });
      if (d.__err) { out.push({ id, error: d.__err }); continue; }
      const s = d.cartelSeq || '00';
      const notices = await req('GET', `epNotice/getNotifyList?cartelNo=${id}&cartelSeq=${s}&cartelCate=&noticeCl=`);
      out.push({
        id, seq: s, num: d.instCartelNo, estado: d.cartelStatStr, progreso: d.progressStat || null,
        cierre: iso(d.biddocEndDt), apertura: iso(d.openbidDt), version: d.cartelVersion,
        versiones_publicadas: Array.isArray(d.publishedCartelSeqList) ? d.publishedCartelSeqList.length : null,
        aclaraciones: { recibidas: d.explainRcvCnt ?? null, tramitadas: d.explainTrmCnt ?? null },
        adjudicaciones_hist: d.adjudicatarioHistCountValid ?? null,
        avisos: Array.isArray(notices) ? notices.map((n) => ({ fecha: iso(n.postDt || n.inputDt), tipo: n.noticeClNm, titulo: n.noticeTitle, texto: strip(n.noticeCont, 300) })) : [],
      });
      await sleep(400);
    }
    const result = { tipo: 'estado', generado: crIsoNow(), cantidad: out.length, errores: errors.slice(), estados: out };
    window.__sicopStatus = result;
    const n = render(result);
    return `OK estados=${out.length} con_error=${out.filter((x) => x.error).length} chunks=${n}`;
  }

  // SICOP facts of every detailed procedure, already in the ingest format of `sicop.py ingest`
  // (Claude adds relevancia / tipo_servicio / conveniencia / analisis on top; see SKILL.md).
  // extra: other detail lists to merge, e.g. base([window.__sicopDetailsA.detalles]).
  function base(extra = [], o = {}) {
    const cs = window.__sicopCandidates || {};
    const cand = cs.candidatos || [];
    const all = [].concat(...extra, ((window.__sicopDetails || {}).detalles) || []);
    const cut = (s, n) => (s && String(s).length > n ? String(s).slice(0, n) + '…' : s || null);
    const maxLin = o.maxLineas || 40;
    const seen = new Set();
    const opps = [];
    for (const d of all) {
      if (!d || d.error || seen.has(d.id)) continue;
      seen.add(d.id);
      const c = cand.find((x) => x.id === d.id) || {};
      const crc = d.presupuesto != null;
      opps.push({
        id: d.id, seq: d.seq, numero_procedimiento: d.num, institucion: d.inst, institucion_cod: d.instCd,
        nombre: d.nombre, tipo_procedimiento: d.tipo_procedimiento, clasificacion_objeto: d.clasificacion_objeto,
        estado_sicop: d.estado, fecha_publicacion: d.pub, inicio_recepcion: d.inicio, fecha_limite: d.cierre, fecha_apertura: d.apertura,
        presupuesto_oficial: crc ? d.presupuesto : d.presupuesto_usd, moneda: crc || d.presupuesto_usd == null ? 'CRC' : 'USD',
        presupuesto_fuente: 'SICOP (presupuesto del pliego)', enlace: d.enlace, por: c.por || [],
        sicop: {
          total_lineas: (d.lineas || []).length,
          lineas: (d.lineas || []).slice(0, maxLin).map((l) => ({ partida: l.partida, linea: l.linea, desc: cut(l.desc, 110), cant: l.cant, unidad: l.unidad, precio_ref_unit: l.precio_ref_unit, moneda: l.moneda })),
          archivos: (d.archivos || []).slice(0, 20).map((f) => ({ nombre: cut(f.nombre, 70), archivo: cut(f.archivo, 80), mb: f.mb })),
          avisos: (d.avisos || []).slice(0, 8).map((a) => ({ fecha: a.fecha, tipo: a.tipo, titulo: cut(a.titulo, 100), texto: cut(a.texto, 160) })),
          contrato: { vigencia: d.contrato.vigencia, prorroga: d.contrato.prorroga, modalidad_entrega: cut(d.contrato.modalidad_entrega, 200), vigencia_oferta: d.contrato.vigencia_oferta, ofertas_conjuntas: d.contrato.ofertas_conjuntas },
          garantias: { participacion: d.garantias.participacion, cumplimiento: d.garantias.cumplimiento },
          multas: cut(d.multas, 260), clausula_penal: cut(d.clausula_penal, 260),
          aclaraciones_hasta: d.aclaraciones_hasta, objeciones_hasta: d.objeciones_hasta, encargado: d.encargado,
        },
      });
    }
    const result = {
      tipo: 'base', generado: cs.generado || crIsoNow(),
      resumen_busqueda: {
        total_encontrados: cs.total_encontrados, vigentes: cs.vigentes, nuevos: cs.nuevos, descartados_vencidos: cs.descartados_vencidos,
        descartados_estado_cerrado: cs.descartados_estado_cerrado, llamadas_api: cs.llamadas_api, por_consulta: cs.por_consulta, errores: cs.errores || [],
      },
      vistos: cand.filter((x) => x.conocido).map((x) => x.id),
      oportunidades: opps,
    };
    window.__sicopBase = result;
    const n = render(result);
    return `OK base: oportunidades=${opps.length} chunks=${n}`;
  }

  // The browser tool aborts calls after ~45 s: start long jobs in the background and poll.
  function start(kind, arg, opts) {
    const fn = { candidates, details, status }[kind];
    if (!fn) return 'tipo desconocido: ' + kind;
    const job = (window.__sicopJob = { kind, inicio: crIsoNow(), listo: false, resultado: null, error: null });
    const args = kind === 'candidates' ? [arg] : [arg, opts || {}];
    fn(...args).then((r) => { job.listo = true; job.resultado = r; }).catch((e) => { job.listo = true; job.error = String(e); });
    return `iniciado ${kind}; consulte __sicop.poll()`;
  }
  function poll() {
    const j = window.__sicopJob;
    if (!j) return 'sin trabajo';
    if (!j.listo) return `corriendo ${j.kind}: ${progress.fase} ${progress.hecho}/${progress.total} (${progress.ultimo}) desde ${j.inicio}`;
    return j.error ? `ERROR ${j.kind}: ${j.error}` : `LISTO ${j.resultado}`;
  }

  window.__sicop = { candidates, details, status, base, start, poll, chunk: show, version: '1.3' };
  return 'window.__sicop listo v1.3 (start, poll, chunk, candidates, details, status, base)';
})();
