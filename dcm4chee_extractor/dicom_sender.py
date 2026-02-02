#!/usr/bin/env python3
"""
DICOM Sender - Cliente SCU para Reenvío con Routing por Modalidad

Envía estudios DICOM al nodo destino usando C-STORE.
Soporta:
- Routing por modalidad (CT/MR a un nodo, el resto a otro)
- Múltiples Transfer Syntaxes
- Manejo de errores
"""

import os
import logging
import traceback
from pathlib import Path
from typing import List, Dict, Tuple, Optional
import configparser

from pydicom import dcmread
from pydicom.uid import (
    ExplicitVRLittleEndian,
    ImplicitVRLittleEndian,
    ExplicitVRBigEndian,
    DeflatedExplicitVRLittleEndian,
    JPEGBaseline8Bit,
    JPEGExtended12Bit,
    JPEGLossless,
    JPEGLosslessSV1,
    JPEGLSLossless,
    JPEGLSNearLossless,
    JPEG2000Lossless,
    JPEG2000,
    RLELossless,
)
from pynetdicom import AE, evt, StoragePresentationContexts
from pynetdicom.sop_class import Verification

logger = logging.getLogger('DCM4CHEExtractor')

# Transfer Syntaxes soportados
TRANSFER_SYNTAXES = [
    ExplicitVRLittleEndian,
    ImplicitVRLittleEndian,
    ExplicitVRBigEndian,
    DeflatedExplicitVRLittleEndian,
    JPEGBaseline8Bit,
    JPEGExtended12Bit,
    JPEGLossless,
    JPEGLosslessSV1,
    JPEGLSLossless,
    JPEGLSNearLossless,
    JPEG2000Lossless,
    JPEG2000,
    RLELossless,
]


