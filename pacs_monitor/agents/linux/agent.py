#!/usr/bin/env python3
"""
PACS Monitor - Linux Agent
Collects system metrics from CentOS/Linux servers running dcm4chee
"""
import os
import sys
import time
import socket
import logging
import subprocess
import configparser
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import psutil
import requests

# Configuration
CONFIG_PATH = Path(__file__).parent / "config.ini"
LOG_PATH = Path(__file__).parent / "logs"
LOG_PATH.mkdir(exist_ok=True)

# Logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(LOG_PATH / "agent.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class Config:
    """Load configuration from INI file"""
    def __init__(self, config_path: Path = CONFIG_PATH):
        self.config = configparser.ConfigParser()
        if config_path.exists():
            self.config.read(config_path)
        else:
            logger.warning(f"Config file not found: {config_path}")
    
    @property
    def server_url(self) -> str:
        return self.config.get('server', 'server_url', fallback='http://localhost:8000')
    
    @property
    def api_key(self) -> str:
        return self.config.get('server', 'api_key', fallback='')
    
    @property
    def interval(self) -> int:
        return self.config.getint('server', 'interval', fallback=300)
    
    @property
    def use_gateway(self) -> bool:
        return self.config.getboolean('gateway', 'use_gateway', fallback=False)
    
    @property
    def gateway_url(self) -> str:
        return self.config.get('gateway', 'gateway_url', fallback='http://localhost:8080')
    
    @property
    def critical_services(self) -> List[str]:
        services = self.config.get('monitoring', 'critical_services', fallback='dcm4chee,jboss,mysql')
        return [s.strip() for s in services.split(',') if s.strip()]
    
    @property
    def mounted_paths(self) -> List[str]:
        paths = self.config.get('monitoring', 'mounted_paths', fallback='')
        return [p.strip() for p in paths.split(',') if p.strip()]
    
    @property
    def enable_smart(self) -> bool:
        return self.config.getboolean('monitoring', 'enable_smart', fallback=True)


class MetricsCollector:
    """Collect Linux system metrics"""
    
    def __init__(self, config: Config):
        self.config = config
    
    def collect_all(self) -> dict:
        """Collect all metrics"""
        return {
            'hostname': socket.gethostname(),
            'host_type': 'linux',
            'ip_address': self._get_local_ip(),
            'timestamp': datetime.now().isoformat(),
            'system': self._collect_system(),
            'disks': self._collect_disks(),
            'smart': self._collect_smart() if self.config.enable_smart else {},
            'services': self._collect_services(),
            'network': self._collect_network()
        }
    
    def _get_local_ip(self) -> str:
        """Get local IP address"""
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except Exception:
            return "127.0.0.1"
    
    def _collect_system(self) -> dict:
        """Collect CPU, RAM, load average"""
        cpu_freq = psutil.cpu_freq()
        memory = psutil.virtual_memory()
        load = os.getloadavg()
        
        return {
            'cpu_percent': psutil.cpu_percent(interval=1),
            'cpu_percent_per_core': psutil.cpu_percent(interval=0, percpu=True),
            'cpu_count': psutil.cpu_count(),
            'cpu_freq_current': cpu_freq.current if cpu_freq else 0,
            'load_1m': load[0],
            'load_5m': load[1],
            'load_15m': load[2],
            'ram_total': memory.total,
            'ram_used': memory.used,
            'ram_available': memory.available,
            'ram_percent': memory.percent,
            'ram_cached': memory.cached,
            'ram_buffers': memory.buffers,
            'swap_total': psutil.swap_memory().total,
            'swap_used': psutil.swap_memory().used,
            'swap_percent': psutil.swap_memory().percent,
            'boot_time': datetime.fromtimestamp(psutil.boot_time()).isoformat(),
            'uptime_seconds': time.time() - psutil.boot_time()
        }
    
    def _collect_disks(self) -> dict:
        """Collect disk usage including mounted NAS paths"""
        disks = {}
        
        # Local partitions
        for partition in psutil.disk_partitions(all=False):
            try:
                usage = psutil.disk_usage(partition.mountpoint)
                disks[partition.mountpoint] = {
                    'device': partition.device,
                    'fstype': partition.fstype,
                    'total': usage.total,
                    'used': usage.used,
                    'free': usage.free,
                    'percent': usage.percent,
                    'percent_free': 100 - usage.percent
                }
            except (PermissionError, OSError) as e:
                logger.debug(f"Cannot access {partition.mountpoint}: {e}")
        
        # Additional mounted paths (NAS)
        for path in self.config.mounted_paths:
            if path not in disks and os.path.exists(path):
                try:
                    usage = psutil.disk_usage(path)
                    disks[path] = {
                        'device': 'mounted',
                        'fstype': 'nfs/cifs',
                        'total': usage.total,
                        'used': usage.used,
                        'free': usage.free,
                        'percent': usage.percent,
                        'percent_free': 100 - usage.percent
                    }
                except Exception as e:
                    logger.debug(f"Cannot access mounted path {path}: {e}")
        
        return disks
    
    def _collect_smart(self) -> dict:
        """Collect SMART data using smartctl"""
        smart_data = {}
        
        # Get list of block devices
        try:
            result = subprocess.run(
                ['lsblk', '-d', '-n', '-o', 'NAME,TYPE'],
                capture_output=True, text=True, timeout=10
            )
            
            for line in result.stdout.strip().split('\n'):
                parts = line.split()
                if len(parts) >= 2 and parts[1] == 'disk':
                    device = f"/dev/{parts[0]}"
                    smart_data[device] = self._get_smart_for_device(device)
                    
        except Exception as e:
            logger.debug(f"Cannot get block devices: {e}")
        
        return smart_data
    
    def _get_smart_for_device(self, device: str) -> dict:
        """Get SMART data for a specific device"""
        attrs = {}
        
        try:
            result = subprocess.run(
                ['smartctl', '-A', '-H', device],
                capture_output=True, text=True, timeout=30
            )
            
            output = result.stdout
            
            # Parse health status
            if 'PASSED' in output:
                attrs['Health'] = 'PASSED'
            elif 'FAILED' in output:
                attrs['Health'] = 'FAILED'
            
            # Parse critical SMART attributes
            critical_attrs = [
                'Reallocated_Sector_Ct',
                'Current_Pending_Sector',
                'Offline_Uncorrectable',
                'Temperature_Celsius',
                'Power_On_Hours',
                'Reallocated_Event_Count'
            ]
            
            for line in output.split('\n'):
                for attr in critical_attrs:
                    if attr in line:
                        parts = line.split()
                        if len(parts) >= 10:
                            # RAW_VALUE is usually last column
                            attrs[attr] = parts[-1]
                            break
            
        except subprocess.TimeoutExpired:
            logger.debug(f"SMART timeout for {device}")
        except FileNotFoundError:
            logger.debug("smartctl not installed")
        except Exception as e:
            logger.debug(f"Cannot get SMART for {device}: {e}")
        
        return attrs
    
    def _collect_services(self) -> dict:
        """Collect service status via systemctl"""
        services = {}
        
        for service in self.config.critical_services:
            try:
                result = subprocess.run(
                    ['systemctl', 'is-active', service],
                    capture_output=True, text=True, timeout=5
                )
                status = result.stdout.strip()
                services[service] = status if status else 'unknown'
            except Exception:
                # Try service command for older systems
                try:
                    result = subprocess.run(
                        ['service', service, 'status'],
                        capture_output=True, text=True, timeout=5
                    )
                    if result.returncode == 0:
                        services[service] = 'running'
                    else:
                        services[service] = 'stopped'
                except Exception:
                    services[service] = 'unknown'
        
        return services
    
    def _collect_network(self) -> dict:
        """Collect network statistics"""
        network = {}
        
        # Network I/O
        io = psutil.net_io_counters()
        network['io'] = {
            'bytes_sent': io.bytes_sent,
            'bytes_recv': io.bytes_recv,
            'packets_sent': io.packets_sent,
            'packets_recv': io.packets_recv
        }
        
        # Interfaces
        interfaces = {}
        for name, addrs in psutil.net_if_addrs().items():
            for addr in addrs:
                if addr.family == socket.AF_INET:
                    interfaces[name] = {
                        'ip': addr.address,
                        'netmask': addr.netmask
                    }
                    break
        network['interfaces'] = interfaces
        
        return network


