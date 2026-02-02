# PACS Monitor - Synology NAS Agent

Agente de monitoreo para NAS Synology via SSH.

## Instalación

### Opción 1: Ejecutar desde otro servidor (recomendado)
El agente se conecta al NAS via SSH y recolecta métricas.

```bash
# Desde el servidor CentOS o Windows
pip install -r requirements.txt
cp config.ini.example config.ini
nano config.ini  # Configurar credenciales SSH

# Probar conexión
python agent.py --test

# Ejecutar
python agent.py
```

### Opción 2: Ejecutar en el NAS
Requiere habilitar SSH en el NAS y Python.

## Requisitos en el NAS

1. Habilitar SSH en DSM: Control Panel → Terminal & SNMP → Enable SSH
2. Usar un usuario con permisos de administrador
3. (Opcional) Configurar autenticación por clave SSH

## Métricas Recolectadas

- **Sistema**: CPU, RAM, temperatura, uptime
- **RAID**: Estado (Normal, Degraded, Crashed), % reconstrucción
- **Discos SMART**: Sectores defectuosos, temperatura, horas de uso
- **Volúmenes**: Espacio total/usado por volumen
- **Servicios**: Estado de servicios DSM activos
