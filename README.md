# SICOP Monitor para Claude · licitaciones de aire acondicionado

Skill para Claude que vigila **SICOP** (Sistema Integrado de Compras Públicas de Costa Rica) y busca concursos de
aire acondicionado y climatización: instalación, mantenimiento preventivo y correctivo, reparación, suministro y repuestos.

Para cada concurso, el sistema:

- lo analiza sin inventar datos;
- genera un PDF;
- lo deja en un panel local esperando su aprobación.

Después da seguimiento a las oportunidades aprobadas hasta el resultado. Funciona con dos **Programados**
(tareas automáticas de la app de Claude):

- **Búsqueda diaria:** lunes a viernes a las 7:00.
- **Seguimiento:** cada 30 minutos.

> Proyecto independiente y no oficial. No está afiliado a SICOP ni al Ministerio de Hacienda. Solo consulta las
> páginas públicas de SICOP, con el navegador y a ritmo bajo. **Nunca presenta ofertas:** eso lo hace una persona con
> Firma Digital, después de autorizarlo en el panel.

```
Programado 7:00 (L-V)          Usted (panel local)          Programado cada 30 min
┌──────────────────────┐      ┌──────────────────────┐     ┌───────────────────────────┐
│ Busca en SICOP       │      │ Aprueba / rechaza    │     │ Prepara paquete de oferta │
│ Analiza cada concurso│ ───► │ con motivo           │ ──► │ Revisa estado, avisos y   │
│ PDF + informe diario │      │ Aprueba precio       │     │ acto final (con evidencia)│
│ Respaldo             │      │ Autoriza presentación│     │ Actualiza panel e informes│
└──────────────────────┘      └──────────────────────┘     └───────────────────────────┘
                                         │
                                         ▼
                      Presentación en SICOP: una persona con Firma Digital
```

## Requisitos

- **Windows 10 u 11** con la **app de Claude** (pestaña Code). Los Programados corren con la app abierta y la
  computadora encendida.
- **Google Chrome** con la extensión **Claude in Chrome** conectada.
- **Python 3.10 o superior.** Si falta, Claude puede instalarlo con su permiso.

## Instalación

### Opción 1 · Pedírselo a Claude (recomendada)

En la app de Claude, pestaña **Code**, abra una sesión nueva y escriba:

```
Instala SICOP: clona https://github.com/AbrahamHernandezzzz/sicop-monitor en %USERPROFILE%\sicop-monitor,
ejecuta "powershell -ExecutionPolicy Bypass -File instalar.ps1 -SinPassword" dentro de esa carpeta,
y luego lee %USERPROFILE%\.claude\skills\sicop-cotizaciones\SKILL.md y sigue el Modo 0 (instalación y Programados).
```

Claude hace lo siguiente:

1. Instala la skill y la dependencia `reportlab`.
2. Crea la carpeta de datos `%USERPROFILE%\SICOP`.
3. Le pide los datos de la empresa.
4. Crea los dos Programados.

Usted solo tiene que poner la contraseña del panel:

```powershell
& "$env:USERPROFILE\SICOP\sicop.cmd" set-password
```

### Opción 2 · Manual

1. Descargue el repo (botón **Code → Download ZIP**, o `git clone`) y descomprímalo.
2. En PowerShell, dentro de la carpeta del repo, ejecute:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\instalar.ps1
   ```
3. En Claude (pestaña Code) escriba: **Configura los Programados de SICOP**.

### Opción 3 · Como plugin de Claude Code

```
/plugin marketplace add AbrahamHernandezzzz/sicop-monitor
/plugin install sicop-cotizaciones@sicop-monitor
```

Después escriba **Configura los Programados de SICOP**. Con un plugin, confirme una vez con **Ejecutar ahora**
que el Programado encuentra la skill. Si no la encuentra, use la opción 1 o la 2. No instale la skill de las dos
formas a la vez.

### Después de instalar

1. Complete `%USERPROFILE%\SICOP\config\config.json` → `empresa`:
   - nombre;
   - razón social;
   - **cédula jurídica**, necesaria para saber si una adjudicación es suya.

   Claude se lo pide en el Modo 0.
2. Complete `%USERPROFILE%\SICOP\config\perfil_empresa.md` con zonas, capacidades y montos. Sirve para la
   recomendación "Conveniente / Revisar / No conveniente".
3. Opcional: `config\tarifas.json`. Mientras `"activo": false`, no se calcula ningún precio y queda
   "Pendiente de cotización".
4. La primera vez que Claude abra SICOP, permita el sitio `sicop.go.cr` en la extensión Claude in Chrome.

## Uso diario

1. **Panel:** doble clic en `%USERPROFILE%\SICOP\Abrir panel SICOP.cmd`, o abra `http://127.0.0.1:8787`.
2. **Informe diario:** `%USERPROFILE%\SICOP\data\informes\informe_diario_<fecha>.pdf`. Son unas 3 páginas: qué entró,
   qué se recomienda y qué cierra pronto. Cada oportunidad tiene además su PDF completo con los 13 puntos del análisis.