class Agent:
    """Main agent class"""
    
    def __init__(self):
        self.config = Config()
        self.collector = MetricsCollector(self.config)
        self.running = False
    
    def send_metrics(self, metrics: dict) -> bool:
        """Send metrics to server or gateway"""
        target_url = self.config.gateway_url if self.config.use_gateway else self.config.server_url
        endpoint = f"{target_url}/api/metrics"
        
        try:
            response = requests.post(
                endpoint,
                json=metrics,
                headers={
                    'Content-Type': 'application/json',
                    'X-API-Key': self.config.api_key
                },
                timeout=30
            )
            
            if response.status_code == 200:
                logger.info(f"Metrics sent to {target_url}")
                return True
            else:
                logger.error(f"Failed: {response.status_code} - {response.text}")
                return False
                
        except requests.exceptions.RequestException as e:
            logger.error(f"Connection error: {e}")
            return False
    
    def run_once(self) -> bool:
        """Collect and send metrics once"""
        logger.info("Collecting metrics...")
        metrics = self.collector.collect_all()
        return self.send_metrics(metrics)
    
    def run(self):
        """Run continuously"""
        self.running = True
        logger.info(f"Agent started. Interval: {self.config.interval}s")
        
        while self.running:
            try:
                self.run_once()
            except Exception as e:
                logger.error(f"Error: {e}")
            
            for _ in range(self.config.interval):
                if not self.running:
                    break
                time.sleep(1)
        
        logger.info("Agent stopped")
    
    def stop(self):
        self.running = False


def main():
    if len(sys.argv) > 1:
        if sys.argv[1] == '--test':
            import json
            config = Config()
            collector = MetricsCollector(config)
            print(json.dumps(collector.collect_all(), indent=2, default=str))
            return
        
        if sys.argv[1] == '--once':
            agent = Agent()
            success = agent.run_once()
            sys.exit(0 if success else 1)
    
    agent = Agent()
    try:
        agent.run()
    except KeyboardInterrupt:
        agent.stop()


if __name__ == "__main__":
    main()
