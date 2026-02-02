#!/usr/bin/env python3
"""
Extraction Engine - Motor de Extracción con Procesamiento Paralelo

Orquesta el proceso de:
1. Consultar estudios completos en DCM4CHEE
2. Verificar cuáles no han sido enviados
3. Priorizar por tamaño (estudios pequeños primero)
4. Enviar en paralelo usando múltiples hilos
5. Registrar resultados
"""

import time
import logging
import traceback
import configparser
from datetime import datetime
from pathlib import Path
from threading import Thread, Event, Lock
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional, List, Dict
from queue import PriorityQueue
from dataclasses import dataclass, field

from dcm4chee_connector import DCM4CHEEConnector
from study_tracker import StudyTracker
from dicom_sender import DicomSender

logger = logging.getLogger('DCM4CHEExtractor')


@dataclass(order=True)
class PrioritizedStudy:
    """Estudio con prioridad para la cola."""
    priority: int
    study: Dict = field(compare=False)
    
    @classmethod
    def from_study(cls, study: Dict) -> 'PrioritizedStudy':
        """Crea un estudio priorizado basado en el número de instancias."""
        # Prioridad = número de instancias (menor = más prioridad)
        # Estudios pequeños (RX, US) se procesan primero
        num_instances = study.get('num_instances', 0) or 0
        return cls(priority=num_instances, study=study)


