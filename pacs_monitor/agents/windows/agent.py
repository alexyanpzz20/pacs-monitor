"""
PACS Monitor - Windows Agent
Collects system metrics and sends to the central server
"""
import os
import sys
import time
import socket
import logging
import configparser
from datetime import datetime
from pathlib import Path

import psutil
import requests

# Try to import Windows-specific modules
try:
    import wmi
    WMI_AVAILABLE = True
except ImportError:
    WMI_AVAILABLE = False
    print("Warning: WMI not available. Some metrics will be limited.")

try:
    import win32serviceutil
    import win32service
    import win32event
    import servicemanager
    SERVICE_AVAILABLE = True
except ImportError:
    SERVICE_AVAILABLE = False

# Configuration
CONFIG_PATH = Path(__file__).parent / "config.ini"
LOG_PATH = Path(__file__).parent / "logs"
LOG_PATH.mkdir(exist_ok=True)

# Logging setup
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
    def critical_services(self) -> list:
        services = self.config.get('monitoring', 'critical_services', fallback='')
        return [s.strip() for s in services.split(',') if s.strip()]
    
    @property
    def top_processes(self) -> int:
        return self.config.getint('monitoring', 'top_processes', fallback=20)
    
    @property
    def enable_smart(self) -> bool:
        return self.config.getboolean('monitoring', 'enable_smart', fallback=True)


