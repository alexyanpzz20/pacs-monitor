"""
PACS Monitor - Windows Gateway
Receives metrics from local agents and forwards to central server
Used when only one machine in the network has internet access
"""
import os
import json
import logging
import configparser
import threading
import queue
from datetime import datetime
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler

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
        logging.FileHandler(LOG_PATH / "gateway.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class Config:
    """Load configuration"""
    def __init__(self):
        self.config = configparser.ConfigParser()
        if CONFIG_PATH.exists():
            self.config.read(CONFIG_PATH)
    
    @property
    def server_url(self) -> str:
        return self.config.get('server', 'server_url', fallback='http://localhost:8000')
    
    @property
    def api_key(self) -> str:
        return self.config.get('server', 'api_key', fallback='')
    
    @property
    def gateway_port(self) -> int:
        return self.config.getint('gateway', 'gateway_port', fallback=8080)


config = Config()
metrics_queue = queue.Queue()


class GatewayHandler(BaseHTTPRequestHandler):
    """HTTP handler for receiving metrics from local agents"""
    
    def log_message(self, format, *args):
        logger.debug(f"{self.address_string()} - {format % args}")
    
    def do_POST(self):
        if self.path == '/api/metrics':
            self._handle_metrics()
        else:
            self.send_error(404, "Not Found")
    
    def do_GET(self):
        if self.path == '/health':
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({
                'status': 'ok',
                'queue_size': metrics_queue.qsize()
            }).encode())
        else:
            self.send_error(404, "Not Found")
    
    def _handle_metrics(self):
        try:
            content_length = int(self.headers['Content-Length'])
            body = self.rfile.read(content_length)
            metrics = json.loads(body)
            
            # Add to queue for forwarding
            metrics_queue.put(metrics)
            
            logger.info(f"Received metrics from {metrics.get('hostname', 'unknown')}")
            
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'status': 'queued'}).encode())
            
        except Exception as e:
            logger.error(f"Error handling metrics: {e}")
            self.send_error(500, str(e))


def forward_metrics():
    """Forward queued metrics to central server"""
    while True:
        try:
            # Collect all pending metrics (batch them)
            batch = []
            while not metrics_queue.empty() and len(batch) < 50:
                try:
                    batch.append(metrics_queue.get_nowait())
                except queue.Empty:
                    break
            
            if not batch:
                # Wait for new metrics
                try:
                    item = metrics_queue.get(timeout=30)
                    batch.append(item)
                except queue.Empty:
                    continue
            
            # Send batch to server
            if len(batch) == 1:
                # Single metric - use /api/metrics
                endpoint = f"{config.server_url}/api/metrics"
                payload = batch[0]
            else:
                # Multiple metrics - use /api/gateway
                endpoint = f"{config.server_url}/api/gateway"
                payload = {'hosts': batch}
            
            response = requests.post(
                endpoint,
                json=payload,
                headers={
                    'Content-Type': 'application/json',
                    'X-API-Key': config.api_key
                },
                timeout=60
            )
            
            if response.status_code == 200:
                logger.info(f"Forwarded {len(batch)} metric(s) to server")
            else:
                logger.error(f"Failed to forward: {response.status_code}")
                # Re-queue failed metrics
                for item in batch:
                    metrics_queue.put(item)
                    
        except requests.exceptions.RequestException as e:
            logger.error(f"Connection error: {e}")
            # Wait before retry
            import time
            time.sleep(30)
        except Exception as e:
            logger.error(f"Error in forwarding: {e}")


def main():
    """Start the gateway server"""
    logger.info(f"Starting gateway on port {config.gateway_port}")
    logger.info(f"Forwarding to: {config.server_url}")
    
    # Start forwarding thread
    forward_thread = threading.Thread(target=forward_metrics, daemon=True)
    forward_thread.start()
    
    # Start HTTP server
    server = HTTPServer(('0.0.0.0', config.gateway_port), GatewayHandler)
    
    try:
        logger.info("Gateway is running. Press Ctrl+C to stop.")
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down...")
        server.shutdown()


if __name__ == "__main__":
    main()
