#!/usr/bin/env python3
"""
PACS Monitor - Synology NAS Agent
Connects via SSH to collect detailed NAS metrics including SMART and RAID
"""
import os
import sys
import time
import re
import logging
import configparser
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import paramiko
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
    """Load configuration"""
    def __init__(self, config_path: Path = CONFIG_PATH):
        self.config = configparser.ConfigParser()
        if config_path.exists():
            self.config.read(config_path)
    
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
    def nas_host(self) -> str:
        return self.config.get('ssh', 'nas_host', fallback='')
    
    @property
    def nas_port(self) -> int:
        return self.config.getint('ssh', 'nas_port', fallback=22)
    
    @property
    def nas_user(self) -> str:
        return self.config.get('ssh', 'nas_user', fallback='admin')
    
    @property
    def nas_password(self) -> str:
        return self.config.get('ssh', 'nas_password', fallback='')
    
    @property
    def ssh_key_path(self) -> str:
        return self.config.get('ssh', 'ssh_key_path', fallback='')
    
    @property
    def nas_name(self) -> str:
        return self.config.get('ssh', 'nas_name', fallback='Synology-NAS')


class SSHConnection:
    """Manage SSH connection to NAS"""
    
    def __init__(self, config: Config):
        self.config = config
        self.client = None
    
    def connect(self) -> bool:
        """Establish SSH connection"""
        try:
            self.client = paramiko.SSHClient()
            self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            
            connect_args = {
                'hostname': self.config.nas_host,
                'port': self.config.nas_port,
                'username': self.config.nas_user,
                'timeout': 30
            }
            
            if self.config.ssh_key_path and os.path.exists(self.config.ssh_key_path):
                connect_args['key_filename'] = self.config.ssh_key_path
            elif self.config.nas_password:
                connect_args['password'] = self.config.nas_password
            else:
                logger.error("No password or SSH key configured")
                return False
            
            self.client.connect(**connect_args)
            logger.debug(f"SSH connected to {self.config.nas_host}")
            return True
            
        except Exception as e:
            logger.error(f"SSH connection failed: {e}")
            return False
    
    def execute(self, command: str, sudo: bool = False) -> Tuple[str, str]:
        """Execute command and return stdout, stderr"""
        if not self.client:
            if not self.connect():
                return '', 'Not connected'
        
        try:
            if sudo:
                command = f"sudo {command}"
            
            stdin, stdout, stderr = self.client.exec_command(command, timeout=60)
            return stdout.read().decode('utf-8', errors='ignore'), stderr.read().decode('utf-8', errors='ignore')
            
        except Exception as e:
            logger.error(f"Command failed: {e}")
            return '', str(e)
    
    def close(self):
        if self.client:
            self.client.close()
            self.client = None


