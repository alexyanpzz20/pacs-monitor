"""
PACS Infrastructure Monitor - FastAPI Application
Main server that receives metrics from agents and serves the dashboard
"""
import os
import secrets
import logging
from datetime import datetime, timedelta
from typing import Optional, Dict, List, Any
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Depends, Request, Query
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from jose import jwt, JWTError

import database as db
from alerts import (
    process_pending_alerts,
    check_disk_smart_alerts,
    check_raid_alerts,
    check_disk_space_alerts,
    check_service_alerts
)

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Configuration
SECRET_KEY = os.getenv('SECRET_KEY', secrets.token_hex(32))
ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD', 'admin123')  # Change in production!
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24

# Security
security = HTTPBearer(auto_error=False)

# Scheduler for background tasks
scheduler = AsyncIOScheduler()


# Pydantic models
class MetricsPayload(BaseModel):
    """Metrics data sent by agents"""
    hostname: str
    host_type: str = Field(description="Type: 'linux', 'windows', 'synology'")
    ip_address: Optional[str] = None
    timestamp: Optional[str] = None
    system: Optional[Dict] = None  # CPU, RAM, uptime
    disks: Optional[Dict] = None   # Disk space per mount/drive
    smart: Optional[Dict] = None   # SMART data per disk
    raid: Optional[Dict] = None    # RAID status
    services: Optional[Dict] = None  # Service states
    processes: Optional[List[Dict]] = None  # Top processes
    network: Optional[Dict] = None  # Network stats


class GatewayPayload(BaseModel):
    """Metrics from multiple hosts via gateway"""
    hosts: List[MetricsPayload]


class LoginRequest(BaseModel):
    password: str


class InstitutionCreate(BaseModel):
    name: str
    location: Optional[str] = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


# Lifespan management
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("Starting PACS Monitor Server...")
    db.init_db()
    
    # Start background scheduler
    scheduler.add_job(check_offline_hosts, 'interval', minutes=5)
    scheduler.add_job(process_pending_alerts, 'interval', minutes=1)
    scheduler.add_job(cleanup_old_data, 'interval', hours=24)
    scheduler.start()
    
    logger.info("Server started successfully")
    yield
    
    # Shutdown
    scheduler.shutdown()
    logger.info("Server stopped")


app = FastAPI(
    title="PACS Infrastructure Monitor",
    description="Centralized monitoring for PACS infrastructure",
    version="1.0.0",
    lifespan=lifespan
)

# CORS for dashboard
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve static files (dashboard)
static_path = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(static_path):
    app.mount("/static", StaticFiles(directory=static_path), name="static")


# Background tasks
async def check_offline_hosts():
    """Mark hosts as offline if they haven't reported"""
    count = db.update_offline_hosts(timeout_minutes=10)
    if count > 0:
        logger.warning(f"Marked {count} host(s) as offline")
        
        # Create alerts for newly offline hosts
        hosts = db.get_all_hosts_with_status()
        for host in hosts:
            if host['status'] == 'offline':
                # Check if there's already an alert
                db.create_alert(
                    host_id=host['id'],
                    alert_type='host_offline',
                    severity='critical' if host['host_type'] == 'synology' else 'warning',
                    message=f"Host not reporting for >10 minutes",
                    details={'last_seen': host['last_seen']}
                )


async def cleanup_old_data():
    """Cleanup old metrics and resolved alerts"""
    deleted = db.cleanup_old_metrics(days=7)
    logger.info(f"Cleaned up {deleted} old metric records")


# Authentication helpers
def create_access_token(data: dict) -> str:
    expire = datetime.utcnow() + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    to_encode = data.copy()
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def verify_token(token: str) -> Optional[Dict]:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except JWTError:
        return None


async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not credentials:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    payload = verify_token(credentials.credentials)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid token")
    
    return payload


def verify_api_key(request: Request) -> Dict:
    """Verify API key from header for agent authentication"""
    api_key = request.headers.get('X-API-Key')
    if not api_key:
        raise HTTPException(status_code=401, detail="Missing API key")
    
    institution = db.get_institution_by_api_key(api_key)
    if not institution:
        raise HTTPException(status_code=401, detail="Invalid API key")
    
    return institution


# API Routes

@app.get("/", response_class=HTMLResponse)
async def root():
    """Serve dashboard or redirect"""
    index_path = os.path.join(static_path, "index.html")
    if os.path.exists(index_path):
        with open(index_path, 'r', encoding='utf-8') as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h1>PACS Monitor API</h1><p>Dashboard not found. Visit /docs for API docs.</p>")


@app.get("/health")
async def health_check():
    """Health check endpoint for uptime monitoring"""
    return {"status": "ok", "timestamp": datetime.now().isoformat()}


@app.post("/api/auth/login", response_model=TokenResponse)
async def login(request: LoginRequest):
    """Login to get dashboard access token"""
    if request.password != ADMIN_PASSWORD:
        raise HTTPException(status_code=401, detail="Invalid password")
    
    token = create_access_token({"sub": "admin", "role": "admin"})
    return TokenResponse(access_token=token)


# Agent endpoints (use API key auth)

