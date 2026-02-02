#!/usr/bin/env python3
"""
DCM4CHEE Database Connector

Conecta a la base de datos de DCM4CHEE 2.x para:
- Obtener estudios nuevos/completados
- Verificar si un estudio está completo (sin actualizaciones recientes)
- Obtener rutas de archivos DICOM
"""

import os
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Optional, Tuple
import configparser
from threading import RLock

import mysql.connector
from mysql.connector import Error as MySQLError

logger = logging.getLogger('DCM4CHEExtractor')


class DCM4CHEEConnector:
    """Conector a la base de datos de DCM4CHEE 2.x"""
    
    def __init__(self, config: configparser.ConfigParser):
        self.config = config
        self.connection = None
        self.lock = RLock()
        
        # Configuración de conexión
        self.db_config = {
            'host': config.get('DCM4CHEE', 'host'),
            'port': config.getint('DCM4CHEE', 'port'),
            'database': config.get('DCM4CHEE', 'database'),
            'user': config.get('DCM4CHEE', 'username'),
            'password': config.get('DCM4CHEE', 'password'),
            'charset': 'utf8mb4',
            'use_unicode': True,
            'connect_timeout': 30
        }
        
        # Ruta base del almacenamiento DICOM (montaje de red)
        self.storage_path = Path(config.get('DCM4CHEE', 'storage_path'))
        
        # Umbral para considerar estudio completo
        self.completion_threshold = config.getint(
            'EXTRACTION', 'completion_threshold_minutes', fallback=10
        )
        
        # Fecha desde la cual extraer estudios
        start_date_str = config.get('EXTRACTION', 'start_from_date', fallback='2026-01-01')
        self.start_from_date = datetime.strptime(start_date_str, '%Y-%m-%d')
    
    def connect(self) -> bool:
        """Establece conexión a la base de datos."""
        with self.lock:
            try:
                self.connection = mysql.connector.connect(**self.db_config)
                if self.connection.is_connected():
                    logger.info(f"[OK] Conectado a DCM4CHEE DB: {self.db_config['host']}:{self.db_config['port']}")
                    return True
            except MySQLError as e:
                logger.error(f"[X] Error conectando a DCM4CHEE DB: {e}")
                return False
            return False
    
    def disconnect(self):
        """Cierra la conexión a la base de datos."""
        if self.connection and self.connection.is_connected():
            self.connection.close()
            logger.debug("Conexión a DCM4CHEE DB cerrada")
    
    def ensure_connection(self) -> bool:
        """Asegura que la conexión esté activa, reconectando si es necesario."""
        with self.lock:
            if self.connection is None or not self.connection.is_connected():
                return self.connect()
            return True
    
    def get_completed_studies(self, since_date: datetime = None) -> List[Dict]:
        """
        Obtiene estudios que están completos (sin actualizaciones recientes).
        
        Un estudio se considera completo si:
        1. Tiene al menos 1 instancia
        2. No ha tenido actualizaciones en los últimos X minutos
        3. Fue creado después de la fecha de inicio configurada
        """
        if not self.ensure_connection():
            return []
        
        if since_date is None:
            since_date = self.start_from_date
        
        # Calcular el umbral de tiempo para considerar estudio completo
        threshold_time = datetime.now() - timedelta(minutes=self.completion_threshold)
        
        query = """
            SELECT 
                s.pk as study_pk,
                s.study_iuid as study_instance_uid,
                s.study_id,
                s.study_datetime,
                s.study_desc,
                s.num_series,
                s.num_instances,
                s.mods_in_study as modality,
                s.created_time,
                s.updated_time,
                p.pk as patient_pk,
                p.pat_id as patient_id,
                p.pat_name as patient_name
            FROM study s
            JOIN patient p ON s.patient_fk = p.pk
            WHERE s.updated_time < %s
              AND s.num_instances > 0
              AND s.created_time >= %s
            ORDER BY s.created_time DESC
        """
        
        with self.lock:
            if not self.ensure_connection():
                return []
                
            try:
                cursor = self.connection.cursor(dictionary=True, buffered=True)
                cursor.execute(query, (threshold_time, since_date))
                studies = cursor.fetchall()
                cursor.close()
                
                logger.debug(f"Encontrados {len(studies)} estudios completos desde {since_date}")
                return studies
                
            except MySQLError as e:
                logger.error(f"Error consultando estudios: {e}")
                return []
    
    def get_study_files(self, study_pk: int) -> List[Dict]:
        """
        Obtiene la lista de archivos DICOM de un estudio.
        
        Retorna lista de diccionarios con:
        - file_path: ruta completa al archivo
        - sop_instance_uid: UID de la instancia
        - series_instance_uid: UID de la serie
        - sop_class_uid: SOP Class UID
        """
        if not self.ensure_connection():
            return []
        
        # En DCM4CHEE 2.x, la estructura es:
        # study -> series -> instance -> files
        # La tabla 'files' contiene las rutas relativas
        query = """
            SELECT 
                f.filepath,
                f.file_size,
                i.sop_iuid as sop_instance_uid,
                i.sop_cuid as sop_class_uid,
                se.series_iuid as series_instance_uid,
                se.modality
            FROM study s
            JOIN series se ON se.study_fk = s.pk
            JOIN instance i ON i.series_fk = se.pk
            JOIN files f ON f.instance_fk = i.pk
            JOIN filesystem fs ON f.filesystem_fk = fs.pk
            WHERE s.pk = %s
            ORDER BY se.series_no, i.inst_no
        """
        
        with self.lock:
            try:
                if not self.ensure_connection():
                    return []
                    
                cursor = self.connection.cursor(dictionary=True, buffered=True)
                cursor.execute(query, (study_pk,))
                files = cursor.fetchall()
                cursor.close()
                
                # Convertir rutas relativas a rutas absolutas (usando el montaje de red)
                result = []
                for f in files:
                    # La ruta en DCM4CHEE es relativa al directorio de archivos
                    # Ejemplo: 2026/1/26/12345.dcm
                    relative_path = f['filepath']
                    
                    # Construir ruta completa usando el montaje de red
                    full_path = self.storage_path / relative_path
                    
                    result.append({
                        'file_path': str(full_path),
                        'relative_path': relative_path,
                        'file_size': f['file_size'],
                        'sop_instance_uid': f['sop_instance_uid'],
                        'sop_class_uid': f['sop_class_uid'],
                        'series_instance_uid': f['series_instance_uid'],
                        'modality': f['modality']
                    })
                
                logger.debug(f"Estudio {study_pk}: {len(result)} archivos encontrados")
                return result
                
            except MySQLError as e:
                logger.error(f"Error obteniendo archivos del estudio {study_pk}: {e}")
                return []
    
    def get_study_by_uid(self, study_instance_uid: str) -> Optional[Dict]:
        """Obtiene información de un estudio por su Study Instance UID."""
        if not self.ensure_connection():
            return None
        
        query = """
            SELECT 
                s.pk as study_pk,
                s.study_iuid as study_instance_uid,
                s.study_id,
                s.study_datetime,
                s.study_desc,
                s.num_series,
                s.num_instances,
                s.mods_in_study as modality,
                s.created_time,
                s.updated_time,
                p.pk as patient_pk,
                p.pat_id as patient_id,
                p.pat_name as patient_name
            FROM study s
            JOIN patient p ON s.patient_fk = p.pk
            WHERE s.study_iuid = %s
        """
        
        with self.lock:
            try:
                if not self.ensure_connection():
                    return None
                    
                cursor = self.connection.cursor(dictionary=True, buffered=True)
                cursor.execute(query, (study_instance_uid,))
                study = cursor.fetchone()
                cursor.close()
                return study
                
            except MySQLError as e:
                logger.error(f"Error buscando estudio {study_instance_uid}: {e}")
                return None
    
    def is_study_complete(self, study_pk: int) -> bool:
        """
        Verifica si un estudio está completo.
        
        Un estudio está completo si no ha tenido actualizaciones
        en los últimos X minutos (configurable).
        """
        if not self.ensure_connection():
            return False
        
        threshold_time = datetime.now() - timedelta(minutes=self.completion_threshold)
        
        query = """
            SELECT updated_time, num_instances
            FROM study
            WHERE pk = %s
        """
        
        with self.lock:
            try:
                if not self.ensure_connection():
                    return False
                    
                cursor = self.connection.cursor(dictionary=True, buffered=True)
                cursor.execute(query, (study_pk,))
                result = cursor.fetchone()
                cursor.close()
                
                if result:
                    is_old_enough = result['updated_time'] < threshold_time
                    has_instances = result['num_instances'] > 0
                    return is_old_enough and has_instances
                
                return False
                
            except MySQLError as e:
                logger.error(f"Error verificando estudio {study_pk}: {e}")
                return False
    
    def get_studies_in_progress(self) -> List[Dict]:
        """
        Obtiene estudios que aún están recibiendo imágenes.
        (Han sido actualizados recientemente)
        """
        if not self.ensure_connection():
            return []
        
        threshold_time = datetime.now() - timedelta(minutes=self.completion_threshold)
        
        query = """
            SELECT 
                s.pk as study_pk,
                s.study_iuid as study_instance_uid,
                s.study_desc,
                s.num_instances,
                s.mods_in_study as modality,
                s.updated_time,
                p.pat_id as patient_id,
                p.pat_name as patient_name,
                TIMESTAMPDIFF(SECOND, s.updated_time, NOW()) as seconds_since_update
            FROM study s
            JOIN patient p ON s.patient_fk = p.pk
            WHERE s.updated_time >= %s
              AND s.created_time >= %s
            ORDER BY s.updated_time DESC
        """
        
        with self.lock:
            try:
                if not self.ensure_connection():
                    return []
                    
                cursor = self.connection.cursor(dictionary=True, buffered=True)
                cursor.execute(query, (threshold_time, self.start_from_date))
                studies = cursor.fetchall()
                cursor.close()
                return studies
                
            except MySQLError as e:
                logger.error(f"Error obteniendo estudios en progreso: {e}")
                return []
    
    def get_statistics(self) -> Dict:
        """Obtiene estadísticas generales de DCM4CHEE."""
        if not self.ensure_connection():
            return {}
        
        stats = {}
        
        with self.lock:
            try:
                if not self.ensure_connection():
                    return {}
                    
                cursor = self.connection.cursor(dictionary=True, buffered=True)
                
                # Total de estudios desde fecha de inicio
                cursor.execute("""
                    SELECT COUNT(*) as total 
                    FROM study 
                    WHERE created_time >= %s
                """, (self.start_from_date,))
                stats['total_studies'] = cursor.fetchone()['total']
                
                # Estudios de hoy
                today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
                cursor.execute("""
                    SELECT COUNT(*) as total 
                    FROM study 
                    WHERE created_time >= %s
                """, (today,))
                stats['studies_today'] = cursor.fetchone()['total']
                
                # Total de instancias
                cursor.execute("""
                    SELECT SUM(num_instances) as total 
                    FROM study 
                    WHERE created_time >= %s
                """, (self.start_from_date,))
                result = cursor.fetchone()
                stats['total_instances'] = result['total'] or 0
                
                cursor.close()
                
            except MySQLError as e:
                logger.error(f"Error obteniendo estadísticas: {e}")
        
        return stats


