# Self-hosted finance automation

🇬🇧 [Read in English](README.md)

Sistema de finanzas personales autoalojado con Docker. Junta una app de presupuesto ([Sure](https://github.com/we-promise/sure)), un motor de automatizaciones ([n8n](https://n8n.io)), un lector propio de estados de cuenta bancarios y backups cifrados que se verifican solos.

Todo corre en local: los datos financieros no salen de la máquina, salvo como backup cifrado.

**Estado:** las fases 1 y 2 (infraestructura, cuentas, categorías e importación del historial) están terminadas; la fase 3 (registro del efectivo) está en curso. Ver la [hoja de ruta](#hoja-de-ruta).

## Qué hace

- **Importa estados de cuenta sin errores silenciosos.** El lector (`lector/`, Python + FastAPI) convierte los PDF, TXT, CSV y Excel del banco en transacciones. Comprueba el balance línea a línea y los totales del pie del estado. Si falta o sobra una sola línea, el estado se rechaza y no se importa.
- **Concilia fuentes distintas.** El reporte de movimientos trae el nombre del comercio pero no el balance; el estado oficial en PDF trae el balance pero no el comercio. El lector cruza ambos y solo acepta el reporte si cuadra con el oficial.
- **Une meses y reportes solapados** de una misma cuenta sin duplicar movimientos, usando cada estado oficial como ancla.
- **Backups cifrados, programados y verificados** con restic (Backblaze B2 o Google Drive). Cualquier backup se puede restaurar en bases temporales para comprobar que sirve.
- **Scripts para la API de Sure**: crear el árbol de categorías, subir importaciones para revisarlas antes de publicarlas y registrar el efectivo retirado sin detalle. Todos son idempotentes y muestran un plan antes de aplicar nada.

## Arquitectura

| Servicio | Imagen | Función |
|---|---|---|
| `web`, `worker` | `ghcr.io/we-promise/sure` | App de finanzas y tareas en segundo plano (Rails + Sidekiq) |
| `db` | `postgres:16` | Una instancia con dos bases aisladas: Sure y n8n |
| `redis` | `redis:7-alpine` | Cola de Sidekiq |
| `n8n` | `n8nio/n8n` | Automatizaciones; habla con Sure solo por su API (`http://web:3000`) |
| `lector` | se construye desde `./lector` | Lector y validador de estados de cuenta (sin puertos publicados) |
| `backup` / `restore` | se construye desde `./backup` | restic: backup, verificación y restauración |

```
                ┌──────────── red interna de Docker ────────────┐
 navegador ──►  │  Sure (web/worker) ◄── API ── n8n ──► lector  │
 (127.0.0.1)    │        │                       │              │
                │        └──── Postgres ◄────────┘    Redis     │
                │                 │                             │
                │              backup ──► restic (cifrado) ──►  │──► B2 / Google Drive
                └───────────────────────────────────────────────┘
```

## Decisiones de diseño

- **Un Postgres, dos bases y dos usuarios.** Cada usuario solo puede conectarse a su base: n8n no puede leer los datos de Sure directamente y tiene que pasar por la API.
- **Backup propio en vez del que trae Sure.** El de Sure respalda solo Sure y sin cifrar. Este respalda Sure, n8n, los volúmenes y la configuración, todo cifrado, con retención de 7 diarios, 4 semanales y 12 mensuales, y `restic check`.
- **Pensado para un equipo que no está siempre encendido.** Al arrancar, si el último backup correcto tiene más de 24 h, respalda en ese momento. Sidekiq tiene un margen amplio para ponerse al día con los trabajos programados que se perdieron.
- **Versiones fijadas**, nunca `latest`. Todas las imágenes tienen variante arm64 y amd64, así que el mismo `docker-compose.yml` funciona en ambas.
- **Volúmenes con nombre y `name: finanzas`.** Los datos no dependen de la carpeta ni de la máquina: mudarse a otro equipo es hacer backup y restaurar.
- **El lector prefiere fallar a importar mal.** Un estado con errores no genera CSV, y cada error dice en qué línea está y cuánto no cuadra.
- **Escrituras idempotentes.** Las transacciones creadas por la API llevan `external_id` y `source`, así que repetir un script (o reprocesar después de un restore) nunca duplica. Las importaciones se suben sin publicar, para revisarlas antes en Sure.

## Seguridad

- Los puertos solo se publican en `127.0.0.1`; el lector no publica ninguno.
- `scripts/init-env.sh` genera todas las claves con `openssl rand` y crea `.env` con permisos 600. El `.env` nunca se sube al repositorio.
- `.gitignore` excluye `.env` y cualquier archivo bancario (PDF, CSV, XLS, TXT, OFX…).
- `scripts/revisar-antes-de-subir.sh` revisa lo preparado para commit sin imprimir ningún secreto: nombres de archivo prohibidos, archivos de más de 500 KB, valores reales del `.env` copiados en otros archivos, patrones de tokens conocidos y el correo del autor. Instálalo como hook `pre-commit` después de clonar (los hooks no se versionan):

  ```bash
  printf '#!/bin/sh\nexec bash scripts/revisar-antes-de-subir.sh\n' > .git/hooks/pre-commit
  chmod +x .git/hooks/pre-commit
  ```
- Los scripts piden la clave API de Sure sin mostrarla en pantalla.

## Puesta en marcha

Requisitos: Docker (Desktop o Engine) con unos 4 GB de memoria. Desarrollado en WSL2 (Ubuntu) con Docker Desktop.

```bash
git clone https://github.com/danielmp0415/self-hosted-finance-automation.git finanzas
cd finanzas
sh scripts/init-env.sh          # crea .env con claves aleatorias
```

Completa en `.env` la zona horaria (`TZ`), los datos del banco para el lector (`LECTOR_MONEDA`, `LECTOR_SIMBOLO`, `LECTOR_PAIS`, `LECTOR_CIUDADES`) y el destino de los backups (ver abajo), y guarda una copia del `.env` en un gestor de contraseñas. Sin `RESTIC_PASSWORD` no se pueden leer los backups, y sin las claves `ACTIVE_RECORD_ENCRYPTION_*` no se pueden leer los datos cifrados de Sure.

```bash
docker compose up -d --build
docker compose ps
```

- Sure: <http://localhost:3010>. Después de crear la cuenta, conviene cerrar el registro en *Settings → Self-Hosting → Onboarding → Closed*.
- n8n: <http://localhost:5678>

### Destino de los backups

**Backblaze B2 (API S3):** crea un bucket privado y una *Application Key* limitada a ese bucket.

```
RESTIC_REPOSITORY=s3:https://<endpoint-del-bucket>/<bucket>/finanzas
AWS_ACCESS_KEY_ID=<keyID>
AWS_SECRET_ACCESS_KEY=<applicationKey>
```

**Google Drive (rclone):** crea un client ID propio de Google y ejecuta `rclone authorize "drive" "CLIENT_ID" "CLIENT_SECRET" --drive-scope drive.file`. Con `drive.file`, el token solo ve los archivos que crea esta app.

```
RESTIC_REPOSITORY=rclone:gdrive:finanzas-backup
RCLONE_CONFIG_GDRIVE_CLIENT_ID=<client id>
RCLONE_CONFIG_GDRIVE_CLIENT_SECRET=<client secret>
RCLONE_CONFIG_GDRIVE_TOKEN='{"access_token":"...","refresh_token":"...",...}'
```

### Backups

```bash
docker compose run --rm backup init       # crea el repositorio cifrado (una vez)
docker compose run --rm backup now        # backup manual
docker compose run --rm backup verify     # lo restaura en bases temporales y lo comprueba
docker compose run --rm backup snapshots
docker compose run --rm backup status
```

Después, el contenedor `backup` trabaja solo: hace un backup diario a partir de `BACKUP_HOUR`, aplica la retención y ejecuta `restic check`. Su estado queda en `status.json`, que n8n puede leer para alertar si pasan más de 48 h sin backup correcto. Los avisos de fallo pasan a ser por correo (ver la hoja de ruta); `backup.sh` todavía incluye un aviso opcional por Telegram que queda apagado si no se configura.

### Restaurar

```bash
docker compose stop web worker n8n backup
docker compose run --rm restore latest    # o el ID de un snapshot
docker compose up -d
```

`restore` se niega a continuar si hay conexiones abiertas, avisa si las versiones de Sure o n8n no coinciden con las del backup, pide confirmación escrita y deja la configuración del backup en `./restored-config/<fecha>/` para compararla con el `.env` actual.

## Lector de estados de cuenta

Ver [`lector/README.es.md`](lector/README.es.md). Está escrito para los formatos de un banco concreto (aquí llamado *BancoXYZ*); la moneda, el símbolo, el país y las ciudades que el banco pega al nombre del comercio se configuran en `.env`. La estructura sirve para otros bancos: un lector por formato que devuelve un modelo común (`Estado` → `Transaccion`), validaciones que producen errores legibles y una salida CSV lista para importar en Sure.

## Pruebas

```bash
cd lector
pip install -r requirements.txt pytest httpx
python -m pytest -q
```

Las pruebas usan estados de cuenta inventados con el mismo formato que los reales, y una moneda y un país ficticios (`XYZ`, `X$`, `XY`).

## Estructura

```
.
├── docker-compose.yml
├── .env.example               plantilla de configuración (sin secretos)
├── backup/                    imagen y script de backup, verify y restore (restic)
├── postgres/initdb/           crea la base y el usuario de n8n
├── lector/                    lector y validador de estados de cuenta (FastAPI)
│   ├── lector/                extractos.py, conciliar.py, unir.py, servidor.py
│   └── tests/
└── scripts/
    ├── init-env.sh            genera .env con claves aleatorias
    ├── revisar-antes-de-subir.sh   revisión de secretos antes del commit
    ├── crear_categorias.py    árbol de categorías en Sure
    ├── subir_importacion.py   sube un CSV a Sure sin publicarlo
    └── efectivo_sin_detalle.py     gasto mensual por el efectivo retirado sin detalle
```

## Hoja de ruta

| # | Fase | Estado |
|---|---|---|
| 1 | docker-compose con Sure + n8n + backups cifrados | ✅ Terminada |
| 2 | Cuentas, árbol de categorías e importación del historial con el lector | ✅ Terminada |
| 3 | Gastos en efectivo desde un formulario de Google, procesados por n8n hacia Sure (con "deshacer") | 🚧 En curso |
| 4 | Consumos de tarjeta desde los correos de notificación del banco, con reglas | Pendiente |
| 5 | Clasificación con IA | Pendiente |
| 6 | Conciliación automática con los estados oficiales, con reportes por correo | Pendiente |
| 7 | Inversiones | Pendiente |
| 8 | Paneles de análisis (usuario de base de datos de solo lectura) | Pendiente |
| 9 | Mudanza a un equipo Linux dedicado mediante backup y restauración | Pendiente |

Por qué un formulario de Google y no un bot de chat para el efectivo: el formulario exige iniciar sesión con Google y guarda quién envió cada registro, así que n8n solo acepta la cuenta del dueño; a un bot le puede escribir cualquiera. Además funciona con la computadora apagada: n8n se pone al día al arrancar. Los avisos del sistema (backup fallido o atrasado, reportes de conciliación) van por correo y solo cuando hace falta.
