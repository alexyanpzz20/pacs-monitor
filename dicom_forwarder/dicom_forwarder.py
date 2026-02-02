#!/usr/bin/env python3
"""
DICOM Forwarding Node - Nodo de Reenvío DICOM
Aplicación portátil que:
1. Recibe estudios DICOM (SCP)
2. Reenvía a otro nodo PACS (SCU)
3. Implementa reintentos automáticos
4. Permite reenvío manual de estudios fallidos
5. Limpia automáticamente estudios mayores a 5 días
Versión: 1.0.0
"""
import os
import sys
import logging
import argparse
import configparser
import traceback
import time
import threading
import sqlite3
import json
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock, Thread
from queue import Queue, Empty
from pydicom import dcmread
from pydicom.dataset import Dataset
from pydicom.uid import (
    ExplicitVRLittleEndian,
    ImplicitVRLittleEndian,
    ExplicitVRBigEndian,
)
from pynetdicom import AE, evt, StoragePresentationContexts, ALL_TRANSFER_SYNTAXES
from pynetdicom.sop_class import Verification
# Directorio base de la aplicación (donde está este script)
APP_DIR = Path(__file__).parent.absolute()
# Configuración global
config = None
logger = None
stats_lock = Lock()
db_lock = Lock()
retry_queue = Queue()
stats = {
    'received': 0,
    'accepted': 0,
    'forwarded_success': 0,
    'forwarded_failed': 0,
    'retried_success': 0,
    'retried_failed': 0,
}
def get_app_path(relative_path: str) -> Path:
    """Obtiene ruta absoluta relativa al directorio de la aplicación."""
    return APP_DIR / relative_path
def init_database():
    """Inicializa la base de datos SQLite para estudios fallidos e historial."""
    db_path = get_app_path('data/failed_studies.db')
    db_path.parent.mkdir(parents=True, exist_ok=True)
    
    conn = sqlite3.connect(str(db_path))
    cursor = conn.cursor()
    
    # Tabla de estudios fallidos (para reintentos)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS failed_studies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            study_instance_uid TEXT NOT NULL,
            series_instance_uid TEXT,
            sop_instance_uid TEXT NOT NULL UNIQUE,
            patient_id TEXT,
            patient_name TEXT,
            modality TEXT,
            study_description TEXT,
            file_path TEXT NOT NULL,
            error_message TEXT,
            error_details TEXT,
            retry_count INTEGER DEFAULT 0,
            max_retries INTEGER DEFAULT 3,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_retry_at TIMESTAMP,
            resolved_at TIMESTAMP
        )
    ''')
    
    # Tabla de historial de todos los estudios
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS study_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sop_instance_uid TEXT NOT NULL,
            patient_id TEXT,
            patient_name TEXT,
            modality TEXT,
            study_description TEXT,
            source_ae TEXT,
            source_ip TEXT,
            status TEXT NOT NULL,
            error_message TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_status ON failed_studies(status)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_created_at ON failed_studies(created_at)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_history_created ON study_history(created_at)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_history_status ON study_history(status)
    ''')
    
    conn.commit()
    conn.close()
    
    logger.info(f"📁 Base de datos inicializada: {db_path}")
def add_failed_study(ds: Dataset, file_path: str, error_message: str, error_details: str = None):
    """Registra un estudio fallido en la base de datos."""
    db_path = get_app_path('data/failed_studies.db')
    
    with db_lock:
        try:
            conn = sqlite3.connect(str(db_path))
            cursor = conn.cursor()
            
            max_retries = config.getint('RETRY', 'max_retries', fallback=3)
            
            cursor.execute('''
                INSERT OR REPLACE INTO failed_studies 
                (study_instance_uid, series_instance_uid, sop_instance_uid, 
                 patient_id, patient_name, modality, study_description,
                 file_path, error_message, error_details, max_retries, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
            ''', (
                getattr(ds, 'StudyInstanceUID', 'UNKNOWN'),
                getattr(ds, 'SeriesInstanceUID', None),
                getattr(ds, 'SOPInstanceUID', 'UNKNOWN'),
                getattr(ds, 'PatientID', 'N/A'),
                str(getattr(ds, 'PatientName', 'N/A')),
                getattr(ds, 'Modality', 'N/A'),
                getattr(ds, 'StudyDescription', 'N/A'),
                str(file_path),
                error_message,
                error_details,
                max_retries
            ))
            
            conn.commit()
            conn.close()
            
            logger.info(f"  📝 Estudio registrado para reintento: {getattr(ds, 'PatientID', 'N/A')}")
            
        except Exception as e:
            logger.error(f"Error al registrar estudio fallido: {e}")