class DicomSender:
    """Cliente DICOM SCU para envío de estudios con routing por modalidad."""
    
    def __init__(self, config: configparser.ConfigParser):
        self.config = config
        
        # Configuración del destino por defecto
        self.default_dest = {
            'ae_title': config.get('DESTINATION', 'ae_title'),
            'host': config.get('DESTINATION', 'host'),
            'port': config.getint('DESTINATION', 'port')
        }
        
        # Configuración del sender
        self.sender_ae = config.get('SENDER', 'ae_title')
        self.timeout = config.getint('SENDER', 'timeout', fallback=30)
        
        # Cargar routing por modalidad
        self.routing = self._load_routing()
        
        if self.routing:
            logger.info("[CFG] Routing por modalidad configurado:")
            for mod, dest in self.routing.items():
                logger.info(f"   {mod} -> {dest['ae_title']}@{dest['host']}:{dest['port']}")
        
        if self.default_dest:
            logger.info(f"   DEFAULT -> {self.default_dest['ae_title']}@{self.default_dest['host']}:{self.default_dest['port']}")
        else:
            logger.warning("   [!] No hay destino por defecto configurado")
    
    def _create_ae(self) -> AE:
        """Crea una instancia de AE con los timeouts configurados."""
        ae = AE(ae_title=self.sender_ae)
        # Configurar timeouts para evitar hangs si el destino (Conquest) se cuelga
        ae.network_timeout = self.timeout
        ae.acse_timeout = self.timeout
        ae.dimse_timeout = self.timeout
        return ae

    def _load_routing(self) -> Dict[str, Dict]:
        """Carga la configuración de routing por modalidad."""
        routing = {}
        
        if not self.config.has_section('ROUTING'):
            return routing
        
        for modality, value in self.config.items('ROUTING'):
            # Ignorar comentarios y claves vacías
            if modality.startswith('#') or not value or ',' not in value:
                continue
            
            modality = modality.upper()
            parts = value.split(',')
            
            if len(parts) >= 3:
                routing[modality] = {
                    'ae_title': parts[0].strip(),
                    'host': parts[1].strip(),
                    'port': int(parts[2].strip())
                }
        
        return routing
    
    def get_destination(self, modality: str) -> Dict:
        """Obtiene el destino para una modalidad específica."""
        modality = modality.upper().strip() if modality else ''
        
        # Buscar en routing
        if modality in self.routing:
            return self.routing[modality]
        
        # Usar destino por defecto
        return self.default_dest
    
    def get_all_destinations(self) -> List[Dict]:
        """Obtiene todos los destinos configurados (para testing)."""
        destinations = [self.default_dest]
        for dest in self.routing.values():
            if dest not in destinations:
                destinations.append(dest)
        return destinations
    
    def test_connection(self, dest: Dict = None) -> Tuple[bool, str]:
        """
        Prueba la conexión a un nodo usando C-ECHO.
        
        Args:
            dest: Destino a probar. Si es None, prueba el destino por defecto.
        
        Returns:
            (success, message)
        """
        if dest is None:
            dest = self.default_dest
        
        ae = self._create_ae()
        ae.add_requested_context(Verification)
        
        assoc = None
        try:
            logger.debug(f"Probando conexión a {dest['ae_title']}@{dest['host']}:{dest['port']}")
            
            assoc = ae.associate(
                dest['host'], 
                dest['port'], 
                ae_title=dest['ae_title'],
                max_pdu=16382
            )
            
            if assoc.is_established:
                status = assoc.send_c_echo()
                
                if status and status.Status == 0x0000:
                    msg = f"[OK] Conexión exitosa a {dest['ae_title']}"
                    logger.info(msg)
                    return True, msg
                else:
                    msg = f"C-ECHO falló con status: 0x{status.Status:04X}" if status else "No se recibió respuesta"
                    logger.warning(msg)
                    return False, msg
            else:
                if assoc.is_rejected:
                    msg = f"Conexión rechazada por {dest['ae_title']}"
                elif assoc.is_aborted:
                    msg = f"Conexión abortada por {dest['ae_title']}"
                else:
                    msg = f"No se pudo establecer conexión con {dest['ae_title']}"
                logger.warning(msg)
                return False, msg
                
        except ConnectionRefusedError:
            msg = f"Conexión rechazada: {dest['host']}:{dest['port']} no responde"
            logger.error(msg)
            return False, msg
        except TimeoutError:
            msg = f"Timeout conectando a {dest['host']}:{dest['port']}"
            logger.error(msg)
            return False, msg
        except Exception as e:
            msg = f"Error: {type(e).__name__}: {e}"
            logger.error(msg)
            return False, msg
        finally:
            if assoc and assoc.is_alive:
                assoc.release()
    
    def test_all_connections(self) -> Dict[str, Tuple[bool, str]]:
        """Prueba conexión a todos los destinos configurados."""
        results = {}
        
        # Probar destino por defecto
        success, msg = self.test_connection(self.default_dest)
        results['DEFAULT'] = (success, msg)
        
        # Probar destinos de routing
        tested_hosts = {f"{self.default_dest['host']}:{self.default_dest['port']}"}
        
        for modality, dest in self.routing.items():
            host_key = f"{dest['host']}:{dest['port']}"
            if host_key not in tested_hosts:
                success, msg = self.test_connection(dest)
                results[f"{modality} ({dest['ae_title']})"] = (success, msg)
                tested_hosts.add(host_key)
        
        return results
    
    def send_study_batch(self, files: List[Dict], study_info: Dict = None,
                         progress_callback=None) -> Tuple[bool, int, int, str]:
        """
        Envía un estudio usando una única asociación para todos los archivos.
        Usa routing por modalidad para determinar el destino.
        """
        if not files:
            return False, 0, 0, "No hay archivos para enviar"
        
        total = len(files)
        sent = 0
        failed = 0
        last_error = ""
        
        patient_name = study_info.get('patient_name', 'N/A') if study_info else 'N/A'
        modality = study_info.get('modality', 'N/A') if study_info else 'N/A'
        
        # Obtener destino según modalidad
        dest = self.get_destination(modality)
        
        logger.info(f">> Enviando estudio: {patient_name} | {modality} | {total} archivos")
        logger.info(f"   -> Destino: {dest['ae_title']}@{dest['host']}:{dest['port']}")
        
        ae = self._create_ae()
        
        # Agregar todos los contextos de presentación estándar
        ae.requested_contexts = StoragePresentationContexts
        
        assoc = None
        try:
            assoc = ae.associate(
                dest['host'],
                dest['port'],
                ae_title=dest['ae_title'],
                max_pdu=16382
            )
            
            if not assoc.is_established:
                if assoc.is_rejected:
                    return False, 0, total, f"Conexión rechazada por {dest['ae_title']}"
                elif assoc.is_aborted:
                    return False, 0, total, f"Conexión abortada por {dest['ae_title']}"
                else:
                    return False, 0, total, f"No se pudo conectar a {dest['ae_title']}"
            
            for i, file_info in enumerate(files):
                file_path = file_info.get('file_path') or file_info.get('filepath')
                
                if not file_path or not os.path.exists(file_path):
                    logger.warning(f"  Archivo no encontrado: {file_path}")
                    failed += 1
                    continue
                
                try:
                    ds = dcmread(file_path)
                    status = assoc.send_c_store(ds)
                    
                    if status and status.Status in [0x0000, 0xB000, 0xB007, 0xB006]:
                        sent += 1
                    else:
                        failed += 1
                        status_hex = f"0x{status.Status:04X}" if status else "None"
                        last_error = f"Status {status_hex}"
                        logger.debug(f"  [X] Archivo {i+1} falló: {last_error}")
                        
                except Exception as e:
                    failed += 1
                    last_error = str(e)
                    logger.debug(f"  [X] Error en archivo {i+1}: {e}")
                
                if progress_callback:
                    progress_callback(i + 1, total)
            
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
            logger.error(f"Error en envío batch: {last_error}")
            return False, sent, total - sent, last_error
        finally:
            if assoc and assoc.is_alive:
                assoc.release()
        
        if failed == 0:
            logger.info(f"  [OK] Estudio enviado a {dest['ae_title']}: {sent}/{total} archivos")
            return True, sent, failed, ""
        elif sent > 0:
            logger.warning(f"  [!] Estudio parcialmente enviado: {sent}/{total}, {failed} fallidos")
            return False, sent, failed, last_error
        else:
            logger.error(f"  [X] Estudio falló completamente: {last_error}")
            return False, sent, failed, last_error
    
    def send_file(self, file_path: str, modality: str = None) -> Tuple[bool, int, str]:
        """
        Envía un archivo DICOM al destino apropiado.
        
        Args:
            file_path: Ruta al archivo DICOM
            modality: Modalidad para routing (si no se provee, se lee del archivo)
        
        Returns:
            (success, status_code, message)
        """
        if not os.path.exists(file_path):
            return False, 0xFFFF, f"Archivo no encontrado: {file_path}"
        
        try:
            ds = dcmread(file_path)
        except Exception as e:
            return False, 0xFFFF, f"Error leyendo archivo DICOM: {e}"
        
        # Obtener modalidad si no se proveyó
        if modality is None:
            modality = getattr(ds, 'Modality', '')
        
        # Obtener destino según modalidad
        dest = self.get_destination(modality)
        
        ae = self._create_ae()
        
        # Agregar contexto para este SOP Class
        sop_class_uid = ds.SOPClassUID
        ae.add_requested_context(sop_class_uid, TRANSFER_SYNTAXES)
        
        assoc = None
        try:
            assoc = ae.associate(
                dest['host'],
                dest['port'],
                ae_title=dest['ae_title'],
                max_pdu=16382
            )
            
            if assoc.is_established:
                status = assoc.send_c_store(ds)
                
                if status:
                    status_code = status.Status
                    
                    if status_code == 0x0000:
                        return True, status_code, f"Enviado a {dest['ae_title']}"
                    elif status_code in [0xB000, 0xB007, 0xB006]:
                        return True, status_code, f"Enviado con advertencia: 0x{status_code:04X}"
                    else:
                        error_comment = ""
                        if hasattr(status, 'ErrorComment') and status.ErrorComment:
                            error_comment = f" - {status.ErrorComment}"
                        return False, status_code, f"Rechazado: 0x{status_code:04X}{error_comment}"
                else:
                    return False, 0xFFFF, "No se recibió respuesta del servidor"
            else:
                if assoc.is_rejected:
                    return False, 0xFFFF, f"Conexión rechazada por {dest['ae_title']}"
                elif assoc.is_aborted:
                    return False, 0xFFFF, f"Conexión abortada por {dest['ae_title']}"
                else:
                    return False, 0xFFFF, f"No se pudo conectar a {dest['ae_title']}"
                    
        except ConnectionRefusedError:
            return False, 0xFFFF, f"Conexión rechazada: {dest['host']}:{dest['port']}"
        except TimeoutError:
            return False, 0xFFFF, f"Timeout de conexión"
        except Exception as e:
            return False, 0xFFFF, f"{type(e).__name__}: {e}"
        finally:
            if assoc and assoc.is_alive:
                assoc.release()


def test_echo():
    """Función de prueba para verificar conexión a todos los destinos."""
    config = configparser.ConfigParser()
    config_path = Path(__file__).parent / 'config.ini'
    config.read(str(config_path))
    
    sender = DicomSender(config)
    
    print("\n[TEST] Probando conexiones a todos los destinos...\n")
    
    results = sender.test_all_connections()
    
    all_ok = True
    for name, (success, message) in results.items():
        status = "[OK]" if success else "[X]"
        print(f"  {status} {name}: {message}")
        if not success:
            all_ok = False
    
    return all_ok


if __name__ == '__main__':
    logging.basicConfig(level=logging.DEBUG)
    test_echo()
