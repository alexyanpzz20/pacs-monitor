# DICOM Forwarder - Nodo de Reenvío DICOM

Aplicación portátil para reenvío de estudios DICOM con gestión de fallos y reintentos automáticos.

## Características

- 📥 **Recepción DICOM** (SCP) - Recibe estudios de equipos médicos
- 📤 **Reenvío DICOM** (SCU) - Envía estudios al PACS destino
- 🔄 **Reintentos Automáticos** - 3 intentos con backoff exponencial
- 🖥️ **Interfaz Web** - Panel para reenvío manual de estudios fallidos
- 🗑️ **Limpieza Automática** - Elimina estudios mayores a 5 días
- 📝 **Logs Detallados** - Registro completo de operaciones y errores
- 🪟 **Servicio Windows** - Ejecuta en segundo plano, inicia automáticamente

## Instalación Rápida

### Opción 1: Script Automático (Recomendado)

1. Clic derecho en `install_service.bat` → **Ejecutar como administrador**
2. Esperar a que complete la instalación
3. El servicio se instalará y configurará automáticamente

### Opción 2: Instalación Manual

```powershell
# 1. Crear entorno virtual
python -m venv venv

# 2. Activar entorno
.\venv\Scripts\activate

# 3. Instalar dependencias
pip install -r requirements.txt

# 4. Configurar pywin32 para servicios
python -m pywin32_postinstall -install

# 5. Instalar servicio (como Administrador)
python windows_service.py install
```

## Configuración

Editar `config.ini` antes de iniciar:

```ini
[PROXY]
ae_title = DICOM_FWD     # AE Title de este nodo
port = 11115              # Puerto DICOM

[DESTINATION]
ae_title = PACS           # AE Title del PACS destino
host = 192.168.1.100      # IP del PACS
port = 11112              # Puerto del PACS
```

## Uso

### Iniciar Servicio

```powershell
python windows_service.py start
```

O desde **services.msc** → buscar "DICOM Forwarder Service" → Iniciar

### Panel de Control Web

Abrir en navegador: **http://127.0.0.1:5080**

Permite:
- Ver estadísticas
- Ver estudios fallidos
- Reintentar estudios manualmente
- Eliminar registros

### Comandos del Servicio

```powershell
python windows_service.py install   # Instalar servicio
python windows_service.py start     # Iniciar
python windows_service.py stop      # Detener
python windows_service.py restart   # Reiniciar
python windows_service.py remove    # Eliminar servicio
python windows_service.py status    # Ver estado
```

## Estructura de Archivos

```
dicom_forwarder/
├── dicom_forwarder.py      # Aplicación principal
├── windows_service.py      # Servicio de Windows
├── install_service.bat     # Instalador automático
├── config.ini              # Configuración
├── requirements.txt        # Dependencias Python
├── README.md               # Este archivo
├── data/                   # Datos (creado automáticamente)
│   ├── failed_studies.db   # Base de datos de fallos
│   └── failed/             # Archivos DICOM para reintento
└── logs/                   # Logs (creado automáticamente)
    └── dicom_forwarder_YYYYMMDD.log
```

## Flujo de Operación

```
Equipo Médico → [C-STORE] → DICOM Forwarder → [C-STORE] → PACS
                                  ↓
                            ¿Éxito?
                           /       \
                         Sí         No
                         ↓           ↓
                      Listo    Guardar + Reintentar
                                     ↓
                              3 intentos fallidos
                                     ↓
                              Cola Manual (Web)
```

## Logs

Los logs se guardan en `logs/` con formato:

```
2026-01-26 09:30:15 | INFO     | 📥 ESTUDIO DICOM RECIBIDO
2026-01-26 09:30:15 | INFO     |   │ Origen: EQUIPO1 @ 192.168.1.50:104
2026-01-26 09:30:15 | INFO     |   │ Paciente: GARCIA LOPEZ JUAN (ID: 12345)
2026-01-26 09:30:15 | INFO     |   │ Modalidad: CR
2026-01-26 09:30:15 | INFO     |   ➜ REENVIANDO a PACS: PACSHPN@127.0.0.1:11112
2026-01-26 09:30:16 | INFO     |   ✓ PACS ACEPTÓ: Status 0x0000
```

## Solución de Problemas

### El servicio no inicia
- Verificar que Python está en el PATH
- Ejecutar `install_service.bat` como Administrador
- Revisar logs en `logs/service.log`

### Estudios no se reenvían
- Verificar configuración de DESTINATION en `config.ini`
- Verificar que el PACS destino está activo
- Revisar logs para ver el error específico

### Panel web no carga
- Verificar que el servicio está corriendo
- Verificar puerto 5080 no está en uso
- Probar con http://localhost:5080

## Requisitos

- Windows 10/11 o Windows Server
- Python 3.9+
- Acceso de Administrador (para instalar servicio)