def add_to_history(ds: Dataset, source_ae: str, source_ip: str, status: str, error_message: str = None):
    """Registra un estudio en el historial (éxitos y fallos)."""
    db_path = get_app_path('data/failed_studies.db')
    
    with db_lock:
        try:
            conn = sqlite3.connect(str(db_path))
            cursor = conn.cursor()
            
            cursor.execute('''
                INSERT INTO study_history 
                (sop_instance_uid, patient_id, patient_name, modality, study_description,
                 source_ae, source_ip, status, error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                getattr(ds, 'SOPInstanceUID', 'UNKNOWN'),
                getattr(ds, 'PatientID', 'N/A'),
                str(getattr(ds, 'PatientName', 'N/A')),
                getattr(ds, 'Modality', 'N/A'),
                getattr(ds, 'StudyDescription', 'N/A'),
                source_ae,
                source_ip,
                status,
                error_message
            ))
            
            conn.commit()
            conn.close()
            
        except Exception as e:
            logger.error(f"Error al registrar historial: {e}")
def get_history(limit: int = 100, status_filter: str = None):
    """Obtiene el historial de estudios."""
    db_path = get_app_path('data/failed_studies.db')
    
    with db_lock:
        try:
            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            if status_filter:
                cursor.execute('''
                    SELECT * FROM study_history 
                    WHERE status = ?
                    ORDER BY created_at DESC LIMIT ?
                ''', (status_filter, limit))
            else:
                cursor.execute('''
                    SELECT * FROM study_history 
                    ORDER BY created_at DESC LIMIT ?
                ''', (limit,))
            
            rows = cursor.fetchall()
            conn.close()
            
            return [dict(row) for row in rows]
            
        except Exception as e:
            logger.error(f"Error al obtener historial: {e}")
            return []
def get_pending_retries():
    """Obtiene estudios pendientes de reintento automático."""
    db_path = get_app_path('data/failed_studies.db')
    
    with db_lock:
        try:
            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT * FROM failed_studies 
                WHERE status = 'pending' AND retry_count < max_retries
                ORDER BY created_at ASC
            ''')
            
            rows = cursor.fetchall()
            conn.close()
            
            return [dict(row) for row in rows]
            
        except Exception as e:
            logger.error(f"Error al obtener estudios pendientes: {e}")
            return []
