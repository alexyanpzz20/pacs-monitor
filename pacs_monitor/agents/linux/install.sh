#!/bin/bash
# ============================================================
# PACS Monitor - Linux Agent Installer
# Para CentOS 7 con dcm4chee
# ============================================================

set -e

echo "=========================================="
echo "   PACS Monitor - Linux Agent Installer  "
echo "=========================================="
echo ""

# Colores
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

# Directorio de instalación
INSTALL_DIR="/opt/pacs-monitor-agent"

# Verificar que se ejecuta como root
if [ "$EUID" -ne 0 ]; then
    echo -e "${RED}Error: Este script debe ejecutarse como root${NC}"
    echo "Usa: sudo bash $0"
    exit 1
fi

# Parámetros requeridos
if [ -z "$1" ] || [ -z "$2" ]; then
    echo -e "${YELLOW}Uso: sudo bash install.sh <API_KEY> <GATEWAY_IP>${NC}"
    echo ""
    echo "Ejemplo:"
    echo "  sudo bash install.sh abc123xyz 192.168.1.100"
    echo ""
    echo "Donde:"
    echo "  API_KEY    = Clave API de la institución (del dashboard)"
    echo "  GATEWAY_IP = IP del equipo Windows con internet"
    exit 1
fi

API_KEY=$1
GATEWAY_IP=$2
GATEWAY_URL="http://${GATEWAY_IP}:8080"

echo -e "${GREEN}Configuración:${NC}"
echo "  API Key: ${API_KEY:0:8}..."
echo "  Gateway: ${GATEWAY_URL}"
echo ""

# Instalar dependencias
echo -e "${YELLOW}[1/5] Instalando dependencias...${NC}"
yum install -y python3 python3-pip smartmontools > /dev/null 2>&1 || {
    apt-get update > /dev/null 2>&1
    apt-get install -y python3 python3-pip smartmontools > /dev/null 2>&1
}

# Crear directorio
echo -e "${YELLOW}[2/5] Creando directorio de instalación...${NC}"
mkdir -p ${INSTALL_DIR}
mkdir -p ${INSTALL_DIR}/logs

# Crear el agente
echo -e "${YELLOW}[3/5] Instalando agente...${NC}"
cat > ${INSTALL_DIR}/requirements.txt << 'EOF'
psutil>=5.9.0
requests>=2.28.0
EOF

pip3 install -r ${INSTALL_DIR}/requirements.txt -q

# Copiar agente (aquí pegarías el contenido de agent.py o lo copias manualmente)
cat > ${INSTALL_DIR}/agent.py << 'AGENT_EOF'
#!/usr/bin/env python3
"""PACS Monitor - Linux Agent"""
import os, sys, time, socket, logging, subprocess, configparser
from datetime import datetime
from pathlib import Path
import psutil, requests

CONFIG_PATH = Path(__file__).parent / "config.ini"
LOG_PATH = Path(__file__).parent / "logs"
LOG_PATH.mkdir(exist_ok=True)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[logging.FileHandler(LOG_PATH / "agent.log"), logging.StreamHandler()])
logger = logging.getLogger(__name__)

class Config:
    def __init__(self):
        self.config = configparser.ConfigParser()
        if CONFIG_PATH.exists(): self.config.read(CONFIG_PATH)
    
    @property
    def api_key(self): return self.config.get('server', 'api_key', fallback='')
    @property
    def interval(self): return self.config.getint('server', 'interval', fallback=300)
    @property
    def gateway_url(self): return self.config.get('gateway', 'gateway_url', fallback='http://localhost:8080')
    @property
    def critical_services(self):
        s = self.config.get('monitoring', 'critical_services', fallback='dcm4chee,jboss,mysql')
        return [x.strip() for x in s.split(',') if x.strip()]
    @property
    def mounted_paths(self):
        p = self.config.get('monitoring', 'mounted_paths', fallback='')
        return [x.strip() for x in p.split(',') if x.strip()]

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except: return "127.0.0.1"

def collect_system():
    cpu_freq = psutil.cpu_freq()
    mem = psutil.virtual_memory()
    load = os.getloadavg()
    return {
        'cpu_percent': psutil.cpu_percent(interval=1),
        'cpu_count': psutil.cpu_count(),
        'load_1m': load[0], 'load_5m': load[1], 'load_15m': load[2],
        'ram_total': mem.total, 'ram_used': mem.used, 'ram_percent': mem.percent,
        'swap_percent': psutil.swap_memory().percent,
        'uptime_seconds': time.time() - psutil.boot_time()
    }