def test_connection():
    """Función de prueba para verificar conexión."""
    from pathlib import Path
    
    config = configparser.ConfigParser()
    config_path = Path(__file__).parent / 'config.ini'
    config.read(str(config_path))
    
    connector = DCM4CHEEConnector(config)
    
    if connector.connect():
        print("[OK] Conexión exitosa a DCM4CHEE")
        
        # Obtener estadísticas
        stats = connector.get_statistics()
        print(f"  - Total estudios: {stats.get('total_studies', 'N/A')}")
        print(f"  - Estudios hoy: {stats.get('studies_today', 'N/A')}")
        print(f"  - Total instancias: {stats.get('total_instances', 'N/A')}")
        
        # Obtener estudios en progreso
        in_progress = connector.get_studies_in_progress()
        print(f"  - Estudios en progreso: {len(in_progress)}")
        
        # Obtener estudios completados
        completed = connector.get_completed_studies()
        print(f"  - Estudios completados: {len(completed)}")
        
        if completed:
            print("\n  Últimos 5 estudios completados:")
            for study in completed[:5]:
                print(f"    - {study['patient_name']} | {study['modality']} | {study['num_instances']} imgs")
        
        connector.disconnect()
    else:
        print("[X] No se pudo conectar a DCM4CHEE")


if __name__ == '__main__':
    logging.basicConfig(level=logging.DEBUG)
    test_connection()
