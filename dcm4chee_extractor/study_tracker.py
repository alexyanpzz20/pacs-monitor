#!/usr/bin/env python3
"""
Study Tracker - Sistema de Seguimiento de Estudios

Base de datos SQLite local para:
- Registrar estudios enviados exitosamente
- Registrar intentos fallidos para reintento
- Evitar envío de duplicados
- Estadísticas de extracción
"""

import sqlite3
import logging
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import List, Dict, Optional

logger = logging.getLogger('DCM4CHEExtractor')


class StudyTracker:
    """Sistema de tracking de estudios enviados."""
    
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_lock = Lock()
        self._init_database()
    
    def _init_database(self):
        """Inicializa la base de datos SQLite."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            # Tabla de estudios enviados/pendientes
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS studies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    study_instance_uid TEXT UNIQUE NOT NULL,
                    study_pk INTEGER,
                    patient_id TEXT,
                    patient_name TEXT,
                    modality TEXT,
                    study_description TEXT,
                    study_date TEXT,
                    num_instances INTEGER,
                    num_instances_sent INTEGER DEFAULT 0,
                    first_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    sent_at TIMESTAMP,
                    status TEXT DEFAULT 'pending',
                    retry_count INTEGER DEFAULT 0,
                    error_message TEXT,
                    last_error_at TIMESTAMP,
                    ignored INTEGER DEFAULT 0
                )
            ''')
            
            # Tabla de logs de extracción
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS extraction_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    studies_found INTEGER DEFAULT 0,
                    studies_new INTEGER DEFAULT 0,
                    studies_sent INTEGER DEFAULT 0,
                    studies_failed INTEGER DEFAULT 0,
                    studies_skipped INTEGER DEFAULT 0,
                    duration_seconds REAL,
                    error_message TEXT
                )
            ''')
            
            # Tabla de logs detallados
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS activity_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    level TEXT DEFAULT 'INFO',
                    message TEXT,
                    study_uid TEXT,
                    details TEXT
                )
            ''')
            
            # Índices para mejorar rendimiento
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_study_uid ON studies(study_instance_uid)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_study_status ON studies(status)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_study_ignored ON studies(ignored)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON extraction_logs(timestamp)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_activity_timestamp ON activity_logs(timestamp)')
            
            conn.commit()
            conn.close()
            
            logger.info(f"[DB] Base de datos de tracking inicializada: {self.db_path}")
    
    def is_study_sent(self, study_instance_uid: str) -> bool:
        """Verifica si un estudio ya fue enviado exitosamente."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT status FROM studies 
                WHERE study_instance_uid = ? AND status = 'success'
            ''', (study_instance_uid,))
            
            result = cursor.fetchone()
            conn.close()
            
            return result is not None
    
    def is_study_ignored(self, study_instance_uid: str) -> bool:
        """Verifica si un estudio está marcado como ignorado."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT ignored FROM studies 
                WHERE study_instance_uid = ? AND ignored = 1
            ''', (study_instance_uid,))
            
            result = cursor.fetchone()
            conn.close()
            
            return result is not None
    
    def get_study_status(self, study_instance_uid: str) -> Optional[Dict]:
        """Obtiene el estado de un estudio."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT * FROM studies WHERE study_instance_uid = ?
            ''', (study_instance_uid,))
            
            result = cursor.fetchone()
            conn.close()
            
            return dict(result) if result else None
    
    def add_or_update_study(self, study: Dict, status: str = 'pending') -> int:
        """Agrega o actualiza un estudio en el tracking."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            # Verificar si ya existe
            cursor.execute('''
                SELECT id, status FROM studies WHERE study_instance_uid = ?
            ''', (study['study_instance_uid'],))
            
            existing = cursor.fetchone()
            
            if existing:
                # Actualizar solo si no está ya enviado
                if existing[1] != 'success':
                    cursor.execute('''
                        UPDATE studies SET
                            num_instances = ?,
                            status = CASE WHEN status = 'success' THEN status ELSE ? END
                        WHERE study_instance_uid = ?
                    ''', (
                        study.get('num_instances', 0),
                        status,
                        study['study_instance_uid']
                    ))
                study_id = existing[0]
            else:
                # Insertar nuevo
                cursor.execute('''
                    INSERT INTO studies (
                        study_instance_uid, study_pk, patient_id, patient_name,
                        modality, study_description, study_date, num_instances, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (
                    study['study_instance_uid'],
                    study.get('study_pk'),
                    study.get('patient_id', 'N/A'),
                    study.get('patient_name', 'N/A'),
                    study.get('modality', 'N/A'),
                    study.get('study_description', study.get('study_desc', 'N/A')),
                    str(study.get('study_datetime', '')),
                    study.get('num_instances', 0),
                    status
                ))
                study_id = cursor.lastrowid
            
            conn.commit()
            conn.close()
            
            return study_id
    
    def mark_study_sent(self, study_instance_uid: str, instances_sent: int = 0):
        """Marca un estudio como enviado exitosamente."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            cursor.execute('''
                UPDATE studies SET
                    status = 'success',
                    sent_at = CURRENT_TIMESTAMP,
                    num_instances_sent = ?,
                    error_message = NULL
                WHERE study_instance_uid = ?
            ''', (instances_sent, study_instance_uid))
            
            conn.commit()
            conn.close()
            
            logger.info(f"[OK] Estudio marcado como enviado: {study_instance_uid}")
    
    def mark_study_failed(self, study_instance_uid: str, error_message: str):
        """Marca un estudio como fallido."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            cursor.execute('''
                UPDATE studies SET
                    status = 'failed',
                    retry_count = retry_count + 1,
                    error_message = ?,
                    last_error_at = CURRENT_TIMESTAMP
                WHERE study_instance_uid = ?
            ''', (error_message, study_instance_uid))
            
            conn.commit()
            conn.close()
            
            logger.warning(f"[X] Estudio marcado como fallido: {study_instance_uid}")
    
    def mark_study_retrying(self, study_instance_uid: str):
        """Marca un estudio como en reintento."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            cursor.execute('''
                UPDATE studies SET status = 'retrying'
                WHERE study_instance_uid = ?
            ''', (study_instance_uid,))
            
            conn.commit()
            conn.close()
    
    def mark_study_ignored(self, study_instance_uid: str, ignored: bool = True):
        """Marca o desmarca un estudio como ignorado."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            cursor.execute('''
                UPDATE studies SET ignored = ?
                WHERE study_instance_uid = ?
            ''', (1 if ignored else 0, study_instance_uid))
            
            conn.commit()
            conn.close()
            
            status = "ignorado" if ignored else "des-ignorado"
            logger.info(f"Estudio {status}: {study_instance_uid}")
    
    def get_pending_studies(self) -> List[Dict]:
        """Obtiene estudios pendientes de envío."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT * FROM studies 
                WHERE status = 'pending' AND ignored = 0
                ORDER BY first_seen_at ASC
            ''')
            
            results = cursor.fetchall()
            conn.close()
            
            return [dict(row) for row in results]
    
    def get_failed_studies(self, max_retries: int = 3) -> List[Dict]:
        """Obtiene estudios fallidos que pueden reintentarse."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT * FROM studies 
                WHERE status = 'failed' 
                  AND ignored = 0 
                  AND retry_count < ?
                ORDER BY last_error_at ASC
            ''', (max_retries,))
            
            results = cursor.fetchall()
            conn.close()
            
            return [dict(row) for row in results]
    
    def get_all_studies(self, limit: int = 100, status_filter: str = None, since_date: datetime = None) -> List[Dict]:
        """Obtiene todos los estudios con filtros opcionales."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            query = "SELECT * FROM studies"
            params = []
            conditions = []
            
            if status_filter:
                conditions.append("status = ?")
                params.append(status_filter)
            
            if since_date:
                # Filtrar por fecha de envío si es status success, o fecha de creación si no
                field = 'sent_at' if status_filter == 'success' else 'first_seen_at'
                conditions.append(f"{field} >= ?")
                params.append(since_date.isoformat())
            
            if conditions:
                query += " WHERE " + " AND ".join(conditions)
            
            query += " ORDER BY first_seen_at DESC LIMIT ?"
            params.append(limit)
            
            cursor.execute(query, params)
            
            results = cursor.fetchall()
            conn.close()
            
            return [dict(row) for row in results]
    
    def get_statistics(self) -> Dict:
        """Obtiene estadísticas de tracking."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            stats = {}
            
            # Total por estado
            cursor.execute('''
                SELECT status, COUNT(*) as count 
                FROM studies 
                GROUP BY status
            ''')
            for row in cursor.fetchall():
                stats[f'status_{row[0]}'] = row[1]
            
            # Estudios de hoy
            today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            cursor.execute('''
                SELECT COUNT(*) FROM studies 
                WHERE datetime(sent_at, 'localtime') >= ? AND status = 'success'
            ''', (today.isoformat(),))
            stats['sent_today'] = cursor.fetchone()[0]
            
            # Estudios de esta semana
            week_ago = datetime.now() - timedelta(days=7)
            cursor.execute('''
                SELECT COUNT(*) FROM studies 
                WHERE datetime(sent_at, 'localtime') >= ? AND status = 'success'
            ''', (week_ago.isoformat(),))
            stats['sent_this_week'] = cursor.fetchone()[0]
            
            # Total de imágenes enviadas
            cursor.execute('''
                SELECT COALESCE(SUM(num_instances_sent), 0) FROM studies 
                WHERE status = 'success'
            ''')
            stats['total_instances_sent'] = cursor.fetchone()[0]
            
            # Estudios ignorados
            cursor.execute('SELECT COUNT(*) FROM studies WHERE ignored = 1')
            stats['ignored'] = cursor.fetchone()[0]
            
            conn.close()
            
            return stats
    
    def log_extraction(self, found: int, new: int, sent: int, failed: int, 
                       skipped: int, duration: float, error: str = None):
        """Registra un ciclo de extracción."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            cursor.execute('''
                INSERT INTO extraction_logs (
                    studies_found, studies_new, studies_sent, 
                    studies_failed, studies_skipped, duration_seconds, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (found, new, sent, failed, skipped, duration, error))
            
            conn.commit()
            conn.close()
    
    def log_activity(self, message: str, level: str = 'INFO', 
                     study_uid: str = None, details: str = None):
        """Registra una actividad en el log."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            cursor.execute('''
                INSERT INTO activity_logs (level, message, study_uid, details)
                VALUES (?, ?, ?, ?)
            ''', (level, message, study_uid, details))
            
            conn.commit()
            conn.close()
    
    def get_activity_logs(self, limit: int = 100, level_filter: str = None) -> List[Dict]:
        """Obtiene los logs de actividad."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            if level_filter:
                cursor.execute('''
                    SELECT * FROM activity_logs 
                    WHERE level = ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                ''', (level_filter, limit))
            else:
                cursor.execute('''
                    SELECT * FROM activity_logs 
                    ORDER BY timestamp DESC
                    LIMIT ?
                ''', (limit,))
            
            results = cursor.fetchall()
            conn.close()
            
            return [dict(row) for row in results]
    
    def get_extraction_logs(self, limit: int = 50) -> List[Dict]:
        """Obtiene los logs de extracción."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT * FROM extraction_logs 
                ORDER BY timestamp DESC
                LIMIT ?
            ''', (limit,))
            
            results = cursor.fetchall()
            conn.close()
            
            return [dict(row) for row in results]
    
    def cleanup_old_logs(self, retention_days: int = 30):
        """Elimina logs antiguos."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            cutoff = datetime.now() - timedelta(days=retention_days)
            
            cursor.execute('''
                DELETE FROM extraction_logs WHERE timestamp < ?
            ''', (cutoff.isoformat(),))
            deleted_extraction = cursor.rowcount
            
            cursor.execute('''
                DELETE FROM activity_logs WHERE timestamp < ?
            ''', (cutoff.isoformat(),))
            deleted_activity = cursor.rowcount
            
            conn.commit()
            conn.close()
            
            if deleted_extraction > 0 or deleted_activity > 0:
                logger.info(f"[CLEANUP] Limpieza: {deleted_extraction} logs de extracción, "
                           f"{deleted_activity} logs de actividad eliminados")
    
    def reset_failed_study(self, study_instance_uid: str):
        """Resetea un estudio fallido para reintento."""
        with self.db_lock:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()
            
            cursor.execute('''
                UPDATE studies SET
                    status = 'pending',
                    retry_count = 0,
                    error_message = NULL
                WHERE study_instance_uid = ?
            ''', (study_instance_uid,))
            
            conn.commit()
            conn.close()
            
            logger.info(f"[RESET] Estudio reseteado para reintento: {study_instance_uid}")
