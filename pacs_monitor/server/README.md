# PACS Infrastructure Monitor - Server

Sistema de monitoreo centralizado para infraestructura PACS.

## Instalación Local

```bash
cd server
pip install -r requirements.txt
python app.py
```

## Despliegue en Render.com

1. Crear cuenta en https://render.com
2. Conectar repositorio GitHub
3. Nuevo Web Service → seleccionar este repo
4. Build Command: `pip install -r requirements.txt`
5. Start Command: `uvicorn app:app --host 0.0.0.0 --port $PORT`

## Variables de Entorno

- `SECRET_KEY`: Clave secreta para JWT
- `ADMIN_PASSWORD`: Contraseña del dashboard
- `SMTP_HOST`: Servidor SMTP para alertas email
- `SMTP_USER`: Usuario SMTP
- `SMTP_PASS`: Contraseña SMTP
- `WATI_API_KEY`: API key de Wati.io (opcional)

## API Endpoints

- `POST /api/metrics` - Recibir métricas de agentes
- `GET /api/institutions` - Listar instituciones
- `GET /api/hosts/{institution}` - Hosts de una institución
- `GET /api/alerts` - Alertas activas