class MetricsCollector:
    """Collect system metrics like Task Manager"""
    
    def __init__(self, config: Config):
        self.config = config
        self.wmi_client = wmi.WMI() if WMI_AVAILABLE else None
    
    def collect_all(self) -> dict:
        """Collect all metrics"""
        return {
            'hostname': socket.gethostname(),
            'host_type': 'windows',
            'ip_address': self._get_local_ip(),
            'timestamp': datetime.now().isoformat(),
            'system': self._collect_system(),
            'disks': self._collect_disks(),
            'smart': self._collect_smart() if self.config.enable_smart else {},
            'services': self._collect_services(),
            'processes': self._collect_processes(),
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
        """Collect CPU, RAM, and system info"""
        cpu_freq = psutil.cpu_freq()
        memory = psutil.virtual_memory()
        
        return {
            'cpu_percent': psutil.cpu_percent(interval=1),
            'cpu_percent_per_core': psutil.cpu_percent(interval=0, percpu=True),
            'cpu_count': psutil.cpu_count(),
            'cpu_freq_current': cpu_freq.current if cpu_freq else 0,
            'cpu_freq_max': cpu_freq.max if cpu_freq else 0,
            'ram_total': memory.total,
            'ram_used': memory.used,
            'ram_available': memory.available,
            'ram_percent': memory.percent,
            'ram_cached': getattr(memory, 'cached', 0),
            'swap_total': psutil.swap_memory().total,
            'swap_used': psutil.swap_memory().used,
            'swap_percent': psutil.swap_memory().percent,
            'boot_time': datetime.fromtimestamp(psutil.boot_time()).isoformat(),
            'uptime_seconds': time.time() - psutil.boot_time()
        }
    
    def _collect_disks(self) -> dict:
        """Collect disk usage per partition"""
        disks = {}
        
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
        
        # Disk I/O stats
        try:
            io_counters = psutil.disk_io_counters()
            if io_counters:
                disks['_io'] = {
                    'read_bytes': io_counters.read_bytes,
                    'write_bytes': io_counters.write_bytes,
                    'read_count': io_counters.read_count,
                    'write_count': io_counters.write_count
                }
        except Exception as e:
            logger.debug(f"Cannot get disk I/O: {e}")
        
        return disks
    
    def _collect_smart(self) -> dict:
        """Collect SMART data via WMI"""
        if not self.wmi_client:
            return {}
        
        smart_data = {}
        
        try:
            # Try to get disk health via WMI
            for disk in self.wmi_client.Win32_DiskDrive():
                disk_id = disk.Model or disk.DeviceID
                smart_data[disk_id] = {
                    'Model': disk.Model,
                    'Size_GB': int(disk.Size or 0) // (1024**3),
                    'Status': disk.Status,
                    'MediaType': disk.MediaType
                }
            
            # Try MSStorageDriver for more details
            try:
                for disk in self.wmi_client.query("SELECT * FROM MSStorageDriver_FailurePredictStatus"):
                    if hasattr(disk, 'InstanceName'):
                        disk_id = disk.InstanceName.split('_')[0] if disk.InstanceName else 'Unknown'
                        if disk_id not in smart_data:
                            smart_data[disk_id] = {}
                        smart_data[disk_id]['PredictFailure'] = disk.PredictFailure
            except Exception:
                pass
            
        except Exception as e:
            logger.debug(f"Cannot get SMART data: {e}")
        
        return smart_data
    
    def _collect_services(self) -> dict:
        """Collect Windows services status"""
        services = {}
        
        if not self.wmi_client:
            return services
        
        try:
            # Get all services if no specific ones configured
            if self.config.critical_services:
                service_filter = self.config.critical_services
            else:
                service_filter = None
            
            for service in self.wmi_client.Win32_Service():
                service_name = service.Name
                
                # Filter if configured
                if service_filter and service_name not in service_filter:
                    # Check if name contains any of the filter terms
                    if not any(f.lower() in service_name.lower() for f in service_filter):
                        continue
                
                services[service_name] = service.State
        
        except Exception as e:
            logger.debug(f"Cannot get services: {e}")
        
        # Limit to critical services if too many
        if len(services) > 50 and self.config.critical_services:
            # Keep only matching services
            filtered = {}
            for name, state in services.items():
                if any(f.lower() in name.lower() for f in self.config.critical_services):
                    filtered[name] = state
            services = filtered
        
        return services
    
    def _collect_processes(self) -> list:
        """Collect top processes by CPU/RAM"""
        processes = []
        
        for proc in psutil.process_iter(['pid', 'name', 'cpu_percent', 'memory_percent', 'memory_info']):
            try:
                info = proc.info
                processes.append({
                    'pid': info['pid'],
                    'name': info['name'],
                    'cpu_percent': info['cpu_percent'] or 0,
                    'memory_percent': info['memory_percent'] or 0,
                    'memory_mb': (info['memory_info'].rss if info['memory_info'] else 0) / (1024 * 1024)
                })
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        
        # Sort by CPU usage and take top N
        processes.sort(key=lambda x: x['cpu_percent'], reverse=True)
        return processes[:self.config.top_processes]
    
    def _collect_network(self) -> dict:
        """Collect network statistics"""
        network = {}
        
        # Network I/O
        io = psutil.net_io_counters()
        network['io'] = {
            'bytes_sent': io.bytes_sent,
            'bytes_recv': io.bytes_recv,
            'packets_sent': io.packets_sent,
            'packets_recv': io.packets_recv,
            'errin': io.errin,
            'errout': io.errout
        }
        
        # Network interfaces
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
        
        # Interface stats
        stats = psutil.net_if_stats()
        for name, stat in stats.items():
            if name in interfaces:
                interfaces[name]['isup'] = stat.isup
                interfaces[name]['speed'] = stat.speed
        
        return network


class Agent:
    """Main agent that collects and sends metrics"""
    
    def __init__(self):
        self.config = Config()
        self.collector = MetricsCollector(self.config)
        self.running = False
    
    def send_metrics(self, metrics: dict) -> bool:
        """Send metrics to server or gateway"""
        target_url = self.config.gateway_url if self.config.use_gateway else self.config.server_url
        endpoint = f"{target_url}/api/metrics"
        
        try:
            headers = {
                'Content-Type': 'application/json',
                'X-API-Key': self.config.api_key
            }
            
            response = requests.post(
                endpoint,
                json=metrics,
                headers=headers,
                timeout=30
            )
            
            if response.status_code == 200:
                logger.info(f"Metrics sent successfully to {target_url}")
                return True
            else:
                logger.error(f"Failed to send metrics: {response.status_code} - {response.text}")
                return False
                
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to send metrics: {e}")
            return False
    
    def run_once(self):
        """Collect and send metrics once"""
        logger.info("Collecting metrics...")
        metrics = self.collector.collect_all()
        return self.send_metrics(metrics)
    
    def run(self):
        """Run the agent continuously"""
        self.running = True
        logger.info(f"Agent started. Interval: {self.config.interval}s")
        
        while self.running:
            try:
                self.run_once()
            except Exception as e:
                logger.error(f"Error in collection cycle: {e}")
            
            # Sleep in intervals to allow graceful shutdown
            for _ in range(self.config.interval):
                if not self.running:
                    break
                time.sleep(1)
        
        logger.info("Agent stopped")
    
    def stop(self):
        """Stop the agent"""
        self.running = False


# Windows Service wrapper
if SERVICE_AVAILABLE:
    class AgentService(win32serviceutil.ServiceFramework):
        _svc_name_ = "PACSMonitorAgent"
        _svc_display_name_ = "PACS Monitor Agent"
        _svc_description_ = "Sends system metrics to PACS Monitor server"
        
        def __init__(self, args):
            win32serviceutil.ServiceFramework.__init__(self, args)
            self.stop_event = win32event.CreateEvent(None, 0, 0, None)
            self.agent = Agent()
        
        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            win32event.SetEvent(self.stop_event)
            self.agent.stop()
        
        def SvcDoRun(self):
            servicemanager.LogMsg(
                servicemanager.EVENTLOG_INFORMATION_TYPE,
                servicemanager.PYS_SERVICE_STARTED,
                (self._svc_name_, '')
            )
            self.agent.run()


def main():
    """Main entry point"""
    if len(sys.argv) > 1:
        if sys.argv[1] == '--test':
            # Test mode: collect and print metrics
            config = Config()
            collector = MetricsCollector(config)
            import json
            print(json.dumps(collector.collect_all(), indent=2, default=str))
            return
        
        if sys.argv[1] == '--once':
            # Run once
            agent = Agent()
            success = agent.run_once()
            sys.exit(0 if success else 1)
        
        if SERVICE_AVAILABLE and sys.argv[1] in ['install', 'remove', 'start', 'stop', 'restart']:
            # Service commands
            win32serviceutil.HandleCommandLine(AgentService)
            return
    
    # Default: run continuously
    agent = Agent()
    try:
        agent.run()
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
        agent.stop()


if __name__ == "__main__":
    main()