def get_manual_queue():
    """Obtiene estudios que requieren reenvío manual."""
    db_path = get_app_path('data/failed_studies.db')
    
    with db_lock:
        try:
            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT * FROM failed_studies 
                WHERE status = 'manual_required' OR (status = 'pending' AND retry_count >= max_retries)
                ORDER BY created_at DESC
            ''')
            
            rows = cursor.fetchall()
            conn.close()
            
            return [dict(row) for row in rows]
            
        except Exception as e:
            logger.error(f"Error al obtener cola manual: {e}")
            return []
def update_study_status(sop_instance_uid: str, status: str, error_message: str = None):
    """Actualiza el estado de un estudio."""
    db_path = get_app_path('data/failed_studies.db')
    
    with db_lock:
        try:
            conn = sqlite3.connect(str(db_path))
            cursor = conn.cursor()
            
            if status == 'success':
                cursor.execute('''
                    UPDATE failed_studies 
                    SET status = ?, resolved_at = CURRENT_TIMESTAMP
                    WHERE sop_instance_uid = ?
                ''', (status, sop_instance_uid))
            else:
                cursor.execute('''
                    UPDATE failed_studies 
                    SET status = ?, retry_count = retry_count + 1, 
                        last_retry_at = CURRENT_TIMESTAMP, error_message = ?
                    WHERE sop_instance_uid = ?
                ''', (status, error_message, sop_instance_uid))
            
            conn.commit()
            conn.close()
            
        except Exception as e:
            logger.error(f"Error al actualizar estado: {e}")
def mark_as_manual_required(sop_instance_uid: str):
    """Marca un estudio como requiriendo reenvío manual."""
    update_study_status(sop_instance_uid, 'manual_required')
def delete_study_record(study_id: int):
    """Elimina un registro de estudio fallido."""
    db_path = get_app_path('data/failed_studies.db')
    
    with db_lock:
        try:
            conn = sqlite3.connect(str(db_path))
            cursor = conn.cursor()
            
            # Obtener file_path antes de eliminar
            cursor.execute('SELECT file_path FROM failed_studies WHERE id = ?', (study_id,))
            row = cursor.fetchone()
            
            if row:
                file_path = row[0]
                # Eliminar archivo si existe
                if os.path.exists(file_path):
                    os.remove(file_path)
                    logger.info(f"🗑️ Archivo eliminado: {file_path}")
            
            cursor.execute('DELETE FROM failed_studies WHERE id = ?', (study_id,))
            conn.commit()
            conn.close()
            
            logger.info(f"🗑️ Registro eliminado: ID {study_id}")
            
        except Exception as e:
            logger.error(f"Error al eliminar registro: {e}")
def load_config():
    """Carga la configuración desde el archivo INI."""
    global config
    
    config_path = get_app_path('config.ini')
    
    if not config_path.exists():
        # Crear configuración por defecto
        create_default_config(config_path)
    
    config = configparser.ConfigParser()
    config.read(str(config_path))
    
    return config
def create_default_config(config_path: Path):
    """Crea archivo de configuración por defecto."""
    default_config = """[PROXY]
# Configuración del servidor SCP (este nodo)
ae_title = DICOM_FWD
port = 11115
[DESTINATION]
# Configuración del destino PACS
ae_title = PACS
host = 127.0.0.1
port = 11112
[STORAGE]
# Días para mantener archivos antes de borrarlos
retention_days = 5
# Habilitar limpieza automática
auto_cleanup = true
[RETRY]
# Habilitar reintentos automáticos
enabled = true
# Número máximo de reintentos automáticos
max_retries = 3
# Segundos entre reintentos (se multiplica por intento)
retry_delay_seconds = 60
# Multiplicador de backoff exponencial
retry_backoff_multiplier = 2
[WEB_MANAGER]
# Interfaz web para reenvío manual
enabled = true
port = 5080
host = 127.0.0.1
[LOGGING]
# Nivel: DEBUG, INFO, WARNING, ERROR
log_level = INFO
# Rotación de logs (días)
log_retention_days = 30
"""
    
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(default_config)
    print(f"📝 Configuración creada: {config_path}")
def setup_logging():
    """Configura el sistema de logging."""
    global logger
    
    log_dir = get_app_path('logs')
    log_dir.mkdir(parents=True, exist_ok=True)
    
    log_file = log_dir / f"dicom_forwarder_{datetime.now().strftime('%Y%m%d')}.log"
    log_level = config.get('LOGGING', 'log_level', fallback='INFO')
    level = getattr(logging, log_level.upper(), logging.INFO)
    
    logger = logging.getLogger('DicomForwarder')
    logger.setLevel(level)
    
    # Formato detallado
    formatter = logging.Formatter(
        '%(asctime)s | %(levelname)-8s | %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    # Handler para archivo
    file_handler = logging.FileHandler(str(log_file), encoding='utf-8')
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    
    # Handler para consola
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)
    
    return logger
def save_failed_dicom(ds: Dataset) -> str:
    """Guarda un archivo DICOM fallido para reintento posterior."""
    failed_dir = get_app_path('data/failed')
    failed_dir.mkdir(parents=True, exist_ok=True)
    
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    patient_id = getattr(ds, 'PatientID', 'UNKNOWN')
    sop_uid = getattr(ds, 'SOPInstanceUID', 'UNKNOWN')[-12:]
    
    filename = f"{timestamp}_{patient_id}_{sop_uid}.dcm"
    filepath = failed_dir / filename
    
    # Guardar con file meta information incluida
    ds.save_as(str(filepath), write_like_original=False)
    logger.debug(f"  💾 Archivo guardado para reintento: {filepath}")
    
    return str(filepath)
def forward_to_destination(ds: Dataset, is_retry: bool = False) -> tuple:
    """
    Reenvía el dataset DICOM al destino configurado.
    
    Returns:
        (success: bool, status_code: int, reason: str)
    """
    dest_ae = config.get('DESTINATION', 'ae_title')
    dest_host = config.get('DESTINATION', 'host')
    dest_port = config.getint('DESTINATION', 'port')
    
    # Usar sender_ae_title si está configurado, si no usar ae_title
    sender_ae = config.get('PROXY', 'sender_ae_title', fallback='').strip()
    if not sender_ae:
        sender_ae = config.get('PROXY', 'ae_title')
    
    prefix = "  🔄" if is_retry else "  ➜"
    logger.info(f"{prefix} REENVIANDO a PACS: {dest_ae}@{dest_host}:{dest_port} (como {sender_ae})")
    
    ae = AE()
    ae.ae_title = sender_ae
    
    sop_class_uid = ds.SOPClassUID
    ae.add_requested_context(sop_class_uid, [
        ExplicitVRLittleEndian,
        ImplicitVRLittleEndian,
        ExplicitVRBigEndian,
    ])
    
    try:
        assoc = ae.associate(dest_host, dest_port, ae_title=dest_ae)
        
        if assoc.is_established:
            status = assoc.send_c_store(ds)
            assoc.release()
            
            if status:
                status_code = status.Status
                
                if status_code == 0x0000:
                    logger.info(f"  ✓ PACS ACEPTÓ: Status 0x{status_code:04X}")
                    return True, status_code, "Success"
                elif status_code in [0xB000, 0xB007, 0xB006]:
                    logger.warning(f"  ⚠ PACS ACEPTÓ CON ADVERTENCIA: Status 0x{status_code:04X}")
                    return True, status_code, "Warning"
                else:
                    reason = f"PACS rechazó: Status 0x{status_code:04X}"
                    error_details = ""
                    if hasattr(status, 'ErrorComment') and status.ErrorComment:
                        error_details = f"ErrorComment: {status.ErrorComment}"
                    logger.error(f"  ✗ {reason}")
                    if error_details:
                        logger.error(f"  │ {error_details}")
                    return False, status_code, f"{reason}. {error_details}"
            else:
                reason = "No se recibió respuesta del PACS"
                logger.error(f"  ✗ {reason}")
                return False, 0xFFFF, reason
        else:
            reason = "No se pudo establecer conexión con PACS"
            if assoc.is_rejected:
                reason = "Conexión rechazada por PACS"
            elif assoc.is_aborted:
                reason = "Conexión abortada por PACS"
            logger.error(f"  ✗ {reason}")
            return False, 0xFFFF, reason
            
    except ConnectionRefusedError:
        reason = f"PACS no responde en {dest_host}:{dest_port}"
        logger.error(f"  ✗ Conexión rechazada: {reason}")
        return False, 0xFFFF, reason
    except TimeoutError:
        reason = f"Timeout de conexión a {dest_host}:{dest_port}"
        logger.error(f"  ✗ {reason}")
        return False, 0xFFFF, reason
    except Exception as e:
        reason = f"{type(e).__name__}: {e}"
        logger.error(f"  ✗ Error inesperado: {reason}")
        logger.debug(traceback.format_exc())
        return False, 0xFFFF, reason
def retry_worker():
    """Hilo que procesa reintentos automáticos."""
    logger.info("🔄 Iniciando worker de reintentos automáticos...")
    
    while True:
        try:
            # Revisar cada minuto si hay estudios para reintentar
            time.sleep(60)
            
            if not config.getboolean('RETRY', 'enabled', fallback=True):
                continue
            
            pending = get_pending_retries()
            
            if not pending:
                continue
            
            logger.info(f"🔄 Procesando {len(pending)} estudios pendientes de reintento...")
            
            retry_delay = config.getint('RETRY', 'retry_delay_seconds', fallback=60)
            backoff = config.getint('RETRY', 'retry_backoff_multiplier', fallback=2)
            
            for study in pending:
                try:
                    file_path = study['file_path']
                    
                    if not os.path.exists(file_path):
                        logger.warning(f"  ⚠ Archivo no encontrado: {file_path}")
                        update_study_status(study['sop_instance_uid'], 'file_missing')
                        continue
                    
                    # Calcular delay con backoff exponencial
                    current_delay = retry_delay * (backoff ** study['retry_count'])
                    
                    # Verificar si ha pasado suficiente tiempo desde el último intento
                    if study['last_retry_at']:
                        last_retry = datetime.fromisoformat(study['last_retry_at'])
                        elapsed = (datetime.now() - last_retry).total_seconds()
                        if elapsed < current_delay:
                            continue
                    
                    logger.info(f"🔄 Reintentando: {study['patient_name']} - {study['modality']}")
                    logger.info(f"  │ Intento {study['retry_count'] + 1}/{study['max_retries']}")
                    
                    ds = dcmread(file_path)
                    success, status_code, reason = forward_to_destination(ds, is_retry=True)
                    
                    if success:
                        update_study_status(study['sop_instance_uid'], 'success')
                        # Eliminar archivo después del éxito
                        os.remove(file_path)
                        logger.info(f"  ✓ Reintento exitoso")
                        with stats_lock:
                            stats['retried_success'] += 1
                    else:
                        new_retry_count = study['retry_count'] + 1
                        if new_retry_count >= study['max_retries']:
                            mark_as_manual_required(study['sop_instance_uid'])
                            logger.warning(f"  ⚠ Máximo de reintentos alcanzado. Requiere reenvío manual.")
                        else:
                            update_study_status(study['sop_instance_uid'], 'pending', reason)
                            logger.warning(f"  ⚠ Reintento fallido. Próximo intento en {current_delay * backoff}s")
                        with stats_lock:
                            stats['retried_failed'] += 1
                    
                except Exception as e:
                    logger.error(f"Error procesando reintento: {e}")
                    logger.debug(traceback.format_exc())
            
        except Exception as e:
            logger.error(f"Error en worker de reintentos: {e}")
def cleanup_worker():
    """Hilo que ejecuta limpieza periódica de archivos antiguos."""
    logger.info("🧹 Iniciando worker de limpieza automática...")
    
    while True:
        try:
            # Ejecutar limpieza cada 6 horas
            time.sleep(6 * 60 * 60)
            
            if not config.getboolean('STORAGE', 'auto_cleanup', fallback=True):
                continue
            
            retention_days = config.getint('STORAGE', 'retention_days', fallback=5)
            
            logger.info(f"🧹 Iniciando limpieza automática (retención: {retention_days} días)...")
            
            # Limpiar archivos fallidos antiguos
            failed_dir = get_app_path('data/failed')
            deleted_count, freed_bytes = cleanup_old_files(failed_dir, retention_days)
            
            # Limpiar logs antiguos
            log_retention = config.getint('LOGGING', 'log_retention_days', fallback=30)
            logs_dir = get_app_path('logs')
            deleted_logs, freed_logs = cleanup_old_files(logs_dir, log_retention)
            
            # Limpiar registros antiguos de la base de datos
            cleanup_old_database_records(retention_days)
            
            total_deleted = deleted_count + deleted_logs
            total_freed = freed_bytes + freed_logs
            
            if total_deleted > 0:
                freed_mb = total_freed / (1024 * 1024)
                logger.info(f"🧹 Limpieza completada: {total_deleted} archivos, {freed_mb:.2f} MB liberados")
            else:
                logger.info(f"🧹 Limpieza completada: No hay archivos antiguos que eliminar")
                
        except Exception as e:
            logger.error(f"Error en worker de limpieza: {e}")
def cleanup_old_files(directory: Path, retention_days: int) -> tuple:
    """Elimina archivos más antiguos que retention_days días."""
    if not directory.exists():
        return 0, 0
    
    deleted_count = 0
    freed_bytes = 0
    cutoff_time = datetime.now() - timedelta(days=retention_days)
    
    try:
        for filepath in directory.iterdir():
            if filepath.is_file():
                file_mtime = datetime.fromtimestamp(filepath.stat().st_mtime)
                if file_mtime < cutoff_time:
                    file_size = filepath.stat().st_size
                    filepath.unlink()
                    deleted_count += 1
                    freed_bytes += file_size
                    logger.debug(f"🗑️ Archivo eliminado: {filepath.name}")
    except Exception as e:
        logger.warning(f"Error durante limpieza de {directory}: {e}")
    
    return deleted_count, freed_bytes
def cleanup_old_database_records(retention_days: int):
    """Elimina registros antiguos de la base de datos."""
    db_path = get_app_path('data/failed_studies.db')
    
    with db_lock:
        try:
            conn = sqlite3.connect(str(db_path))
            cursor = conn.cursor()
            
            cutoff = datetime.now() - timedelta(days=retention_days)
            
            # Eliminar registros completados o muy antiguos
            cursor.execute('''
                DELETE FROM failed_studies 
                WHERE (status = 'success' AND resolved_at < ?) 
                   OR (created_at < ? AND status != 'manual_required')
            ''', (cutoff.isoformat(), cutoff.isoformat()))
            
            deleted = cursor.rowcount
            conn.commit()
            conn.close()
            
            if deleted > 0:
                logger.info(f"🗑️ {deleted} registros antiguos eliminados de la base de datos")
                
        except Exception as e:
            logger.error(f"Error al limpiar base de datos: {e}")
def handle_store(event):
    """Handler para eventos C-STORE."""
    global stats
    
    ds = event.dataset
    ds.file_meta = event.file_meta
    
    # Información del remitente
    remote_ae = event.assoc.remote.get('ae_title', 'UNKNOWN')
    remote_addr = event.assoc.remote.get('address', 'UNKNOWN')
    remote_port = event.assoc.remote.get('port', 'UNKNOWN')
    
    # Información del estudio
    patient_id = getattr(ds, 'PatientID', 'N/A')
    patient_name = str(getattr(ds, 'PatientName', 'N/A'))
    modality = getattr(ds, 'Modality', 'N/A')
    study_desc = getattr(ds, 'StudyDescription', 'N/A')
    sop_instance = getattr(ds, 'SOPInstanceUID', 'N/A')[-12:]
    
    logger.info("=" * 80)
    logger.info(f"📥 ESTUDIO DICOM RECIBIDO")
    logger.info(f"  │ Origen: {remote_ae} @ {remote_addr}:{remote_port}")
    logger.info(f"  │ Paciente: {patient_name} (ID: {patient_id})")
    logger.info(f"  │ Modalidad: {modality}")
    logger.info(f"  │ Descripción: {study_desc}")
    logger.info(f"  │ SOP Instance: ...{sop_instance}")
    
    with stats_lock:
        stats['received'] += 1
        stats['accepted'] += 1
    
    # Reenviar al destino
    success, status_code, reason = forward_to_destination(ds)
    
    if success:
        with stats_lock:
            stats['forwarded_success'] += 1
        # Registrar en historial como éxito
        add_to_history(ds, remote_ae, remote_addr, 'success')
        logger.info(f"  ✓ RESULTADO: ÉXITO - Estudio reenviado correctamente")
        logger.info("=" * 80)
        return 0x0000
    else:
        with stats_lock:
            stats['forwarded_failed'] += 1
        
        # Registrar en historial como fallo
        add_to_history(ds, remote_ae, remote_addr, 'failed', reason)
        
        # Guardar para reintento
        file_path = save_failed_dicom(ds)
        add_failed_study(ds, file_path, reason, traceback.format_exc())
        
        logger.error(f"  ✗ RESULTADO: FALLO - {reason}")
        logger.info(f"  📝 Estudio guardado para reintento automático")
        logger.info("=" * 80)
        
        # Devolvemos éxito al equipo para que no intente reenviar
        return 0x0000
def handle_echo(event):
    """Handler para C-ECHO (verificación de conexión)."""
    remote_ae = event.assoc.remote.get('ae_title', 'UNKNOWN')
    remote_addr = event.assoc.remote.get('address', 'UNKNOWN')
    logger.info(f"🔔 C-ECHO recibido de {remote_ae} @ {remote_addr}")
    return 0x0000
def print_stats():
    """Imprime estadísticas del nodo."""
    with stats_lock:
        logger.info("=" * 80)
        logger.info("📊 ESTADÍSTICAS DEL NODO DICOM")
        logger.info("-" * 80)
        logger.info(f"  Estudios recibidos:      {stats['received']}")
        logger.info(f"  Estudios aceptados:      {stats['accepted']}")
        logger.info(f"  Reenvíos exitosos:       {stats['forwarded_success']}")
        logger.info(f"  Reenvíos fallidos:       {stats['forwarded_failed']}")
        logger.info(f"  Reintentos exitosos:     {stats['retried_success']}")
        logger.info(f"  Reintentos fallidos:     {stats['retried_failed']}")
        logger.info("=" * 80)
def start_web_manager():
    """Inicia el servidor web para gestión manual."""
    from flask import Flask, render_template_string, jsonify, redirect, url_for, request
    
    app = Flask(__name__)
    app.secret_key = os.urandom(24)
    
    # Template HTML embebido
    DASHBOARD_HTML = '''
