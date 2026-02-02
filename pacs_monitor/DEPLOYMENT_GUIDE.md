# Guía de Despliegue - PACS Monitor

## 📋 Información a Recopilar

### Por Cada Institución

| Dato | Descripción | Ejemplo |
|------|-------------|---------|
| **Nombre institución** | Identificador único | "Hospital San José" |
| **IP Gateway Windows** | Único PC con internet | 192.168.1.100 |
| **IP Servidor CentOS** | Donde corre dcm4chee | 192.168.1.50 |
| **IP NAS Synology** | Para monitoreo SMART/RAID | 192.168.1.30 |
| **Usuario SSH NAS** | Con permisos admin | admin |
| **Contraseña SSH NAS** | Para conectar via SSH | ******** |

### Credenciales del NAS Synology

1. Entrar al DSM (interfaz web del NAS)
2. Panel de Control → Terminal & SNMP → Habilitar SSH
3. Usar el usuario `admin` o crear uno con permisos de administrador
4. Guardar: IP, usuario y contraseña

### Servicios a Monitorear

**Linux (CentOS con dcm4chee):**
- `dcm4chee` - Servidor PACS
- `jboss` - Servidor de aplicaciones
- `mysql` o `postgresql` - Base de datos

**Windows:**
- `DicomForwarder` - Tu servicio DICOM
- `DCM4CHEEExtractor` - Tu extractor
- Otros servicios críticos

---

## ☁️ Configuración en Render.com

### 1. Crear Cuenta
- Ir a https://render.com
- Crear cuenta gratuita (puede usar GitHub)

### 2. Subir Código a GitHub
```bash
# En tu PC
cd c:\Users\SUPORT\Documents\RadiAntDB
git init
git add pacs_monitor/
git commit -m "PACS Monitor"
git remote add origin https://github.com/TU_USUARIO/pacs-monitor.git
git push -u origin main
```

### 3. Crear Web Service
1. Dashboard Render → **New** → **Web Service**
2. Conectar tu repositorio GitHub
3. Configurar:
   - **Name**: `pacs-monitor`
   - **Root Directory**: `pacs_monitor/server`
   - **Runtime**: Python 3
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn app:app --host 0.0.0.0 --port $PORT`
   - **Instance Type**: Free

### 4. Variables de Entorno (Environment)

| Variable | Valor | Descripción |
|----------|-------|-------------|
| `SECRET_KEY` | `tu_clave_muy_larga_y_secreta_123` | Para JWT (mínimo 32 caracteres) |
| `ADMIN_PASSWORD` | `TuContraseñaSegura` | Password del dashboard |

**Opcionales (para alertas por email):**

| Variable | Valor |
|----------|-------|
| `SMTP_HOST` | `smtp.gmail.com` |
| `SMTP_PORT` | `587` |
| `SMTP_USER` | `tu_email@gmail.com` |
| `SMTP_PASS` | `tu_app_password` |
| `ALERT_RECIPIENTS` | `admin@hospital.com,it@hospital.com` |

> **Nota Gmail**: Necesitas crear una "App Password" en tu cuenta Google:
> Configuración → Seguridad → Verificación en 2 pasos → Contraseñas de aplicación

**Opcionales (para alertas WhatsApp via Wati.io):**

| Variable | Valor |
|----------|-------|
| `WATI_API_URL` | `https://live-server-XXXX.wati.io` |
| `WATI_API_KEY` | `tu_api_key_de_wati` |
| `WATI_PHONE` | `573001234567` |

### 5. Desplegar
- Click en **Create Web Service**
- Esperar ~5 minutos a que compile
- Obtendrás URL como: `https://pacs-monitor.onrender.com`

### 6. Primer Acceso
1. Abrir `https://tu-app.onrender.com`
2. Login con tu `ADMIN_PASSWORD`
3. Ir a **Instituciones** → **Nueva Institución**
4. **GUARDAR LA API KEY** que se genera (solo se muestra una vez!)

---

## 🖥️ Instalación en Windows (Gateway)

El PC con internet ejecuta el Gateway que recibe métricas de los demás.

```batch
cd pacs_monitor\agents\windows
install.bat TU_API_KEY https://tu-app.onrender.com GATEWAY
```

Esto:
1. Instala el agente
2. Crea `run_agent.bat` - Envía métricas de ESTE PC
3. Crea `run_gateway.bat` - Recibe métricas de otros PCs

**Ejecutar ambos** (o instalar como servicio):
```batch
start run_gateway.bat
start run_agent.bat
```

---

## 🐧 Instalación en Linux (CentOS)

```bash
# Copiar carpeta agents/linux al servidor
scp -r agents/linux root@192.168.1.50:/opt/pacs-monitor-agent

# En el servidor
ssh root@192.168.1.50
cd /opt/pacs-monitor-agent
chmod +x install.sh
./install.sh TU_API_KEY 192.168.1.100
```

Donde `192.168.1.100` es la IP del Windows con el Gateway.

---

## 📦 Instalación Monitoreo NAS

Desde el servidor CentOS (o cualquier Linux en la LAN):

```bash
# Instalar agente Synology
pip3 install paramiko requests

# Editar configuración
nano /opt/pacs-monitor-agent/synology/config.ini
```

Configurar:
```ini
[ssh]
nas_host = 192.168.1.30
nas_user = admin
nas_password = tu_password_nas
nas_name = NAS-Hospital

[gateway]
gateway_url = http://192.168.1.100:8080

[server]  
api_key = TU_API_KEY
```

Ejecutar:
```bash
python3 agent.py
```

---

## ✅ Verificación

1. **Dashboard**: Ver que aparecen los hosts en Overview
2. **Logs Gateway**: `logs/gateway.log` en Windows
3. **Logs Agente**: `journalctl -u pacs-monitor-agent -f` en Linux

---

## 🔧 Troubleshooting

| Problema | Solución |
|----------|----------|
| "Connection refused" al gateway | Verificar que `run_gateway.bat` está corriendo |
| "Invalid API key" | Regenerar API key en dashboard |
| No aparecen hosts | Verificar firewall permite puerto 8080 |
| SMART vacío | Ejecutar agente como root/administrador |