class SynologyCollector:
    """Collect Synology NAS metrics via SSH"""
    
    def __init__(self, config: Config):
        self.config = config
        self.ssh = SSHConnection(config)
    
    def collect_all(self) -> dict:
        """Collect all NAS metrics"""
        try:
            if not self.ssh.connect():
                return {
                    'hostname': self.config.nas_name,
                    'host_type': 'synology',
                    'ip_address': self.config.nas_host,
                    'error': 'SSH connection failed'
                }
            
            metrics = {
                'hostname': self.config.nas_name,
                'host_type': 'synology',
                'ip_address': self.config.nas_host,
                'timestamp': datetime.now().isoformat(),
                'system': self._collect_system(),
                'disks': self._collect_volumes(),
                'smart': self._collect_smart(),
                'raid': self._collect_raid(),
                'services': self._collect_services()
            }
            
            return metrics
            
        finally:
            self.ssh.close()
    
    def _collect_system(self) -> dict:
        """Collect CPU, RAM, temperature"""
        system = {}
        
        # CPU usage
        stdout, _ = self.ssh.execute("top -bn1 | grep 'Cpu(s)' | head -1")
        if stdout:
            match = re.search(r'(\d+\.?\d*)%?\s*id', stdout)
            if match:
                idle = float(match.group(1))
                system['cpu_percent'] = round(100 - idle, 1)
        
        # Memory
        stdout, _ = self.ssh.execute("free -b | grep Mem")
        if stdout:
            parts = stdout.split()
            if len(parts) >= 4:
                system['ram_total'] = int(parts[1])
                system['ram_used'] = int(parts[2])
                system['ram_available'] = int(parts[3]) if len(parts) > 3 else int(parts[1]) - int(parts[2])
                system['ram_percent'] = round((system['ram_used'] / system['ram_total']) * 100, 1)
        
        # Uptime
        stdout, _ = self.ssh.execute("cat /proc/uptime")
        if stdout:
            parts = stdout.split()
            if parts:
                system['uptime_seconds'] = float(parts[0])
        
        # System temperature
        stdout, _ = self.ssh.execute("cat /proc/sys/kernel/syno_cpu_temperature 2>/dev/null || echo ''")
        if stdout.strip():
            try:
                system['temperature'] = int(stdout.strip())
            except ValueError:
                pass
        
        return system
    
    def _collect_volumes(self) -> dict:
        """Collect volume space usage"""
        volumes = {}
        
        stdout, _ = self.ssh.execute("df -B1 | grep '/volume'")
        for line in stdout.strip().split('\n'):
            if not line:
                continue
            
            parts = line.split()
            if len(parts) >= 6:
                mount = parts[5]
                volumes[mount] = {
                    'device': parts[0],
                    'total': int(parts[1]),
                    'used': int(parts[2]),
                    'free': int(parts[3]),
                    'percent': int(parts[4].rstrip('%')),
                    'percent_free': 100 - int(parts[4].rstrip('%'))
                }
        
        return volumes
    
    def _collect_smart(self) -> dict:
        """Collect SMART data for all disks"""
        smart_data = {}
        
        # Get list of disks
        stdout, _ = self.ssh.execute("ls /dev/sd? 2>/dev/null | head -20")
        disks = [d.strip() for d in stdout.strip().split('\n') if d.strip()]
        
        for disk in disks:
            disk_name = os.path.basename(disk)
            smart_data[disk_name] = self._get_smart_for_disk(disk)
        
        return smart_data
    
    def _get_smart_for_disk(self, device: str) -> dict:
        """Get SMART attributes for a disk"""
        attrs = {}
        
        # Run smartctl
        stdout, _ = self.ssh.execute(f"smartctl -A -H {device}", sudo=True)
        
        # Parse health status
        if 'PASSED' in stdout:
            attrs['Health'] = 'PASSED'
        elif 'FAILED' in stdout:
            attrs['Health'] = 'FAILED'
        
        # Critical SMART attributes to extract
        critical = {
            'Reallocated_Sector_Ct': None,
            'Current_Pending_Sector': None,
            'Offline_Uncorrectable': None,
            'Temperature_Celsius': None,
            'Power_On_Hours': None,
            'Reallocated_Event_Count': None
        }
        
        for line in stdout.split('\n'):
            for attr in critical.keys():
                if attr in line:
                    parts = line.split()
                    if len(parts) >= 10:
                        # RAW_VALUE is the last column
                        attrs[attr] = parts[-1]
                    break
        
        # Get model
        stdout_info, _ = self.ssh.execute(f"smartctl -i {device}", sudo=True)
        for line in stdout_info.split('\n'):
            if 'Device Model' in line or 'Model Family' in line:
                parts = line.split(':', 1)
                if len(parts) == 2:
                    attrs['Model'] = parts[1].strip()
                    break
        
        return attrs
    
    def _collect_raid(self) -> dict:
        """Collect RAID/Storage Pool status"""
        raid = {}
        
        # Method 1: mdstat (software RAID)
        stdout, _ = self.ssh.execute("cat /proc/mdstat")
        if stdout and 'md' in stdout:
            raid['raw_mdstat'] = stdout[:500]  # Limit size
            
            # Parse status
            if '[UU' in stdout or '[U]' in stdout:
                raid['status'] = 'Normal'
            elif '_' in stdout:
                raid['status'] = 'Degraded'
            else:
                raid['status'] = 'Unknown'
            
            # Check for rebuild progress
            if 'recovery' in stdout.lower() or 'resync' in stdout.lower():
                raid['status'] = 'Rebuilding'
                match = re.search(r'(\d+\.?\d*)%', stdout)
                if match:
                    raid['rebuild_percent'] = float(match.group(1))
        
        # Method 2: Synology RAID utility (if available)
        stdout, _ = self.ssh.execute("synostgpool --info 2>/dev/null || echo ''")
        if stdout.strip():
            raid['syno_info'] = stdout[:500]
        
        return raid
    
    def _collect_services(self) -> dict:
        """Collect DSM services status"""
        services = {}
        
        # Common Synology services
        service_list = [
            'sshd',
            'smbd',
            'nginx',
            'synoschedtask',
            'synoindexd',
            'synorelayd'
        ]
        
        for service in service_list:
            stdout, _ = self.ssh.execute(f"pgrep -x {service} > /dev/null && echo running || echo stopped")
            services[service] = stdout.strip() if stdout.strip() else 'unknown'
        
        return services


class Agent:
    """Main agent class"""
    
    def __init__(self):
        self.config = Config()
        self.collector = SynologyCollector(self.config)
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
                logger.error(f"Failed: {response.status_code}")
                return False
                
        except requests.exceptions.RequestException as e:
            logger.error(f"Connection error: {e}")
            return False
    
    def run_once(self) -> bool:
        """Collect and send metrics once"""
        logger.info(f"Collecting metrics from {self.config.nas_host}...")
        metrics = self.collector.collect_all()
        return self.send_metrics(metrics)
    
    def run(self):
        """Run continuously"""
        self.running = True
        logger.info(f"Agent started for NAS: {self.config.nas_name}")
        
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
            collector = SynologyCollector(config)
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
