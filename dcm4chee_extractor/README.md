# DCM4CHEE Study Extractor & Forwarder

Aplicación para extraer estudios completados de un PACS DCM4CHEE 2.x y reenviarlos automáticamente a otro nodo DICOM.

## Características

- ✅ **Extracción automática**: Consulta la base de datos de DCM4CHEE para detectar estudios completados
- ✅ **Control de duplicados**: Registra estudios enviados para evitar reenvíos
- ✅ **Detección de estudios completos**: Solo envía estudios que no están recibiendo imágenes
- ✅ **Reintentos automáticos**: Reintenta enviar estudios fallidos
- ✅ **Dashboard web**: Interfaz para monitorear, ver logs y realizar acciones manuales
- ✅ **Servicio Windows**: Se ejecuta en segundo plano e inicia automáticamente

## Requisitos

- Python 3.8+
- Acceso a la base de datos MySQL de DCM4CHEE
- Acceso a la carpeta de archivos DICOM de DCM4CHEE (montaje de red)
- Conectividad al nodo PACS destino

## Instalación

### 1. Instalar dependencias

```bash
pip install -r requirements.txt
```

### 2. Configurar

Editar `config.ini` con los parámetros de conexión:

```ini
[DCM4CHEE]
host = 192.168.2.198
port = 3306
database = pacsdb
username = root
password = tu_password
storage_path = \\servidor\carpeta\PACS

[DESTINATION]
ae_title = PACSDRE
host = 192.168.2.198
port = 11112
```

### 3. Probar conexiones

```bash
python main.py --test
```

### 4. Ejecutar

**En consola (recomendado para desarrollo):**
```bash
python main.py
```
O usar el script:
```
run_console.bat
```

**Como servicio Windows:**
```bash
# Ejecutar como Administrador
python windows_service.py install
python windows_service.py start
```
O usar el instalador:
```
install_service.bat (como Administrador)
```

## Uso

### Modos de ejecución

| Comando | Descripción |
|---------|-------------|
| `python main.py` | Ejecución normal con dashboard |
| `python main.py --test` | Probar conexiones |
| `python main.py --dry-run` | Simular extracción sin enviar |
| `python main.py --extract-once` | Ejecutar una vez y salir |
| `python main.py --no-dashboard` | Sin dashboard web |

### Dashboard Web

Accede a `http://localhost:5081` para:

- Ver estadísticas en tiempo real
- Monitorear estudios enviados, pendientes y fallidos
- Ver estudios actualmente recibiendo imágenes
- Consultar logs de actividad
- Forzar extracción manual
- Reenviar estudios fallidos
- Marcar estudios como ignorados

### Servicio Windows

| Comando | Descripción |
|---------|-------------|
| `python windows_service.py install` | Instalar servicio |
| `python windows_service.py start` | Iniciar servicio |
| `python windows_service.py stop` | Detener servicio |
| `python windows_service.py restart` | Reiniciar servicio |
| `python windows_service.py remove` | Eliminar servicio |
| `python windows_service.py status` | Ver estado |

## Configuración

### config.ini

```ini
[DCM4CHEE]
db_type = mysql
host = 192.168.2.198
port = 3306
database = pacsdb
username = root
password = password
storage_path = \\servidor\carpeta\PACS

[EXTRACTION]
# Minutos sin actualizaciones para considerar estudio completo
completion_threshold_minutes = 10
# Intervalo de verificación
check_interval_minutes = 5
# Fecha desde la cual extraer estudios
start_from_date = 2026-01-26

[DESTINATION]
ae_title = PACSDRE
host = 192.168.2.198
port = 11112

[SENDER]
ae_title = DCM4CHE_EXTRACTOR
timeout = 30

[RETRY]
enabled = true
max_retries = 3
retry_delay_minutes = 15

[DASHBOARD]
enabled = true
host = 0.0.0.0
port = 5081

[LOGGING]
log_level = INFO
log_retention_days = 30
```

### Parámetros importantes

- **completion_threshold_minutes**: Tiempo que debe pasar sin nuevas imágenes para considerar un estudio "completo". Ajusta según la velocidad de tus equipos.
- **check_interval_minutes**: Cada cuánto se verifica si hay nuevos estudios.
- **start_from_date**: Solo procesa estudios creados después de esta fecha.

## Estructura de archivos

```
dcm4chee_extractor/
├── config.ini              # Configuración
├── main.py                 # Punto de entrada principal
├── dcm4chee_connector.py   # Conexión a DB DCM4CHEE
├── study_tracker.py        # Tracking SQLite local
├── dicom_sender.py         # Cliente DICOM SCU
├── extraction_engine.py    # Motor de extracción
├── web_dashboard.py        # API REST Flask
├── windows_service.py      # Wrapper servicio Windows
├── requirements.txt        # Dependencias
├── install_service.bat     # Instalador
├── run_console.bat         # Ejecutar en consola
├── data/                   # Base de datos local
│   └── tracking.db
├── logs/                   # Logs
└── templates/
    └── dashboard.html
```

## Logs

Los logs se guardan en la carpeta `logs/`:
- `extractor_YYYYMMDD.log`: Log diario de la aplicación
- `service.log`: Log del servicio Windows

## Solución de problemas

### Error de conexión a DCM4CHEE
- Verificar IP, puerto y credenciales en config.ini
- Asegurar que el firewall permite la conexión

### Error de conexión al destino
- Verificar que el nodo destino está en línea
- Verificar AE Title, IP y puerto
- Probar con C-ECHO desde otra herramienta

### Archivos no encontrados
- Verificar que el montaje de red está disponible
- Verificar la ruta `storage_path` en config.ini

### El servicio no inicia
- Verificar logs en `logs/service.log`
- Ejecutar manualmente para ver errores: `python main.py`
