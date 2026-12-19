# Programado 2 · Seguimiento SICOP

- **taskId:** `sicop-seguimiento`
- **Título:** SICOP · seguimiento
- **Frecuencia:** cada 30 minutos de 7:15 a 17:45, lunes a viernes, hora local (cron `15,45 7-17 * * 1-5`).
  Para otro intervalo cambie solo el cron (cada hora: `15 7-17 * * 1-5`).
- **Requisitos:** computadora encendida, app de Claude abierta, Chrome abierto con la extensión Claude in Chrome
  conectada. Para leer el buzón del proveedor, además `"buzon": {"habilitado": true}` en la configuración y una
  persona con la sesión de SICOP ya iniciada en ese Chrome.

## Instrucción

```
Usa la skill sicop-cotizaciones en Modo B (seguimiento) y síguela paso a paso.
Primero ejecuta "tracked"; si no hay oportunidades en seguimiento, ejecuta "expire" y termina sin abrir el navegador.
Si hay: prepara el paquete de oferta (Modo C) de las aprobadas que aún no lo tengan, revisa en SICOP el estado público, los avisos y el acto final (solo con evidencia), lee el buzón únicamente si está habilitado y la sesión ya fue iniciada por una persona, registra con "followup" y termina con "finish seguimiento".
Reglas: no presentes ofertas, no inicies sesión, no evadas controles, no marques adjudicada o no adjudicada sin evidencia verificable, no contactes a nadie.
Responde solo con los cambios encontrados (o "Sin cambios").
```