def collect_disks(mounted_paths):
    disks = {}
    for p in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(p.mountpoint)
            disks[p.mountpoint] = {'device': p.device, 'total': u.total, 'used': u.used, 
                                   'percent': u.percent, 'percent_free': 100 - u.percent}
        except: pass
    for path in mounted_paths:
        if path not in disks and os.path.exists(path):
            try:
                u = psutil.disk_usage(path)
                disks[path] = {'device': 'nfs', 'total': u.total, 'used': u.used,
                               'percent': u.percent, 'percent_free': 100 - u.percent}
            except: pass
    return disks

def collect_smart():
    smart = {}
    try:
        r = subprocess.run(['lsblk', '-d', '-n', '-o', 'NAME,TYPE'], capture_output=True, text=True, timeout=10)
        for line in r.stdout.strip().split('\n'):
            parts = line.split()
            if len(parts) >= 2 and parts[1] == 'disk':
                dev = f"/dev/{parts[0]}"
                attrs = {}
                sr = subprocess.run(['smartctl', '-A', '-H', dev], capture_output=True, text=True, timeout=30)
                if 'PASSED' in sr.stdout: attrs['Health'] = 'PASSED'
                elif 'FAILED' in sr.stdout: attrs['Health'] = 'FAILED'
                for attr in ['Reallocated_Sector_Ct', 'Current_Pending_Sector', 'Temperature_Celsius', 'Power_On_Hours']:
                    for line in sr.stdout.split('\n'):
                        if attr in line:
                            attrs[attr] = line.split()[-1]
                            break
                smart[dev] = attrs
    except: pass
    return smart

def collect_services(services):
    result = {}
    for svc in services:
        try:
            r = subprocess.run(['systemctl', 'is-active', svc], capture_output=True, text=True, timeout=5)
            result[svc] = r.stdout.strip() or 'unknown'
        except:
            result[svc] = 'unknown'
    return result

def main():
    config = Config()
    logger.info(f"Agent started. Gateway: {config.gateway_url}")
    
    while True:
        try:
            metrics = {
                'hostname': socket.gethostname(),
                'host_type': 'linux',
                'ip_address': get_local_ip(),
                'timestamp': datetime.now().isoformat(),
                'system': collect_system(),
                'disks': collect_disks(config.mounted_paths),
                'smart': collect_smart(),
                'services': collect_services(config.critical_services)
            }
            
            r = requests.post(f"{config.gateway_url}/api/metrics", json=metrics,
                              headers={'X-API-Key': config.api_key}, timeout=30)
            if r.status_code == 200:
                logger.info("Metrics sent successfully")
            else:
                logger.error(f"Failed: {r.status_code}")
        except Exception as e:
            logger.error(f"Error: {e}")
        
        time.sleep(config.interval)

if __name__ == "__main__":
    main()
AGENT_EOF

# Crear configuración
echo -e "${YELLOW}[4/5] Creando configuración...${NC}"
cat > ${INSTALL_DIR}/config.ini << EOF
[server]
api_key = ${API_KEY}
interval = 300

[gateway]
gateway_url = ${GATEWAY_URL}

[monitoring]
# Servicios a monitorear
critical_services = dcm4chee,jboss,mysql,postgresql

# Carpetas montadas del NAS (separadas por coma)
mounted_paths = /mnt/nas,/mnt/estudios
EOF

# Crear servicio systemd
echo -e "${YELLOW}[5/5] Instalando servicio systemd...${NC}"
cat > /etc/systemd/system/pacs-monitor-agent.service << EOF
[Unit]
Description=PACS Monitor Agent
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=${INSTALL_DIR}
ExecStart=/usr/bin/python3 ${INSTALL_DIR}/agent.py
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable pacs-monitor-agent
systemctl start pacs-monitor-agent

echo ""
echo -e "${GREEN}=========================================="
echo "   ✓ Instalación completada!"
echo "==========================================${NC}"
echo ""
echo "El agente está corriendo como servicio."
echo ""
echo "Comandos útiles:"
echo "  Ver estado:  systemctl status pacs-monitor-agent"
echo "  Ver logs:    journalctl -u pacs-monitor-agent -f"
echo "  Reiniciar:   systemctl restart pacs-monitor-agent"
echo "  Detener:     systemctl stop pacs-monitor-agent"
echo ""
echo "Configuración: ${INSTALL_DIR}/config.ini"
echo ""