@app.post("/api/metrics")
async def receive_metrics(payload: MetricsPayload, request: Request):
    """Receive metrics from a single agent"""
    institution = verify_api_key(request)
    
    # Upsert host
    host_id = db.upsert_host(
        institution_id=institution['id'],
        hostname=payload.hostname,
        host_type=payload.host_type,
        ip_address=payload.ip_address
    )
    
    # Save metrics
    if payload.system:
        db.save_metrics(host_id, 'system', payload.system)
    
    if payload.disks:
        db.save_metrics(host_id, 'disks', payload.disks)
        # Check alerts
        alert = check_disk_space_alerts(host_id, payload.disks)
        if alert:
            db.create_alert(host_id, **alert)
    
    if payload.smart:
        db.save_metrics(host_id, 'smart', payload.smart)
        # Check alerts
        alert = check_disk_smart_alerts(host_id, payload.smart)
        if alert:
            db.create_alert(host_id, **alert)
    
    if payload.raid:
        db.save_metrics(host_id, 'raid', payload.raid)
        # Check alerts
        alert = check_raid_alerts(host_id, payload.raid)
        if alert:
            db.create_alert(host_id, **alert)
    
    if payload.services:
        db.save_metrics(host_id, 'services', payload.services)
        # Check alerts
        alert = check_service_alerts(host_id, payload.services)
        if alert:
            db.create_alert(host_id, **alert)
    
    if payload.processes:
        db.save_metrics(host_id, 'processes', {'top': payload.processes[:20]})
    
    if payload.network:
        db.save_metrics(host_id, 'network', payload.network)
    
    logger.info(f"Received metrics from {payload.hostname} ({institution['name']})")
    return {"status": "ok", "host_id": host_id}


@app.post("/api/gateway")
async def receive_gateway_metrics(payload: GatewayPayload, request: Request):
    """Receive metrics from gateway (multiple hosts)"""
    institution = verify_api_key(request)
    
    results = []
    for host_payload in payload.hosts:
        # Reuse the single metrics handler logic
        host_id = db.upsert_host(
            institution_id=institution['id'],
            hostname=host_payload.hostname,
            host_type=host_payload.host_type,
            ip_address=host_payload.ip_address
        )
        
        if host_payload.system:
            db.save_metrics(host_id, 'system', host_payload.system)
        if host_payload.disks:
            db.save_metrics(host_id, 'disks', host_payload.disks)
        if host_payload.smart:
            db.save_metrics(host_id, 'smart', host_payload.smart)
        if host_payload.raid:
            db.save_metrics(host_id, 'raid', host_payload.raid)
        if host_payload.services:
            db.save_metrics(host_id, 'services', host_payload.services)
        
        results.append({"hostname": host_payload.hostname, "host_id": host_id})
    
    logger.info(f"Received gateway metrics for {len(results)} hosts from {institution['name']}")
    return {"status": "ok", "hosts": results}


# Dashboard endpoints (use JWT auth)

@app.get("/api/dashboard/summary")
async def get_summary(user: Dict = Depends(get_current_user)):
    """Get dashboard summary statistics"""
    return db.get_dashboard_summary()


@app.get("/api/institutions")
async def list_institutions(user: Dict = Depends(get_current_user)):
    """List all institutions with their host counts"""
    institutions = db.get_all_institutions()
    
    result = []
    for inst in institutions:
        hosts = db.get_hosts_by_institution(inst['id'])
        online = sum(1 for h in hosts if h['status'] == 'online')
        
        result.append({
            **inst,
            'host_count': len(hosts),
            'hosts_online': online,
            'hosts_offline': len(hosts) - online
        })
    
    return result


@app.post("/api/institutions")
async def create_institution(data: InstitutionCreate, user: Dict = Depends(get_current_user)):
    """Create a new institution and generate API key"""
    api_key = secrets.token_urlsafe(32)
    
    try:
        inst_id = db.create_institution(data.name, api_key, data.location)
        return {
            "id": inst_id,
            "name": data.name,
            "api_key": api_key,
            "message": "Save this API key - it won't be shown again!"
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error creating institution: {e}")


@app.get("/api/institutions/{institution_id}/hosts")
async def get_hosts(institution_id: int, user: Dict = Depends(get_current_user)):
    """Get all hosts for an institution with their latest metrics"""
    hosts = db.get_hosts_by_institution(institution_id)
    
    result = []
    for host in hosts:
        metrics = db.get_latest_metrics(host['id'])
        result.append({
            **host,
            'metrics': metrics
        })
    
    return result


@app.get("/api/hosts/{host_id}/metrics")
async def get_host_metrics(
    host_id: int,
    metric_type: Optional[str] = None,
    hours: int = Query(default=24, ge=1, le=168),
    user: Dict = Depends(get_current_user)
):
    """Get metrics for a specific host"""
    if metric_type:
        return db.get_metrics_history(host_id, metric_type, hours)
    else:
        return db.get_latest_metrics(host_id)


@app.get("/api/alerts")
async def get_alerts(user: Dict = Depends(get_current_user)):
    """Get all active alerts"""
    return db.get_active_alerts()


@app.post("/api/alerts/{alert_id}/resolve")
async def resolve_alert(alert_id: int, user: Dict = Depends(get_current_user)):
    """Resolve an alert"""
    db.resolve_alert(alert_id)
    return {"status": "resolved"}


# Run with uvicorn
if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
