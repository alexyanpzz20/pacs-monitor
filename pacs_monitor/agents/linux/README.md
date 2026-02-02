# PACS Monitor - Linux Agent

Agente de monitoreo para servidores Linux/CentOS con dcm4chee.

## Instalación

```bash
# Instalar dependencias
pip3 install -r requirements.txt

# Copiar y configurar
cp config.ini.example config.ini
nano config.ini  # Editar con tus datos

# Probar
python3 agent.py --test

# Ejecutar
python3 agent.py
```

## Instalación como Servicio Systemd

```bash
# Copiar el servicio
sudo cp pacs-monitor-agent.service /etc/systemd/system/

# Editar la ruta del agente si es necesario
sudo nano /etc/systemd/system/pacs-monitor-agent.service

# Habilitar y arrancar
sudo systemctl daemon-reload
sudo systemctl enable pacs-monitor-agent
sudo systemctl start pacs-monitor-agent

# Ver logs
sudo journalctl -u pacs-monitor-agent -f
```

## Requisitos para SMART

```bash
# Instalar smartmontools
sudo yum install smartmontools  # CentOS/RHEL
sudo apt install smartmontools  # Debian/Ubuntu

# El agente debe ejecutarse como root para leer SMART
```

## Métricas Recolectadas

- CPU, RAM, Swap, Load Average
- Discos: espacio, SMART (sectores defectuosos, temperatura)
- Servicios: dcm4chee, jboss, mysql/postgresql
- Carpetas montadas (NAS)