<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>DICOM Forwarder - Panel de Control</title>
    <style>
        :root {
            --bg-dark: #1a1a2e;
            --bg-card: #16213e;
            --accent: #0f3460;
            --highlight: #e94560;
            --text: #eee;
            --success: #00d26a;
            --warning: #ffc107;
            --error: #ff4757;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            background: linear-gradient(135deg, var(--bg-dark) 0%, #0f0f23 100%);
            color: var(--text);
            min-height: 100vh;
            padding: 20px;
        }
        .container { max-width: 1400px; margin: 0 auto; }
        header {
            text-align: center;
            margin-bottom: 30px;
            padding: 20px;
            background: var(--bg-card);
            border-radius: 15px;
            border: 1px solid var(--accent);
        }
        h1 { font-size: 2em; margin-bottom: 10px; }
        h1 span { color: var(--highlight); }
        .stats-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
            gap: 15px;
            margin-bottom: 30px;
        }
        .stat-card {
            background: var(--bg-card);
            padding: 20px;
            border-radius: 10px;
            text-align: center;
            border: 1px solid var(--accent);
            cursor: pointer;
            transition: all 0.3s;
        }
        .stat-card:hover { transform: translateY(-3px); border-color: var(--highlight); }
        .stat-card.active { border-color: var(--highlight); box-shadow: 0 0 15px rgba(233, 69, 96, 0.3); }
        .stat-number { font-size: 2em; font-weight: bold; color: var(--highlight); }
        .stat-label { font-size: 0.9em; opacity: 0.8; }
        .tabs {
            display: flex;
            gap: 10px;
            margin-bottom: 20px;
        }
        .tab {
            padding: 12px 24px;
            background: var(--bg-card);
            border: 1px solid var(--accent);
            border-radius: 8px;
            cursor: pointer;
            transition: all 0.3s;
            text-decoration: none;
            color: var(--text);
        }
        .tab:hover, .tab.active { background: var(--highlight); border-color: var(--highlight); }
        .section {
            background: var(--bg-card);
            border-radius: 15px;
            padding: 20px;
            margin-bottom: 20px;
            border: 1px solid var(--accent);
        }
        .section h2 { margin-bottom: 15px; color: var(--highlight); }
        table { width: 100%; border-collapse: collapse; font-size: 0.9em; }
        th, td { padding: 10px; text-align: left; border-bottom: 1px solid var(--accent); }
        th { background: var(--accent); position: sticky; top: 0; }
        tr:hover { background: rgba(233, 69, 96, 0.1); }
        .btn {
            padding: 6px 12px;
            border: none;
            border-radius: 5px;
            cursor: pointer;
            font-weight: bold;
            transition: all 0.3s;
            font-size: 0.85em;
        }
        .btn-retry { background: var(--highlight); color: white; }
        .btn-retry:hover { background: #c73e54; }
        .btn-delete { background: var(--error); color: white; }
        .btn-all { background: var(--success); color: white; padding: 10px 20px; }
        .status-success { color: var(--success); font-weight: bold; }
        .status-failed { color: var(--error); font-weight: bold; }
        .status-pending { color: var(--warning); font-weight: bold; }
        .empty-message { text-align: center; padding: 40px; opacity: 0.6; }
        .refresh-btn {
            background: var(--accent);
            color: white;
            border: none;
            padding: 8px 16px;
            border-radius: 5px;
            cursor: pointer;
            float: right;
        }
        .error-details { font-size: 0.8em; color: var(--error); max-width: 250px; word-wrap: break-word; }
        .table-container { max-height: 500px; overflow-y: auto; }
        .source-info { font-size: 0.85em; color: #aaa; }
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h1>🏥 DICOM <span>Forwarder</span></h1>
            <p>Panel de Control - Gestión de Reenvíos</p>
        </header>
        
        <div class="stats-grid">
            <div class="stat-card" onclick="location.href='/?filter=all'">
                <div class="stat-number">{{ stats.received }}</div>
                <div class="stat-label">Recibidos</div>
            </div>
            <div class="stat-card" onclick="location.href='/?filter=success'">
                <div class="stat-number" style="color: var(--success)">{{ stats.forwarded_success }}</div>
                <div class="stat-label">✓ Exitosos</div>
            </div>
            <div class="stat-card" onclick="location.href='/?filter=failed'">
                <div class="stat-number" style="color: var(--error)">{{ stats.forwarded_failed }}</div>
                <div class="stat-label">✗ Fallidos</div>
            </div>
            <div class="stat-card">
                <div class="stat-number" style="color: var(--success)">{{ stats.retried_success }}</div>
                <div class="stat-label">Reintentos OK</div>
            </div>
            <div class="stat-card" onclick="location.href='/?filter=manual'">
                <div class="stat-number" style="color: var(--warning)">{{ manual_count }}</div>
                <div class="stat-label">⚠ Req. Manual</div>
            </div>
        </div>
        
        <div class="tabs">
            <a href="/?filter=all" class="tab {% if filter == 'all' %}active{% endif %}">📋 Historial</a>
            <a href="/?filter=success" class="tab {% if filter == 'success' %}active{% endif %}">✓ Exitosos</a>
            <a href="/?filter=failed" class="tab {% if filter == 'failed' %}active{% endif %}">✗ Fallidos</a>
            <a href="/?filter=manual" class="tab {% if filter == 'manual' %}active{% endif %}">⚠ Requieren Manual</a>
            <button class="refresh-btn" onclick="location.reload()">🔄 Actualizar</button>
        </div>
        
        {% if filter == 'manual' %}
        <div class="section">
            <h2>⚠ Estudios que Requieren Reenvío Manual</h2>
            {% if manual_queue %}
            <form action="/retry-all" method="post" style="margin-bottom: 15px;">
                <button type="submit" class="btn btn-all">🔄 Reintentar Todos</button>
            </form>
            <div class="table-container">
            <table>
                <thead>
                    <tr>
                        <th>Fecha</th>
                        <th>Paciente</th>
                        <th>ID</th>
                        <th>Modalidad</th>
                        <th>Error</th>
                        <th>Intentos</th>
                        <th>Acciones</th>
                    </tr>
                </thead>
                <tbody>
                    {% for study in manual_queue %}
                    <tr>
                        <td>{{ study.created_at }}</td>
                        <td>{{ study.patient_name }}</td>
                        <td>{{ study.patient_id }}</td>
                        <td>{{ study.modality }}</td>
                        <td class="error-details">{{ study.error_message }}</td>
                        <td>{{ study.retry_count }}/{{ study.max_retries }}</td>
                        <td>
                            <form action="/retry/{{ study.id }}" method="post" style="display:inline;">
                                <button type="submit" class="btn btn-retry">🔄</button>
                            </form>
                            <form action="/delete/{{ study.id }}" method="post" style="display:inline;">
                                <button type="submit" class="btn btn-delete" onclick="return confirm('¿Eliminar?')">🗑️</button>
                            </form>
                        </td>
                    </tr>
                    {% endfor %}
                </tbody>
            </table>
            </div>
            {% else %}
            <div class="empty-message">
                <p>✅ No hay estudios pendientes de reenvío manual</p>
            </div>
            {% endif %}
        </div>
        {% else %}
        <div class="section">
            <h2>
                {% if filter == 'success' %}✓ Envíos Exitosos{% elif filter == 'failed' %}✗ Envíos Fallidos{% else %}📋 Historial de Transferencias{% endif %}
                <span style="font-size: 0.6em; opacity: 0.7;">(últimos 100)</span>
            </h2>
            {% if history %}
            <div class="table-container">
            <table>
                <thead>
                    <tr>
                        <th>Fecha/Hora</th>
                        <th>Paciente</th>
                        <th>ID</th>
                        <th>Modalidad</th>
                        <th>Origen</th>
                        <th>Estado</th>
                        <th>Error</th>
                    </tr>
                </thead>
                <tbody>
                    {% for study in history %}
                    <tr>
                        <td>{{ study.created_at }}</td>
                        <td>{{ study.patient_name }}</td>
                        <td>{{ study.patient_id }}</td>
                        <td>{{ study.modality }}</td>
                        <td class="source-info">{{ study.source_ae }}<br>{{ study.source_ip }}</td>
                        <td>
                            {% if study.status == 'success' %}
                            <span class="status-success">✓ Éxito</span>
                            {% else %}
                            <span class="status-failed">✗ Fallo</span>
                            {% endif %}
                        </td>
                        <td class="error-details">{{ study.error_message or '-' }}</td>
                    </tr>
                    {% endfor %}
                </tbody>
            </table>
            </div>
            {% else %}
            <div class="empty-message">
                <p>No hay registros en el historial</p>
            </div>
            {% endif %}
        </div>
        {% endif %}
    </div>
    <script>
        setTimeout(() => location.reload(), 30000);
    </script>
</body>
</html>
    '''
    
    @app.route('/')
    def dashboard():
        filter_type = request.args.get('filter', 'all')
        manual_queue = get_manual_queue()
        
        # Obtener historial según filtro
        if filter_type == 'success':
            history = get_history(100, 'success')
        elif filter_type == 'failed':
            history = get_history(100, 'failed')
        else:
            history = get_history(100)
        
        with stats_lock:
            current_stats = dict(stats)
        return render_template_string(
            DASHBOARD_HTML, 
            stats=current_stats, 
            manual_queue=manual_queue,
            manual_count=len(manual_queue),
            history=history,
            filter=filter_type
        )
    
    @app.route('/retry/<int:study_id>', methods=['POST'])
    def retry_study(study_id):
        db_path = get_app_path('data/failed_studies.db')
        
        with db_lock:
            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM failed_studies WHERE id = ?', (study_id,))
            study = cursor.fetchone()
            conn.close()
        
        if study:
            study = dict(study)
            file_path = study['file_path']
            
            if os.path.exists(file_path):
                try:
                    ds = dcmread(file_path)
                    success, status_code, reason = forward_to_destination(ds, is_retry=True)
                    
                    if success:
                        update_study_status(study['sop_instance_uid'], 'success')
                        os.remove(file_path)
                        logger.info(f"✓ Reenvío manual exitoso: {study['patient_name']}")
                        with stats_lock:
                            stats['retried_success'] += 1
                    else:
                        update_study_status(study['sop_instance_uid'], 'manual_required', reason)
                        logger.error(f"✗ Reenvío manual fallido: {reason}")
                        with stats_lock:
                            stats['retried_failed'] += 1
                except Exception as e:
                    logger.error(f"Error en reenvío manual: {e}")
            else:
                update_study_status(study['sop_instance_uid'], 'file_missing', 'Archivo no encontrado')
                logger.warning(f"Archivo no encontrado: {file_path}")
        
        return redirect(url_for('dashboard'))
    
    @app.route('/retry-all', methods=['POST'])
    def retry_all():
        manual_queue = get_manual_queue()
        
        for study in manual_queue:
            file_path = study['file_path']
            
            if os.path.exists(file_path):
                try:
                    ds = dcmread(file_path)
                    success, status_code, reason = forward_to_destination(ds, is_retry=True)
                    
                    if success:
                        update_study_status(study['sop_instance_uid'], 'success')
                        os.remove(file_path)
                        with stats_lock:
                            stats['retried_success'] += 1
                    else:
                        update_study_status(study['sop_instance_uid'], 'manual_required', reason)
                        with stats_lock:
                            stats['retried_failed'] += 1
                except Exception as e:
                    logger.error(f"Error reintentando {study['patient_name']}: {e}")
        
        return redirect(url_for('dashboard'))
    
    @app.route('/delete/<int:study_id>', methods=['POST'])
    def delete_study(study_id):
        delete_study_record(study_id)
        return redirect(url_for('dashboard'))
    
    @app.route('/stats')
    def get_stats():
        with stats_lock:
            return jsonify(stats)
    
    host = config.get('WEB_MANAGER', 'host', fallback='127.0.0.1')
    port = config.getint('WEB_MANAGER', 'port', fallback=5080)
    
    # Ejecutar en hilo separado
    web_thread = Thread(
        target=lambda: app.run(host=host, port=port, debug=False, use_reloader=False),
        daemon=True
    )
    web_thread.start()
    logger.info(f"🌐 Interfaz web disponible en: http://{host}:{port}")
def main():
    global config, logger
    
    # Parsear argumentos
    parser = argparse.ArgumentParser(
        description='DICOM Forwarding Node - Nodo de Reenvío con Reintentos'
    )
    parser.add_argument(
        '--config', '-c',
        default=None,
        help='Ruta al archivo de configuración (default: config.ini junto al script)'
    )
    
    args = parser.parse_args()
    
    # Cargar configuración
    if args.config:
        global APP_DIR
        APP_DIR = Path(args.config).parent.absolute()
    
    config = load_config()
    
    # Configurar logging
    logger = setup_logging()
    
    # Inicializar base de datos
    init_database()
    
    # Obtener configuración
    ae_title = config.get('PROXY', 'ae_title')
    port = config.getint('PROXY', 'port')
    
    logger.info("=" * 80)
    logger.info("🏥 DICOM FORWARDING NODE - Nodo de Reenvío")
    logger.info("=" * 80)
    logger.info(f"AE Title:           {ae_title}")
    logger.info(f"Puerto:             {port}")
    logger.info("-" * 80)
    logger.info(f"Destino PACS:")
    logger.info(f"  AE Title:         {config.get('DESTINATION', 'ae_title')}")
    logger.info(f"  Host:             {config.get('DESTINATION', 'host')}")
    logger.info(f"  Puerto:           {config.get('DESTINATION', 'port')}")
    logger.info("-" * 80)
    logger.info(f"Retención:          {config.getint('STORAGE', 'retention_days', fallback=5)} días")
    logger.info(f"Reintentos max:     {config.getint('RETRY', 'max_retries', fallback=3)}")
    logger.info("=" * 80)
    
    # Iniciar worker de reintentos
    if config.getboolean('RETRY', 'enabled', fallback=True):
        retry_thread = Thread(target=retry_worker, daemon=True)
        retry_thread.start()
    
    # Iniciar worker de limpieza
    if config.getboolean('STORAGE', 'auto_cleanup', fallback=True):
        cleanup_thread = Thread(target=cleanup_worker, daemon=True)
        cleanup_thread.start()
    
    # Iniciar interfaz web
    if config.getboolean('WEB_MANAGER', 'enabled', fallback=True):
        start_web_manager()
    
    # Crear Application Entity
    ae = AE(ae_title=ae_title)
    
    # Agregar contextos de presentación para todas las modalidades de almacenamiento
    # StoragePresentationContexts incluye ~130+ SOP classes automáticamente
    # IMPORTANTE: Habilitamos TODAS las sintaxis de transferencia (incluyendo comprimidas como JPEG 2000)
    ae.supported_contexts = StoragePresentationContexts
    for context in ae.supported_contexts:
        context.transfer_syntax = ALL_TRANSFER_SYNTAXES
    
    # Agregar Verification SOP Class
    ae.add_supported_context(Verification)
    
    # Handlers
    handlers = [
        (evt.EVT_C_STORE, handle_store),
        (evt.EVT_C_ECHO, handle_echo),
    ]
    
    logger.info(f"Esperando conexiones DICOM en puerto {port}...")
    logger.info(f"Presione Ctrl+C para detener")
    logger.info("=" * 80)
    
    try:
        ae.start_server(('0.0.0.0', port), block=True, evt_handlers=handlers)
    except KeyboardInterrupt:
        logger.info("\n⚠ Deteniendo servidor...")
        print_stats()
        logger.info("Servidor detenido.")
if __name__ == '__main__':
    main()