3. **Decisión:** en el panel, **Aprobar** o **Rechazar** cada oportunidad, con su motivo.
4. **Oportunidades aprobadas:**
   - El seguimiento prepara el **paquete de oferta**: requisitos, documentos, garantías, líneas a cotizar y pasos.
   - Usted ingresa el precio y lo aprueba.
   - Marca "Paquete listo".
   - **Autoriza la presentación.**
   - Presenta en SICOP con su Firma Digital.
   - Registra el número de oferta en el panel.
5. **Seguimiento:** revisa estado, avisos y resultado.
   - Solo marca "Adjudicada" o "No adjudicada" con evidencia de SICOP: el acto final y la cédula del adjudicatario.
   - Sin evidencia, queda "Pendiente de verificación".

## Lo que el sistema NO hace

| No hace | Quién lo hace |
|---|---|
| Presentar ofertas o firmar documentos | Usted, con Firma Digital, después de autorizarlo en el panel |
| Iniciar sesión en SICOP, CAPTCHA o MFA | Una persona. El sistema nunca evade controles de acceso |
| Leer el buzón del proveedor sin sesión | Cuando tenga cuenta: `"buzon": {"habilitado": true}` en `config.json` y la sesión iniciada por usted en Chrome. Claude solo lee |
| Inventar precios, cantidades o requisitos | Lo no publicado queda en "Datos faltantes" |
| Contactar instituciones o enviar mensajes | No está automatizado. Las notificaciones son solo las del panel |
| Llamar a la API de SICOP desde scripts | Se usa la consulta pública en el navegador. El firewall de SICOP no se evade |

## Seguridad y privacidad

- El panel escucha solo en `127.0.0.1` y no se ve desde la red.
- Protecciones del panel:
  - contraseña guardada con hash PBKDF2;
  - sesión de 8 horas;
  - bloqueo tras 5 intentos fallidos;
  - protección CSRF;
  - registro de actividad.
- No hay contraseñas, tokens ni datos personales en el código.
- Todos sus datos quedan en `%USERPROFILE%\SICOP`: base de datos, PDFs, informes, configuración y respaldos.
  **No suba esa carpeta a ningún repositorio.**
- Respaldo automático de la base de datos en cada corrida. Se conservan los últimos 30.

## Actualizar y desinstalar

- **Actualizar:** `git pull` en la carpeta del repo y vuelva a ejecutar `instalar.ps1`. Si lo instaló como plugin,
  use `/plugin update`. Sus datos en `%USERPROFILE%\SICOP` no se tocan.
- **Desinstalar:**
  1. Borre los Programados en la app de Claude.
  2. Borre la carpeta `%USERPROFILE%\.claude\skills\sicop-cotizaciones`.
  3. Si ya no quiere los datos, borre también `%USERPROFILE%\SICOP`.

## Estructura del repo

```
.claude-plugin/              plugin.json y marketplace.json (instalación como plugin)
skills/sicop-cotizaciones/
  SKILL.md                   instrucciones para Claude (Modo 0 instalación, A búsqueda, B seguimiento, C oferta)
  programados/               texto y horario de los 2 Programados
  scripts/                   sicop.py (CLI), sicop_collector.js (consulta pública en el navegador), db.py, pdfgen.py, common.py
  panel/                     server.py y estilos del panel local
  plantillas/config/         config.json, perfil_empresa.md y tarifas.json iniciales
instalar.ps1                 instalación en Windows
```

## Comandos útiles

```powershell
& "$env:USERPROFILE\SICOP\sicop.cmd" status
```
```powershell
& "$env:USERPROFILE\SICOP\sicop.cmd" selftest
```
```powershell
& "$env:USERPROFILE\SICOP\sicop.cmd" panel --open
```
```powershell
& "$env:USERPROFILE\SICOP\sicop.cmd" report diario
```
```powershell
& "$env:USERPROFILE\SICOP\sicop.cmd" backup
```

`status` muestra el resumen del tablero y `selftest` revisa la instalación.

## Estados

Nueva · En análisis · Pendiente de aprobación · Aprobada para presentar · Rechazada ·
Pendiente de autorización de presentación · Presentación pendiente · Oferta presentada · En evaluación ·
Requiere subsanación · Adjudicada · No adjudicada · Vencida · Cancelada · Pendiente de verificación.
Cada cambio queda en el historial con fecha, fuente y evidencia.
