# R26-N10-C/D/E — worker editorial offline

Reutiliza el planificador N10-A, el adaptador de imágenes de N8-A y el exportador C13 probado en N8-D. No modifica Cloud RC18, EmuELEC, el catálogo firmado, GitHub ni GamingCloud. Solo prepara candidatos editoriales en Ubuntu. La publicación y el tratamiento de conflictos con el contenido existente requieren una fase separada y autorización de redistribución.

## Ejecución

En `~/GitHub/skyscraper`, instalar solo estos archivos nuevos, verificar SHA256SUMS y ejecutar:

```bash
python3 -B tools/test_gamingcloud_worker.py -v
python3 -B tools/gamingcloud-worker.py --master root@192.168.1.102 --platform gba --limit 3 --group-size 3
```

Tras el piloto real y su comprobación, ejecutar el mismo proceso para el inventario completo:

```bash
python3 -B tools/gamingcloud-worker.py --master root@192.168.1.102 --limit 3489 --group-size 20
```

MASTER debe estar accesible por SSH con clave de host previamente conocida. El usuario SSH puede cambiar con `--master`. Si Ubuntu y MASTER no comparten resolución de mtime, el worker bloqueará la fila; no saltarse la validación. Usa el binario parcheado acreditado N9-A, configurado en español, y un único hilo. Los flags se contrastan con la ayuda del binario real y los exportadores existentes con `--help`. Los archivos originales del scraper permanecen intactos. Los nuevos lotes se aíslan en `~/GitHub/gamingcloud-scraper/skyscraper/state/worker-runs/run-*` (modo privado). El método de comprobación de revisión es el mismo que `gaming_navigation.walk_slot` en RC18: SHA256 del JSON canónico `[ruta,tamaño,mtime_ns]` con LF. No es un hash del contenido ROM; se protege además con stat local antes/después.

## Estados y recuperación

- READY: candidato de preparación completo (8 campos, 3 imágenes), sin publicar.
- INCOMPLETE con recibo: candidato parcial válido y exportado; faltantes explícitos, sin inventar fechas ni otros campos. Se conserva y no se vuelve a consultar automáticamente.
- INCOMPLETE sin recibo: interrumpido, no encontrado o no acreditado; hasta 3 intentos en sesiones posteriores.
- REMOVED: respetado por el planificador actual.

Cada lote terminado tiene `receipt.json`, mapping autenticado antes y después, caché aislada, editorial optimizado y C13 (`c13/<sha256>/editorial.json` y objetos). El recibo se escribe después de validar y sincronizar el lote; si el proceso cae antes de actualizar SQLite, el reinicio recupera el recibo. Un lote interrumpido antes de su recibo puede requerir un nuevo scraping; conserva sus archivos para diagnóstico. No se reutiliza una caché anterior sin acreditación documental de revisión y política; los 20 candidatos históricos se conservan, pero no se promueven automáticamente. Se revalida el hash y la identidad de cada lote confirmado al reiniciar. Si la generación cambia, los candidatos de revisiones intactas se conservan, pero la entrega futura debe prepararse contra una generación todavía reconocida o regenerarse con el mapping actual.

El worker se bloquea por exclusión mutua, cambios de revisión, política inesperada, errores de validación, interrupciones y falta de cuota suficiente. Se detiene entre lotes si no obtiene un contador de cuota o su mínimo es menor que 200. No presupone cuántas peticiones consume cada juego; ScreenScraper conserva su límite. No ejecutar el planificador manualmente mientras corre el worker. Los logs privados pueden contener datos del proveedor: no compartirlos sin revisar. Las pruebas incluidas son sintéticas, no sustituyen el piloto en Ubuntu. El punto de integración con el adaptador local no se ha ejecutado en ese equipo desde ChatGPT.
