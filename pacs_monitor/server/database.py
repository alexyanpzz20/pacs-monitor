"""
PACS Infrastructure Monitor - Database Models
SQLite database for storing metrics, institutions, and alerts
"""
import sqlite3
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, List, Dict, Any
from contextlib import contextmanager

DB_PATH = Path(__file__).parent / "data" / "monitor.db"


def get_db_path() -> Path:
    """Get database path, creating directory if needed"""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return DB_PATH


@contextmanager
def get_connection():
    """Context manager for database connections"""
    conn = sqlite3.connect(get_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    """Initialize database tables"""
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # Institutions table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS institutions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                api_key TEXT UNIQUE NOT NULL,
                location TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                active INTEGER DEFAULT 1
            )
        ''')
        
        # Hosts table (servers, NAS, Windows machines)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS hosts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                institution_id INTEGER NOT NULL,
                hostname TEXT NOT NULL,
                host_type TEXT NOT NULL,
                ip_address TEXT,
                last_seen TIMESTAMP,
                status TEXT DEFAULT 'unknown',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (institution_id) REFERENCES institutions(id),
                UNIQUE(institution_id, hostname)
            )
        ''')
        
        # Metrics table (time-series data)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                host_id INTEGER NOT NULL,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                metric_type TEXT NOT NULL,
                metric_data TEXT NOT NULL,
                FOREIGN KEY (host_id) REFERENCES hosts(id)
            )
        ''')
        
        # Alerts table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                host_id INTEGER NOT NULL,
                alert_type TEXT NOT NULL,
                severity TEXT NOT NULL,
                message TEXT NOT NULL,
                details TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                resolved_at TIMESTAMP,
                notified_email INTEGER DEFAULT 0,
                notified_whatsapp INTEGER DEFAULT 0,
                FOREIGN KEY (host_id) REFERENCES hosts(id)
            )
        ''')
        
        # Create indexes for faster queries
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_metrics_host_time ON metrics(host_id, timestamp)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_alerts_host ON alerts(host_id, resolved_at)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_hosts_institution ON hosts(institution_id)')


# Institution operations
def create_institution(name: str, api_key: str, location: str = None) -> int:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'INSERT INTO institutions (name, api_key, location) VALUES (?, ?, ?)',
            (name, api_key, location)
        )
        return cursor.lastrowid


def get_institution_by_api_key(api_key: str) -> Optional[Dict]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM institutions WHERE api_key = ? AND active = 1', (api_key,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_all_institutions() -> List[Dict]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM institutions WHERE active = 1 ORDER BY name')
        return [dict(row) for row in cursor.fetchall()]


# Host operations
def upsert_host(institution_id: int, hostname: str, host_type: str, ip_address: str = None) -> int:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO hosts (institution_id, hostname, host_type, ip_address, last_seen, status)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, 'online')
            ON CONFLICT(institution_id, hostname) DO UPDATE SET
                host_type = excluded.host_type,
                ip_address = COALESCE(excluded.ip_address, hosts.ip_address),
                last_seen = CURRENT_TIMESTAMP,
                status = 'online'
        ''', (institution_id, hostname, host_type, ip_address))
        
        cursor.execute(
            'SELECT id FROM hosts WHERE institution_id = ? AND hostname = ?',
            (institution_id, hostname)
        )
        return cursor.fetchone()[0]


def get_hosts_by_institution(institution_id: int) -> List[Dict]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'SELECT * FROM hosts WHERE institution_id = ? ORDER BY hostname',
            (institution_id,)
        )
        return [dict(row) for row in cursor.fetchall()]


def get_all_hosts_with_status() -> List[Dict]:
    """Get all hosts with their institution info and status"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT h.*, i.name as institution_name, i.location as institution_location
            FROM hosts h
            JOIN institutions i ON h.institution_id = i.id
            WHERE i.active = 1
            ORDER BY i.name, h.hostname
        ''')
        return [dict(row) for row in cursor.fetchall()]


def update_offline_hosts(timeout_minutes: int = 10):
    """Mark hosts as offline if they haven't reported recently"""
    with get_connection() as conn:
        cursor = conn.cursor()
        threshold = datetime.now() - timedelta(minutes=timeout_minutes)
        cursor.execute('''
            UPDATE hosts 
            SET status = 'offline' 
            WHERE last_seen < ? AND status = 'online'
        ''', (threshold,))
        return cursor.rowcount


# Metrics operations
def save_metrics(host_id: int, metric_type: str, metric_data: Dict):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'INSERT INTO metrics (host_id, metric_type, metric_data) VALUES (?, ?, ?)',
            (host_id, metric_type, json.dumps(metric_data))
        )


