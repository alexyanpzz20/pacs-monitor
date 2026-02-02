# PACS Monitor - Windows Agent

Agente de monitoreo para máquinas Windows.

## Instalación

1. Instalar Python 3.8+
2. Instalar dependencias:
   ```bash
   pip install -r requirements.txt
   ```
3. Configurar `config.ini` con la API key de tu institución
4. Ejecutar:
   ```bash
   python agent.py
   ```

## Instalación como Servicio Windows

```bash
python agent.py install
python agent.py start
```

## Modo Gateway

Si este equipo es el único con acceso a internet en la institución:

```bash
python gateway.py
```

El gateway escucha en el puerto 8080 y reenvía las métricas de otros agentes al servidor central.

## Configuración

Editar `config.ini`:
- `server_url`: URL del servidor central
- `api_key`: Clave API de la institución
- `interval`: Intervalo de envío en segundos (default: 300)
- `gateway_mode`: Activar modo gateway (true/false)
- `gateway_url`: URL del gateway local (si no hay internet directo)
