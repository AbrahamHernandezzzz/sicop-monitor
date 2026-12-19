# Programado 1 · Búsqueda diaria SICOP

- **taskId:** `sicop-busqueda-diaria`
- **Título:** SICOP · búsqueda diaria
- **Frecuencia:** lunes a viernes a las 7:00, hora local (cron `0 7 * * 1-5`)
- **Requisitos:** computadora encendida, app de Claude abierta, Chrome abierto con la extensión Claude in Chrome conectada.

## Instrucción

```
Usa la skill sicop-cotizaciones en Modo A (búsqueda diaria) y síguela paso a paso.
Busca en SICOP los concursos nuevos de aire acondicionado y climatización, analiza cada uno solo con lo publicado, regístralos (juntar, armar, ingest) y termina con "finish busqueda": PDF por oportunidad, informe diario, respaldo y panel.
Reglas: no presentes ofertas, no inicies sesión en SICOP, no evadas CAPTCHA ni controles, no inventes precios ni condiciones, no contactes a nadie.
Al final responde con un resumen corto: nuevas, recomendadas, las que cierran en 3 días o menos, la ruta del informe diario y "Apruebe o rechace en el panel: http://127.0.0.1:8787". Si un paso no se pudo hacer, dilo.
```
