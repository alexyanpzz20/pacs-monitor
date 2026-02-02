# TOTALMEDIC - Datos de Infraestructura

## Red PACS (172.22.8.x)

| Equipo | IP | Credenciales |
|--------|-----|--------------|
| Windows Gateway | 172.22.8.72 | Administrador |
| NAS Synology | 172.22.8.73 | Administrador / Serquip.2005! |
| CentOS (dcm4chee) | 172.22.8.71 | root / 172.22.8.71 |

## Configuración

- El Windows tiene doble NIC: Red PACS (172.22.8.72) y Red Internet (192.168.3.11)
- El Gateway escuchará en 172.22.8.72:8080
- Los demas equipos (CentOS, NAS) enviarán a esa IP

## Orden de Instalación

1. Desplegar en Render.com (ver abajo)
2. Crear institución "Totalmedic" y obtener API_KEY
3. Instalar Gateway en Windows 172.22.8.72
4. Instalar Agente en CentOS 172.22.8.71
5. Configurar monitoreo NAS desde CentOS