class ExtractionEngine:
    """Motor de extracción de estudios de DCM4CHEE con procesamiento paralelo."""
    
    def __init__(self, config: configparser.ConfigParser, app_dir: Path):
        self.config = config
        self.app_dir = app_dir
        
        # Componentes
        self.connector = DCM4CHEEConnector(config)
        self.tracker = StudyTracker(app_dir / 'data' / 'tracking.db')
        self.sender = DicomSender(config)
        
        # Configuración
        self.check_interval = config.getint('EXTRACTION', 'check_interval_minutes', fallback=5)
        self.retry_enabled = config.getboolean('RETRY', 'enabled', fallback=True)
        self.max_retries = config.getint('RETRY', 'max_retries', fallback=3)
        self.retry_delay = config.getint('RETRY', 'retry_delay_minutes', fallback=15)
        
        # Configuración de paralelismo
        self.max_workers = config.getint('EXTRACTION', 'max_parallel_studies', fallback=3)
        
        # Estado
        self.running = False
        self.stop_event = Event()
        self.extraction_thread: Optional[Thread] = None
        self.retry_thread: Optional[Thread] = None
        
        # Lock para estadísticas thread-safe
        self.stats_lock = Lock()
        
        # Estadísticas de la sesión actual
        self.session_stats = {
            'start_time': None,
            'cycles': 0,
            'studies_sent': 0,
            'studies_failed': 0,
            'last_extraction': None,
            'last_error': None,
            'active_workers': 0
        }
        
        logger.info(f"[!] Motor configurado con {self.max_workers} workers paralelos")
    
    def start(self):
        """Inicia los hilos de extracción y reintento."""
        if self.running:
            logger.warning("Motor de extracción ya está corriendo")
            return
        
        logger.info("=" * 60)
        logger.info(">>> INICIANDO MOTOR DE EXTRACCIÓN DCM4CHEE")
        logger.info(f"   [!] Workers paralelos: {self.max_workers}")
        logger.info(f"   [#] Cola de prioridad: Estudios pequeños primero")
        logger.info("=" * 60)
        
        # Probar conexiones
        if not self._test_connections():
            logger.error("No se pudo iniciar: fallo en conexiones")
            return
        
        self.running = True
        self.stop_event.clear()
        self.session_stats['start_time'] = datetime.now()
        
        # Hilo principal de extracción
        self.extraction_thread = Thread(target=self._extraction_loop, daemon=True)
        self.extraction_thread.start()
        
        # Hilo de reintentos
        if self.retry_enabled:
            self.retry_thread = Thread(target=self._retry_loop, daemon=True)
            self.retry_thread.start()
        
        logger.info(f"[OK] Motor iniciado | Intervalo: {self.check_interval} min")
    
    def stop(self):
        """Detiene el motor de extracción."""
        if not self.running:
            return
        
        logger.info("Deteniendo motor de extracción...")
        self.running = False
        self.stop_event.set()
        
        if self.extraction_thread:
            self.extraction_thread.join(timeout=10)
        if self.retry_thread:
            self.retry_thread.join(timeout=10)
        
        self.connector.disconnect()
        logger.info("Motor de extracción detenido")
    
    def _test_connections(self) -> bool:
        """Prueba las conexiones antes de iniciar."""
        logger.info("Probando conexiones...")
        
        # Probar conexión a DCM4CHEE
        if not self.connector.connect():
            logger.error("[X] No se pudo conectar a DCM4CHEE")
            return False
        logger.info("[OK] Conexión a DCM4CHEE OK")
        
        # Probar conexión a todos los destinos
        results = self.sender.test_all_connections()
        all_ok = True
        for name, (success, msg) in results.items():
            if success:
                logger.info(f"[OK] {name}: OK")
            else:
                logger.warning(f"[!] {name}: {msg}")
                # No fallar si algún destino no responde, solo advertir
        
        return True
    
    def _extraction_loop(self):
        """Bucle principal de extracción."""
        logger.info("Iniciando bucle de extracción con procesamiento paralelo...")
        
        # Primera extracción inmediata
        self._run_extraction()
        
        while not self.stop_event.is_set():
            # Esperar el intervalo configurado
            if self.stop_event.wait(timeout=self.check_interval * 60):
                break
            
            self._run_extraction()
    
    def _run_extraction(self):
        """Ejecuta un ciclo de extracción con procesamiento paralelo."""
        start_time = time.time()
        
        stats = {
            'found': 0,
            'new': 0,
            'sent': 0,
            'failed': 0,
            'skipped': 0
        }
        
        try:
            logger.info("-" * 40)
            logger.info(f"[SEARCH] Buscando estudios completados...")
            
            # Obtener estudios completados de DCM4CHEE
            studies = self.connector.get_completed_studies()
            stats['found'] = len(studies)
            
            if not studies:
                logger.info("  No hay estudios nuevos completados")
                self._log_extraction(stats, time.time() - start_time)
                return
            
            logger.info(f"  Encontrados {len(studies)} estudios completados")
            
            # Filtrar estudios ya enviados o ignorados
            studies_to_send = []
            for study in studies:
                study_uid = study['study_instance_uid']
                
                if self.tracker.is_study_sent(study_uid):
                    stats['skipped'] += 1
                    continue
                
                if self.tracker.is_study_ignored(study_uid):
                    stats['skipped'] += 1
                    continue
                
                stats['new'] += 1
                studies_to_send.append(study)
            
            if not studies_to_send:
                logger.info("  No hay estudios nuevos para enviar")
                self._log_extraction(stats, time.time() - start_time)
                return
            
            # Crear cola de prioridad (estudios pequeños primero)
            priority_queue = []
            for study in studies_to_send:
                priority_queue.append(PrioritizedStudy.from_study(study))
            
            # Ordenar por prioridad (menor número de instancias primero)
            priority_queue.sort()
            
            logger.info(f"  [#] Cola de prioridad creada: {len(priority_queue)} estudios")
            logger.info(f"     Primero: {priority_queue[0].study.get('patient_name', 'N/A')} ({priority_queue[0].priority} imgs)")
            if len(priority_queue) > 1:
                logger.info(f"     Último: {priority_queue[-1].study.get('patient_name', 'N/A')} ({priority_queue[-1].priority} imgs)")
            
            # Procesar en paralelo
            logger.info(f"  [!] Procesando con {self.max_workers} workers paralelos...")
            
            with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                # Enviar todos los estudios al executor
                future_to_study = {}
                for prioritized in priority_queue:
                    study = prioritized.study
                    future = executor.submit(self._send_study, study)
                    future_to_study[future] = study
                
                # Recoger resultados a medida que terminan
                for future in as_completed(future_to_study):
                    study = future_to_study[future]
                    try:
                        success = future.result()
                        if success:
                            stats['sent'] += 1
                        else:
                            stats['failed'] += 1
                    except Exception as e:
                        logger.error(f"Error procesando estudio: {e}")
                        stats['failed'] += 1
            
            with self.stats_lock:
                self.session_stats['cycles'] += 1
                self.session_stats['last_extraction'] = datetime.now()
                self.session_stats['studies_sent'] += stats['sent']
                self.session_stats['studies_failed'] += stats['failed']
            
        except Exception as e:
            error_msg = f"{type(e).__name__}: {e}"
            logger.error(f"Error en extracción: {error_msg}")
            logger.debug(traceback.format_exc())
            with self.stats_lock:
                self.session_stats['last_error'] = error_msg
            self.tracker.log_activity(f"Error en extracción: {error_msg}", level='ERROR')
        
        duration = time.time() - start_time
        self._log_extraction(stats, duration)
        
        logger.info(f"  [OK] Completado: {stats['sent']} enviados, {stats['failed']} fallidos, "
                   f"{stats['skipped']} omitidos | {duration:.1f}s")
    
    def _send_study(self, study: Dict) -> bool:
        """
        Envía un estudio individual (ejecutado en un thread del pool).
        
        Returns:
            True si el envío fue exitoso, False en caso contrario
        """
        study_uid = study['study_instance_uid']
        
        try:
            # Registrar/actualizar en tracking
            self.tracker.add_or_update_study(study, status='pending')
            
            # Obtener archivos del estudio
            files = self.connector.get_study_files(study['study_pk'])
            
            if not files:
                logger.warning(f"  [!] Estudio sin archivos: {study['patient_name']}")
                self.tracker.mark_study_failed(study_uid, "No se encontraron archivos")
                return False
            
            # Enviar estudio
            success, sent, failed, error = self.sender.send_study_batch(files, study)
            
            if success:
                self.tracker.mark_study_sent(study_uid, sent)
                self.tracker.log_activity(
                    f"Estudio enviado: {study['patient_name']} ({sent} imágenes)",
                    level='INFO',
                    study_uid=study_uid
                )
                return True
            else:
                self.tracker.mark_study_failed(study_uid, error)
                self.tracker.log_activity(
                    f"Fallo en estudio: {study['patient_name']} - {error}",
                    level='ERROR',
                    study_uid=study_uid
                )
                return False
                
        except Exception as e:
            logger.error(f"Error enviando estudio {study_uid}: {e}")
            self.tracker.mark_study_failed(study_uid, str(e))
            return False
    
    def _log_extraction(self, stats: dict, duration: float):
        """Registra el ciclo de extracción."""
        self.tracker.log_extraction(
            found=stats['found'],
            new=stats['new'],
            sent=stats['sent'],
            failed=stats['failed'],
            skipped=stats['skipped'],
            duration=duration
        )
    
    def _retry_loop(self):
        """Bucle de reintentos de estudios fallidos."""
        logger.info("Iniciando bucle de reintentos...")
        
        while not self.stop_event.is_set():
            # Esperar el intervalo de reintento
            if self.stop_event.wait(timeout=self.retry_delay * 60):
                break
            
            self._process_retries()
    
    def _process_retries(self):
        """Procesa estudios fallidos para reintento con paralelismo."""
        failed_studies = self.tracker.get_failed_studies(self.max_retries)
        
        if not failed_studies:
            return
        
        logger.info(f"[RETRY] Procesando {len(failed_studies)} estudios fallidos en paralelo...")
        
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = []
            for study in failed_studies:
                future = executor.submit(self._retry_study, study)
                futures.append(future)
            
            # Esperar a que terminen todos
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as e:
                    logger.error(f"Error en reintento: {e}")
    
    def _retry_study(self, study: Dict) -> bool:
        """Reintenta enviar un estudio fallido."""
        study_uid = study['study_instance_uid']
        
        try:
            # Marcar como reintentando
            self.tracker.mark_study_retrying(study_uid)
            
            # Obtener info y archivos desde DCM4CHEE
            study_info = self.connector.get_study_by_uid(study_uid)
            
            if not study_info:
                logger.warning(f"  Estudio no encontrado en DCM4CHEE: {study_uid}")
                return False
            
            files = self.connector.get_study_files(study_info['study_pk'])
            
            if not files:
                self.tracker.mark_study_failed(study_uid, "Archivos no encontrados")
                return False
            
            # Reenviar
            success, sent, failed, error = self.sender.send_study_batch(files, study_info)
            
            if success:
                self.tracker.mark_study_sent(study_uid, sent)
                self.tracker.log_activity(
                    f"Reintento exitoso: {study['patient_name']}",
                    level='INFO',
                    study_uid=study_uid
                )
                logger.info(f"  [OK] Reintento exitoso: {study['patient_name']}")
                return True
            else:
                self.tracker.mark_study_failed(study_uid, error)
                if study['retry_count'] + 1 >= self.max_retries:
                    logger.warning(f"  [X] Máx reintentos alcanzado: {study['patient_name']}")
                else:
                    logger.warning(f"  [X] Reintento fallido: {study['patient_name']}")
                return False
                
        except Exception as e:
            logger.error(f"Error en reintento de {study_uid}: {e}")
            return False
    
    def extract_once(self, dry_run: bool = False) -> dict:
        """
        Ejecuta una extracción única (para pruebas o ejecución manual).
        
        Args:
            dry_run: Si True, solo muestra lo que haría sin enviar
        
        Returns:
            Diccionario con estadísticas
        """
        if not self.connector.connect():
            return {'error': 'No se pudo conectar a DCM4CHEE'}
        
        stats = {
            'found': 0,
            'would_send': 0,
            'sent': 0,
            'failed': 0,
            'skipped': 0,
            'studies': []
        }
        
        try:
            studies = self.connector.get_completed_studies()
            stats['found'] = len(studies)
            
            # Filtrar y priorizar
            studies_to_process = []
            for study in studies:
                study_uid = study['study_instance_uid']
                
                if self.tracker.is_study_sent(study_uid):
                    stats['skipped'] += 1
                    continue
                
                if self.tracker.is_study_ignored(study_uid):
                    stats['skipped'] += 1
                    continue
                
                studies_to_process.append(PrioritizedStudy.from_study(study))
            
            # Ordenar por prioridad
            studies_to_process.sort()
            
            for prioritized in studies_to_process:
                study = prioritized.study
                study_uid = study['study_instance_uid']
                
                files = self.connector.get_study_files(study['study_pk'])
                
                study_summary = {
                    'patient_name': study['patient_name'],
                    'patient_id': study['patient_id'],
                    'modality': study['modality'],
                    'description': study.get('study_desc', 'N/A'),
                    'num_instances': study['num_instances'],
                    'files_found': len(files),
                    'priority': prioritized.priority
                }
                stats['studies'].append(study_summary)
                
                # Obtener destino para mostrar
                dest = self.sender.get_destination(study['modality'])
                dest_str = f"{dest['ae_title']}@{dest['host']}:{dest['port']}"
                
                if dry_run:
                    stats['would_send'] += 1
                    print(f"  [DRY-RUN] Enviaría: {study['patient_name']} | "
                          f"{study['modality']} | {len(files)} archivos → {dest_str}")
                else:
                    self.tracker.add_or_update_study(study, status='pending')
                    success, sent, failed, error = self.sender.send_study_batch(files, study)
                    
                    if success:
                        self.tracker.mark_study_sent(study_uid, sent)
                        stats['sent'] += 1
                    else:
                        self.tracker.mark_study_failed(study_uid, error)
                        stats['failed'] += 1
        
        finally:
            self.connector.disconnect()
        
        return stats
    
    def get_status(self) -> dict:
        """Obtiene el estado actual del motor."""
        # Estadísticas del tracker
        tracker_stats = self.tracker.get_statistics()
        
        # Estado de conexiones
        dcm4chee_connected = False
        destinations_status = {}
        
        if self.connector.ensure_connection():
            dcm4chee_connected = True
        
        # Probar todos los destinos
        dest_results = self.sender.test_all_connections()
        for name, (success, msg) in dest_results.items():
            destinations_status[name] = {'connected': success, 'message': msg}
        
        # Estudios en progreso en DCM4CHEE
        in_progress = []
        if dcm4chee_connected:
            in_progress = self.connector.get_studies_in_progress()
        
        with self.stats_lock:
            session = dict(self.session_stats)
        
        return {
            'running': self.running,
            'session_stats': session,
            'tracker_stats': tracker_stats,
            'connections': {
                'dcm4chee': dcm4chee_connected,
                'destinations': destinations_status
            },
            'studies_in_progress': len(in_progress),
            'in_progress_details': in_progress[:10],
            'config': {
                'check_interval': self.check_interval,
                'retry_enabled': self.retry_enabled,
                'max_retries': self.max_retries,
                'retry_delay': self.retry_delay,
                'max_workers': self.max_workers
            },
            'routing': {
                'default': self.sender.default_dest,
                'by_modality': self.sender.routing
            }
        }