def get_latest_metrics(host_id: int) -> Dict[str, Any]:
    """Get the most recent metrics for each type for a host"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT metric_type, metric_data, timestamp
            FROM metrics m1
            WHERE host_id = ? AND timestamp = (
                SELECT MAX(timestamp) FROM metrics m2 
                WHERE m2.host_id = m1.host_id AND m2.metric_type = m1.metric_type
            )
        ''', (host_id,))
        
        result = {}
        for row in cursor.fetchall():
            result[row['metric_type']] = {
                'data': json.loads(row['metric_data']),
                'timestamp': row['timestamp']
            }
        return result


def get_metrics_history(host_id: int, metric_type: str, hours: int = 24) -> List[Dict]:
    """Get historical metrics for charting"""
    with get_connection() as conn:
        cursor = conn.cursor()
        threshold = datetime.now() - timedelta(hours=hours)
        cursor.execute('''
            SELECT metric_data, timestamp
            FROM metrics
            WHERE host_id = ? AND metric_type = ? AND timestamp > ?
            ORDER BY timestamp
        ''', (host_id, metric_type, threshold))
        
        return [
            {'data': json.loads(row['metric_data']), 'timestamp': row['timestamp']}
            for row in cursor.fetchall()
        ]


def cleanup_old_metrics(days: int = 7):
    """Delete metrics older than specified days"""
    with get_connection() as conn:
        cursor = conn.cursor()
        threshold = datetime.now() - timedelta(days=days)
        cursor.execute('DELETE FROM metrics WHERE timestamp < ?', (threshold,))
        return cursor.rowcount


# Alert operations
def create_alert(host_id: int, alert_type: str, severity: str, message: str, details: Dict = None) -> int:
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # Check if similar unresolved alert exists
        cursor.execute('''
            SELECT id FROM alerts 
            WHERE host_id = ? AND alert_type = ? AND resolved_at IS NULL
        ''', (host_id, alert_type))
        existing = cursor.fetchone()
        
        if existing:
            return existing[0]  # Don't create duplicate
        
        cursor.execute('''
            INSERT INTO alerts (host_id, alert_type, severity, message, details)
            VALUES (?, ?, ?, ?, ?)
        ''', (host_id, alert_type, severity, message, json.dumps(details) if details else None))
        return cursor.lastrowid


def get_active_alerts() -> List[Dict]:
    """Get all unresolved alerts with host and institution info"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT a.*, h.hostname, h.host_type, i.name as institution_name
            FROM alerts a
            JOIN hosts h ON a.host_id = h.id
            JOIN institutions i ON h.institution_id = i.id
            WHERE a.resolved_at IS NULL
            ORDER BY 
                CASE a.severity WHEN 'critical' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END,
                a.created_at DESC
        ''')
        return [dict(row) for row in cursor.fetchall()]


def resolve_alert(alert_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'UPDATE alerts SET resolved_at = CURRENT_TIMESTAMP WHERE id = ?',
            (alert_id,)
        )


def mark_alert_notified(alert_id: int, channel: str):
    """Mark alert as notified via email or whatsapp"""
    with get_connection() as conn:
        cursor = conn.cursor()
        if channel == 'email':
            cursor.execute('UPDATE alerts SET notified_email = 1 WHERE id = ?', (alert_id,))
        elif channel == 'whatsapp':
            cursor.execute('UPDATE alerts SET notified_whatsapp = 1 WHERE id = ?', (alert_id,))


def get_pending_notifications(channel: str) -> List[Dict]:
    """Get alerts that need to be notified"""
    with get_connection() as conn:
        cursor = conn.cursor()
        if channel == 'email':
            cursor.execute('''
                SELECT a.*, h.hostname, i.name as institution_name
                FROM alerts a
                JOIN hosts h ON a.host_id = h.id
                JOIN institutions i ON h.institution_id = i.id
                WHERE a.resolved_at IS NULL AND a.notified_email = 0
            ''')
        elif channel == 'whatsapp':
            cursor.execute('''
                SELECT a.*, h.hostname, i.name as institution_name
                FROM alerts a
                JOIN hosts h ON a.host_id = h.id
                JOIN institutions i ON h.institution_id = i.id
                WHERE a.resolved_at IS NULL AND a.notified_whatsapp = 0 AND a.severity = 'critical'
            ''')
        return [dict(row) for row in cursor.fetchall()]


# Dashboard summary
def get_dashboard_summary() -> Dict:
    """Get summary statistics for the dashboard"""
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # Count institutions
        cursor.execute('SELECT COUNT(*) FROM institutions WHERE active = 1')
        total_institutions = cursor.fetchone()[0]
        
        # Count hosts by status
        cursor.execute('''
            SELECT status, COUNT(*) as count 
            FROM hosts h
            JOIN institutions i ON h.institution_id = i.id
            WHERE i.active = 1
            GROUP BY status
        ''')
        host_status = {row['status']: row['count'] for row in cursor.fetchall()}
        
        # Count active alerts by severity
        cursor.execute('''
            SELECT severity, COUNT(*) as count 
            FROM alerts 
            WHERE resolved_at IS NULL 
            GROUP BY severity
        ''')
        alert_counts = {row['severity']: row['count'] for row in cursor.fetchall()}
        
        return {
            'total_institutions': total_institutions,
            'hosts': {
                'online': host_status.get('online', 0),
                'offline': host_status.get('offline', 0),
                'unknown': host_status.get('unknown', 0)
            },
            'alerts': {
                'critical': alert_counts.get('critical', 0),
                'warning': alert_counts.get('warning', 0)
            }
        }
