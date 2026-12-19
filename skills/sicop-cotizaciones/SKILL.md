---
name: sicop-cotizaciones
description: Monitor privado de SICOP (Costa Rica) para licitaciones de aire acondicionado y climatización. Busca concursos nuevos, analiza cada uno sin inventar datos, genera un PDF por oportunidad y un informe diario corto, y los deja en un panel local esperando aprobación. Da seguimiento a las aprobadas (estado público, avisos, acto final con evidencia) y prepara el paquete de oferta. Úsala para "instalar SICOP", "configurar los Programados de SICOP", "búsqueda SICOP", "seguimiento SICOP", "preparar oferta SICOP" o cuando un Programado lo pida.
---

# SICOP Cotizaciones

**Rutas.** El código está en `${CLAUDE_SKILL_DIR}` (la carpeta de esta skill: `scripts\`, `panel\`,
`plantillas\`, `programados\`). Si ese texto aparece sin reemplazar, use la carpeta que se indicó como
"Base directory for this skill". Los comandos son `python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" <comando>` y todos
devuelven JSON. Antes de cualquier otro paso ejecute `python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" init`: devuelve
`datos` (carpeta de datos, `<DATOS>`; por defecto `%USERPROFILE%\SICOP`), `corridas`, `seguimiento`, `ofertas`,
`hoy` y `panel`. La configuración y los datos del usuario están en `<DATOS>` y nunca dentro de la carpeta de la
skill (una actualización la reemplaza). Si `python` no responde, use la ruta de Python que aparece en
`%USERPROFILE%\SICOP\sicop.cmd`, o directamente ese atajo: `& "$env:USERPROFILE\SICOP\sicop.cmd" <comando>`.
Fechas y horas siempre en hora de Costa Rica (UTC-6).

## Reglas que nunca se rompen

1. **No evadir CAPTCHA, MFA ni controles de acceso de SICOP.** Si un paso requiere a una persona (iniciar sesión,
   Firma Digital, CAPTCHA), deténgase en ese paso, continúe con lo demás y dígalo en el resumen final.
2. **No presentar ofertas, ni modificar o enviar documentos oficiales.** La oferta la presenta una persona en SICOP
   con Firma Digital, solo después de la autorización expresa en el panel (Paso 3 del panel).
3. **No inventar precios ni condiciones.** Use solo lo publicado en SICOP. Lo que no se sabe va a `datos_faltantes`
   ("revisar pliego adjunto"). El precio queda "Pendiente de cotización" salvo que `<DATOS>\config\tarifas.json` tenga
   `"activo": true` (ver Modo C).
4. **No marcar adjudicada, no adjudicada ni cancelada sin evidencia verificable** (enlace de SICOP y cédula del
   adjudicatario). Sin evidencia use `pendiente_verificacion`.
5. **No escribir contraseñas, tokens ni datos de acceso** en archivos, prompts ni registros. El panel usa
   `<DATOS>\data\panel_auth.json` (hash PBKDF2) que crea el usuario con `set-password`.
6. **No contactar a nadie ni enviar mensajes.** Las notificaciones son solo las del panel.
7. **SICOP solo por el navegador (Claude in Chrome), con las consultas públicas.** No llame a la API de SICOP
   desde Python, curl ni PowerShell (tiene un firewall; no intente evadirlo). Ritmo bajo: el colector ya hace pausas.

## Herramientas del navegador

Cargue en UNA llamada de ToolSearch:
`select:mcp__claude-in-chrome__tabs_context_mcp,mcp__claude-in-chrome__tabs_create_mcp,mcp__claude-in-chrome__navigate,mcp__claude-in-chrome__javascript_tool,mcp__claude-in-chrome__get_page_text,mcp__claude-in-chrome__computer,mcp__claude-in-chrome__tabs_close_mcp`

- Llame `tabs_context_mcp`, cree una pestaña nueva y trabaje solo en ella; ciérrela al terminar.
- Si Chrome o la extensión no responden: no reintente más de 2 veces. Termine con `finish` y escriba en el
  resumen "SICOP no consultado: Chrome/extensión no disponible".
- Límites conocidos: `javascript_tool` devuelve ~1000 caracteres y corta a los ~45 s. Por eso el colector trabaja en
  segundo plano (`__sicop.start` + `__sicop.poll`) y escribe el resultado en la página, que se lee con
  `get_page_text` (`max_chars: 45000`) en trozos de 40 000 caracteres (`SICOP-CHUNK i/n`).
- `get_page_text` oculta números de 16 dígitos: por eso el colector no exporta códigos de producto. Si ve un dato
  oculto o recortado, no lo reconstruya: déjelo como falta.
- Entre consultas de `poll` espere con `computer` acción `wait` (10 s), dos veces.

---

## Modo 0 · Instalación (una vez por computadora)

Cuando el usuario pida instalar o configurar SICOP. Haga los pasos en orden; pregunte solo lo que necesita del
usuario; al final diga qué quedó listo y qué falta. Todo es repetible: si algo ya está hecho, no lo duplique.

1. **Python 3.10+:** pruebe `python --version`, `py --version` y
   `"$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe"`. Si no hay, pida permiso al usuario e instálelo con
   `winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements`
   (o que lo instale él desde python.org marcando "Add python.exe to PATH"). Un Python recién instalado no está en el
   PATH de esta sesión: use su ruta completa hasta el final y, en el resumen, pida reiniciar la app de Claude.
2. **Código y dependencia:** si no se corrió `instalar.ps1`, ejecútelo desde la carpeta del repo con
   `powershell -ExecutionPolicy Bypass -File instalar.ps1 -SinPassword`. Instala `reportlab`, copia la skill a
   `%USERPROFILE%\.claude\skills\sicop-cotizaciones` y crea `<DATOS>` (`config\`, `data\` y los atajos
   `sicop.cmd` y `Abrir panel SICOP.cmd`, que ya llevan la ruta completa de Python).
3. **Datos de la empresa:** pida nombre comercial, razón social y cédula jurídica y escríbalos en
   `<DATOS>\config\config.json` (`empresa`). Si el usuario no los tiene, déjelos "PENDIENTE" y dígalo. Ofrezca
   completar `<DATOS>\config\perfil_empresa.md` (zonas, servicios, capacidades, montos) con lo que el usuario diga,
   sin inventar. Las tarifas (`tarifas.json`) quedan para después.
4. **Contraseña del panel (la pone el usuario, nunca Claude):** si tiene una herramienta para abrir una terminal
   al usuario (por ejemplo `run_in_terminal`), ábrala con `& "$env:USERPROFILE\SICOP\sicop.cmd" set-password`;
   si no, déle ese comando para PowerShell. No escriba, pida, lea ni guarde la contraseña. Cuando el usuario diga que
   terminó, confírmelo con `selftest` (`credenciales_panel: ok`).
5. **Programados:** cargue con ToolSearch
   `select:mcp__scheduled-tasks__list_scheduled_tasks,mcp__scheduled-tasks__create_scheduled_task,mcp__scheduled-tasks__run_scheduled_task`.
   Liste los existentes; si ya hay `sicop-busqueda-diaria` o `sicop-seguimiento`, no los duplique.
   Cree los dos con el texto EXACTO del bloque "Instrucción" de cada archivo como `prompt`:

   | taskId | title | cronExpression | prompt |
   |---|---|---|---|
   | `sicop-busqueda-diaria` | SICOP · búsqueda diaria | `0 7 * * 1-5` | `${CLAUDE_SKILL_DIR}\programados\busqueda_diaria.md` |
   | `sicop-seguimiento` | SICOP · seguimiento | `15,45 7-17 * * 1-5` | `${CLAUDE_SKILL_DIR}\programados\seguimiento.md` |

   El cron es hora LOCAL de la computadora: si la zona horaria no es la de Costa Rica (UTC-6), ajústelo y dígalo.
   Si esas herramientas no existen en esta sesión, déle al usuario los pasos para crearlos en la app de Claude
   (Programados → Nueva tarea) con ese título, horario y texto. Explique que corren solo con la app de Claude
   abierta y la computadora encendida; si la app estaba cerrada, corren al abrirla.
6. **Chrome:** cargue `select:mcp__claude-in-chrome__tabs_context_mcp` y llámelo. Si responde, la extensión está
   conectada. Si no, explique: abrir Chrome, hacer clic en el ícono de Claude (extensiones) e iniciar sesión con la
   misma cuenta de la app; instalarla desde la Chrome Web Store si no aparece. La primera vez que Claude abra SICOP
   habrá que permitir el sitio `sicop.go.cr`.
7. **Verificación y resumen:** `selftest` y la lista de Programados. Resuma en pocas líneas: carpeta de datos,
   panel (`<DATOS>\Abrir panel SICOP.cmd` → `http://127.0.0.1:8787`), tareas creadas con su próximo horario y lo
   que falta (contraseña, cédula, perfil, tarifas, Chrome, cuenta de proveedor para el buzón, reiniciar la app si se
   instaló Python). Ofrezca una prueba ahora con `run_scheduled_task` de `sicop-busqueda-diaria` ("Ejecutar ahora"):
   confirma que el Programado encuentra la skill y deja la primera búsqueda hecha.

---

## Modo A · Búsqueda diaria (Programado L-V 7:00)

Carpeta de la corrida: `<DATOS>\data\corridas\<AAAA-MM-DD>` (fecha de hoy en Costa Rica).

### A1. Preparar
```
python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" init
python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" selftest
python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" params
```
Si `selftest` marca un error, corríjalo si es de archivos/carpetas; si es de configuración del usuario
(contraseña del panel, cédula), continúe y menciónelo al final. Guarde la línea JSON de `params`.

### A2. Abrir SICOP y cargar el colector
1. Navegue a `https://www.sicop.go.cr/app/module/bid/public/tenders` y espere a que cargue.
2. Lea `${CLAUDE_SKILL_DIR}\scripts\sicop_collector.js` y pase el archivo COMPLETO como `text` de `javascript_tool`.
   Debe responder `window.__sicop listo v1.3 (...)`.
3. Si la página navega o se recarga, `window.__sicop*` se pierde: vuelva al paso 1.

### A3. Candidatos
1. `javascript_tool`: `__sicop.start('candidates', <JSON de params>)`
2. `__sicop.poll()` cada ~20 s hasta `LISTO OK candidatos: ... nuevos=N ... chunks=K` (1 a 3 minutos).
3. Lea con `get_page_text`. Si K > 1: `__sicop.chunk(1)`, `get_page_text`, y así hasta K-1.
4. El colector ya quitó los vencidos y los de estado cerrado. `conocido: true` = ya está en la base (no se repite).
   Tome los `conocido: false`. Descarte solo lo evidentemente ajeno por el título; ante la duda, pida el detalle.
   Si `nuevos` es 0, salte a A7 (igual se generan informe y respaldo).

### A4. Detalle
1. `__sicop.start('details', ['<id>', ...])` con los ids elegidos (máximo 40 por llamada) y `poll` hasta `LISTO`.
   Con más de 40: al terminar el primer lote ejecute `window.__sicopDetailsA = window.__sicopDetails`, luego el
   segundo lote, y en A5 use `__sicop.base([window.__sicopDetailsA.detalles])`.
2. Lea todos los trozos del detalle (`get_page_text`, `__sicop.chunk(i)`). Es la fuente del análisis:
   `admisibilidad`, `cond_especificas`, `cond_generales`, `lineas`, `garantias`, `multas`, `clausula_penal`,
   `contrato`, `archivos`, avisos, fechas.

### A5. Guardar los datos de SICOP (sin reescribirlos a mano)
1. `javascript_tool`: `__sicop.base()` → responde `chunks=K`.
2. Para cada trozo i = 1..K: `__sicop.chunk(i-1)`, `get_page_text`, y guarde el texto **tal cual** (sin editar) en
   `<DATOS>\data\corridas\<fecha>\base_<i>.part` con la herramienta Write.
3. `python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" juntar <DATOS>\data\corridas\<fecha> base` → crea `base.json` y valida el JSON.
   Si falla, vuelva a leer y guardar el trozo indicado.

### A6. Analizar (lo único que escribe Claude)
Cree `<DATOS>\data\corridas\<fecha>\analisis.json`: un objeto con una entrada por **cada** id de `base.json`.
Lea `<DATOS>\config\perfil_empresa.md` para juzgar la conveniencia. Plantilla:

```json
{
 "<id SICOP>": {
  "relevancia": "Alta | Media | Baja | No relacionada",
  "tipo_servicio": "Instalación | Reparación | Mantenimiento | Suministro | Repuestos | Otros",
  "conveniencia": "Conveniente | Revisar | No conveniente",
  "conveniencia_motivo": "1-3 frases: por qué, con el dato que lo justifica (plazo, distancia, requisito, monto)",
  "ubicacion": "sitio según el pliego", "provincia": "San José | Alajuela | ... | null si no se sabe",
  "cantidad_equipos": "número o texto (ej. 'Según demanda (3 tipos)')",
  "analisis": {
   "resumen": "qué se contrata, en 1-3 frases",
   "que_necesita": "", "trabajo_a_realizar": "",
   "incluye": [], "materiales_equipos": [], "requisitos_tecnicos": [], "requisitos_empresa": [],
   "documentacion": [], "riesgos": [], "datos_faltantes": [],
   "fechas_importantes": [{"evento": "solo fechas extra (visitas, modificaciones)", "fecha": "AAAA-MM-DDTHH:MM"}]
  },
  "presupuesto_fuente": "opcional: solo si el presupuesto de SICOP es simbólico o necesita aclaración"
 }
}
```
Criterios:
- **Relevancia**: Alta = el objeto principal es A/C o climatización; Media = A/C es una parte importante dentro de
  algo mayor; Baja = A/C marginal, vehicular o una línea suelta; No relacionada = no es A/C (ej. extintores que
  entraron por un código de clasificación). Para "No relacionada" basta `relevancia` y `conveniencia_motivo`.
- **Conveniencia**: "No conveniente" si cierra antes de poder preparar la oferta (menos de ~1 día hábil), está
  dirigida a otro proveedor o está fuera del giro; "Revisar" si hay requisitos fuertes, pliego objetado, partidas
  mezcladas o lejanía; "Conveniente" si calza con el giro y hay tiempo.
- No ponga `precio`: el sistema registra el presupuesto oficial y deja "Pendiente de cotización".
- Las fechas de SICOP (publicación, aclaraciones, cierre, apertura, objeciones) se agregan solas.
- Montos tal como SICOP (moneda incluida). Nada de supuestos: si el pliego adjunto no se leyó, dígalo en
  `datos_faltantes`.

### A7. Registrar y cerrar
```
python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" armar <DATOS>\data\corridas\<fecha>
python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" ingest <DATOS>\data\corridas\<fecha>\corrida.json
python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" finish busqueda
```
`armar` valida que cada oportunidad tenga su análisis (si reclama, complete `analisis.json` y repita).
`finish` vence lo atrasado, genera los PDF de cada oportunidad (`<DATOS>\data\pdfs`), el informe diario
(`<DATOS>\data\informes`, y el semanal los viernes), hace el respaldo y deja el panel abierto en `http://127.0.0.1:8787`.
Cierre la pestaña de SICOP.

### A8. Resumen final (corto)
Nuevas, recomendadas (Conveniente), las que cierran en 3 días o menos, ruta del informe diario y:
"Apruebe o rechace en el panel: http://127.0.0.1:8787". Mencione cualquier paso que no se pudo hacer.

---

## Modo B · Seguimiento (Programado cada 30 min, L-V)

### B1. ¿Hay algo que seguir?
`python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" init` (rutas) y luego `python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" tracked` → si `cantidad` es 0: `python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" expire` y termine con
"Sin oportunidades en seguimiento" (no abra el navegador).

### B2. Paquetes de oferta pendientes
Para cada oportunidad en estado "Aprobada para presentar" sin paquete (no existe
`<DATOS>\data\ofertas\<id>\checklist_oferta.md`): ejecute el Modo C.

### B3. Estado público en SICOP
1. Abra `https://www.sicop.go.cr/app/module/bid/public/tenders`, cargue el colector (A2).
2. `__sicop.start('status', <ids_para_status de tracked>)`, `poll` hasta `LISTO`, lea con `get_page_text`.
3. Cada elemento trae `estado`, `cierre`, `apertura` y `avisos`. Se pasan tal cual al archivo de seguimiento.

### B4. Resultado (acto final) — solo con evidencia
Si el `estado` indica acto final, adjudicación, infructuoso, desierto o revocación, abra el expediente:
1. Navegue a `https://www.sicop.go.cr/moduloPcont/pcont/ctract/es/CE_CEJ_ESQ001.jsp`.
2. Con `javascript_tool`: llene el formulario `frm_search`: `sch_instNo` = número de procedimiento y
   `sch_cont_ymd1` = una fecha anterior a la publicación (dd/mm/aaaa); ejecute `fn_search()`.
3. Haga clic en el resultado (enlace con `fn_detail(...)`): abre `CE_CEJ_ESQ002.jsp`.
4. Antes de abrir el acto final, capture la ventana emergente: `window.__opened=[]; window.open=(u)=>{window.__opened.push(u); return null;}`.
   Haga clic en el enlace con `fn_actoAdjudicacion(...)` y navegue a la URL capturada (`EP_SEJ_COQ623.jsp?...`).
5. Lea el adjudicatario (nombre y cédula) por línea/partida. Esa URL es la **evidencia**.
6. Si algo falla, use `"tipo": "pendiente_verificacion"` con el motivo. Nunca deduzca el resultado.

### B5. Buzón del proveedor (cuando exista la cuenta)
Solo si `<DATOS>\config\config.json` tiene `"buzon": {"habilitado": true}` **y** el usuario ya tiene la sesión de SICOP
abierta en Chrome (inició sesión él mismo con Firma Digital). Nunca inicie sesión ni escriba credenciales. Si la
sesión no está abierta, anote "Buzón: requiere que una persona inicie sesión" y siga. Si está abierta, lea los
mensajes de los procedimientos en seguimiento (sin responder ni descargar nada) y agréguelos como `buzon`.

### B6. Registrar
Escriba `<DATOS>\data\seguimiento\<AAAA-MM-DD_HHMM>.json`:
```json
{"generado": "AAAA-MM-DDTHH:MM",
 "estados": [
  {"id": "20261200740", "estado": "<de status>", "cierre": "...", "apertura": "...", "avisos": [ ... tal cual ... ],
   "resultado": {"tipo": "sin_cambios | en_evaluacion | subsanacion | adjudicada | no_adjudicada | infructuoso | desierto | cancelado | pendiente_verificacion",
                 "detalle": "qué se vio", "evidencia": "URL de SICOP (obligatoria salvo sin_cambios/en_evaluacion)",
                 "adjudicatario": "nombre", "adjudicatarios_ids": ["cédula", "..."]},
   "buzon": [{"fecha": "...", "asunto": "...", "detalle": "...", "requiere_accion": true}]},
  {"id": "...", "error": "texto del error si no se pudo consultar"}
 ]}
```
El sistema decide Adjudicada / No adjudicada comparando las cédulas con la de la empresa (`config.json`);
sin evidencia o sin cédula queda "Pendiente de verificación".
```
python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" followup <DATOS>\data\seguimiento\<archivo>.json
python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" finish seguimiento
```
Cierre la pestaña. Resumen: solo los cambios (o "Sin cambios").

---

## Modo C · Preparar paquete de oferta (oportunidades aprobadas)

1. `python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" oferta <id>` → crea `<DATOS>\data\ofertas\<id>\checklist_oferta.md` con fechas, requisitos,
   documentos, garantías, multas, líneas a cotizar, precio y pasos para presentar.
2. Revise el detalle de SICOP (A4) del concurso y agregue en la misma carpeta `notas_pliego.md` con lo que encontró
   en las condiciones (sin inventar; cite la sección). No descargue ni modifique documentos oficiales.
3. Precio: si `<DATOS>\config\tarifas.json` tiene `"activo": true`, calcule con esas tarifas línea por línea y registre:
   `python "${CLAUDE_SKILL_DIR}\scripts\sicop.py" precio <id> --monto <total> --origen "<desglose: línea x cantidad x tarifa + ...>"`.
   Queda como propuesta que el usuario aprueba en el panel. Si `activo` es false, no calcule nada.
4. El usuario: revisa el paquete en el panel → "Paquete listo" → aprueba el precio → **autoriza la presentación** →
   presenta en SICOP con Firma Digital → registra el número de oferta en el panel. Claude no hace ninguno de estos pasos.

---

## Referencia rápida

| Comando | Para qué |
|---|---|
| `params` | parámetros del colector (palabras clave, códigos, ids conocidos) |
| `juntar <carpeta> <nombre>` | une `<nombre>_i.part` → `<nombre>.json` |
| `armar <carpeta>` | `base.json` + `analisis.json` → `corrida.json` |
| `ingest <corrida.json>` | registra la corrida (no duplica) |
| `tracked` | oportunidades en seguimiento + ids para `status` |
| `followup <archivo>` | aplica el seguimiento (exige evidencia) |
| `oferta <id>` / `precio <id> ...` | paquete de oferta / precio calculado con tarifas |
| `finish busqueda\|seguimiento` | vencidas, PDFs, informe, respaldo, panel |
| `status`, `report diario\|semanal`, `pdfs --all`, `backup`, `panel --open`, `selftest` | mantenimiento |

Estados (15): Nueva, En análisis, Pendiente de aprobación, Aprobada para presentar, Rechazada, Pendiente de
autorización de presentación, Presentación pendiente, Oferta presentada, En evaluación, Requiere subsanación,
Adjudicada, No adjudicada, Vencida, Cancelada, Pendiente de verificación.
