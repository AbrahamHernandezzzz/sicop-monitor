# Instalar con un solo prompt

1. En la computadora donde va a correr el monitor (Windows 10/11), abra la **app de Claude**, pestaña **Code**,
   e inicie una sesión nueva. Puede ser sin carpeta.
2. Pegue el texto de abajo y envíelo.
3. Acepte los permisos que Claude pida mientras instala. Claude solo le preguntará:
   - los datos de la empresa;
   - si puede instalar Python, en caso de que falte;
   - su contraseña del panel, que usted escribe en una terminal y nunca en el chat.

```
Instala y deja funcionando en esta computadora el monitor de licitaciones SICOP de
https://github.com/AbrahamHernandezzzz/sicop-monitor. Hazlo tú de principio a fin y pregúntame solo lo que necesites de mí.

1. Descarga el repo en %USERPROFILE%\sicop-monitor: con "git clone" si hay git; si no, descarga
   https://github.com/AbrahamHernandezzzz/sicop-monitor/archive/refs/heads/main.zip y deja su contenido
   (lo que está dentro de la carpeta sicop-monitor-main del ZIP) directamente en %USERPROFILE%\sicop-monitor.
   Si la carpeta ya existe, actualízala (git pull o ZIP nuevo). Nunca borres %USERPROFILE%\SICOP: ahí están los datos.
2. Si no hay Python 3.10 o superior, pídeme permiso e instálalo con winget (Python.Python.3.12).
3. Dentro de %USERPROFILE%\sicop-monitor ejecuta:
   powershell -ExecutionPolicy Bypass -File instalar.ps1 -SinPassword
4. Lee %USERPROFILE%\.claude\skills\sicop-cotizaciones\SKILL.md y sigue completo el "Modo 0 · Instalación":
   datos de la empresa, contraseña del panel (la escribo yo en una terminal, nunca en el chat),
   las dos tareas programadas (búsqueda lunes a viernes 7:00 y seguimiento cada 30 minutos),
   revisión de Claude in Chrome y verificación final.
5. Termina con un resumen corto de qué quedó listo y qué falta, y pregúntame si quiero hacer ya la primera
   búsqueda de prueba con "Ejecutar ahora".

Reglas: no presentes ofertas, no inicies sesión en SICOP ni en otros sitios, no evadas CAPTCHA ni controles,
no escribas ni guardes contraseñas.
```

Al terminar quedan:

- **la skill** `sicop-cotizaciones`, en `%USERPROFILE%\.claude\skills`;
- **los datos**, en `%USERPROFILE%\SICOP`, junto con los atajos `sicop.cmd` y `Abrir panel SICOP.cmd`;
- **dos tareas programadas** en la app de Claude:
  - **SICOP · búsqueda diaria:** lunes a viernes a las 7:00;
  - **SICOP · seguimiento:** cada 30 minutos de 7:15 a 17:45.

Para que las tareas corran, la computadora debe estar encendida, con la app de Claude abierta y Chrome con la
extensión **Claude in Chrome** conectada.
