#!/usr/bin/env python3
"""
DCM4CHEE Study Extractor - Main Application

Extrae estudios de DCM4CHEE PACS y los reenvía a otro nodo DICOM.
Incluye:
- Extracción continua de estudios completados
- Control de duplicados
- Reintentos automáticos
- Dashboard web

Uso:
    python main.py                    # Ejecutar normalmente
    python main.py --dry-run          # Simular sin enviar
    python main.py --extract-once     # Ejecutar una vez y salir
    python main.py --test             # Probar conexiones
"""

import os
import sys
import signal
import logging
import argparse
import configparser
from datetime import datetime
from pathlib import Path
from threading import Event

# Directorio de la aplicación
APP_DIR = Path(__file__).parent.absolute()
sys.path.insert(0, str(APP_DIR))

# Importar componentes
from extraction_engine import ExtractionEngine
from web_dashboard import start_dashboard_thread


def setup_logging(config: configparser.ConfigParser) -> logging.Logger:
    """Configura el sistema de logging."""
    log_dir = APP_DIR / 'logs'
    log_dir.mkdir(parents=True, exist_ok=True)
    
    log_file = log_dir / f"extractor_{datetime.now().strftime('%Y%m%d')}.log"
    log_level = config.get('LOGGING', 'log_level', fallback='INFO')
    level = getattr(logging, log_level.upper(), logging.INFO)
    
    logger = logging.getLogger('DCM4CHEExtractor')
    logger.setLevel(level)
    
    # Evitar handlers duplicados
    if logger.handlers:
        return logger
    
    # Formato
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


def load_config() -> configparser.ConfigParser:
    """Carga la configuración."""
    config_path = APP_DIR / 'config.ini'
    
    if not config_path.exists():
        print(f"ERROR: No se encontró {config_path}")
        print("Por favor, crea el archivo config.ini antes de ejecutar.")
        sys.exit(1)
    
    config = configparser.ConfigParser()
    config.read(str(config_path), encoding='utf-8')
    
    return config


def print_banner():
    """Imprime el banner de la aplicación."""
    try:
        banner = """
======================================================================
          DCM4CHEE STUDY EXTRACTOR & FORWARDER                     
                                                                    
   Extrae estudios de DCM4CHEE y los reenvía a otro nodo PACS      
======================================================================
        """
        print(banner)
    except Exception:
        print("DCM4CHEE STUDY EXTRACTOR STARTED")


def main():
    """Función principal."""
    parser = argparse.ArgumentParser(
        description='DCM4CHEE Study Extractor & Forwarder'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Simular extracción sin enviar estudios'
    )
    parser.add_argument(
        '--extract-once',
        action='store_true',
        help='Ejecutar una extracción y salir'
    )
    parser.add_argument(
        '--test',
        action='store_true',
        help='Probar conexiones y salir'
    )
    parser.add_argument(
        '--no-dashboard',
        action='store_true',
        help='No iniciar el dashboard web'
    )
    
    args = parser.parse_args()
    
    print_banner()
    
    # Cargar configuración
    config = load_config()
    
    # Configurar logging
    logger = setup_logging(config)
    
    logger.info("=" * 60)
    logger.info("INICIANDO DCM4CHEE STUDY EXTRACTOR")
    logger.info("=" * 60)
    
    # Crear motor de extracción
    engine = ExtractionEngine(config, APP_DIR)
    
    # Modo test: solo probar conexiones
    if args.test:
        logger.info("Modo TEST: Probando conexiones...")
        
        # Probar DCM4CHEE
        print("\n[?] Probando conexión a DCM4CHEE...")
        if engine.connector.connect():
            print("[OK] DCM4CHEE: Conexión exitosa")
            stats = engine.connector.get_statistics()
            print(f"   - Estudios desde inicio: {stats.get('total_studies', 'N/A')}")
            print(f"   - Estudios hoy: {stats.get('studies_today', 'N/A')}")
            engine.connector.disconnect()
        else:
            print("[X] DCM4CHEE: No se pudo conectar")
        
        # Probar destino
        print("\n[?] Probando conexión al nodo destino...")
        success, msg = engine.sender.test_connection()
        if success:
            print(f"[OK] Destino: {msg}")
        else:
            print(f"[X] Destino: {msg}")
        
        return
    
    # Modo dry-run o extract-once
    if args.dry_run or args.extract_once:
        logger.info(f"Modo: {'DRY-RUN' if args.dry_run else 'EXTRACT-ONCE'}")
        
        result = engine.extract_once(dry_run=args.dry_run)
        
        if 'error' in result:
            logger.error(f"Error: {result['error']}")
            return
        
        print("\n" + "=" * 60)
        print("RESULTADOS DE LA EXTRACCIÓN")
        print("=" * 60)
        print(f"Estudios encontrados: {result['found']}")
        print(f"Estudios omitidos:    {result['skipped']}")
        
        if args.dry_run:
            print(f"Estudios a enviar:    {result['would_send']}")
        else:
            print(f"Estudios enviados:    {result['sent']}")
            print(f"Estudios fallidos:    {result['failed']}")
        
        if result.get('studies'):
            print("\nDetalle de estudios:")
            for s in result['studies']:
                print(f"  - {s['patient_name']} | {s['modality']} | {s['files_found']} archivos")
        
        return
    
    # Modo normal: ejecución continua
    stop_event = Event()
    
    def signal_handler(signum, frame):
        logger.info("\n[!] Señal de terminación recibida...")
        stop_event.set()
        engine.stop()
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # Iniciar dashboard web
    if config.getboolean('DASHBOARD', 'enabled', fallback=True) and not args.no_dashboard:
        dashboard_thread = start_dashboard_thread(engine, config, APP_DIR)
        # Log de inicio del dashboard
        host = config.get('DASHBOARD', 'host', fallback='0.0.0.0')
        port = config.getint('DASHBOARD', 'port', fallback=5081)
        logger.info(f"[WEB] Dashboard disponible en http://localhost:{port}")
    
    # Iniciar motor de extraccion
    engine.start()
    
    logger.info("")
    logger.info("Presiona Ctrl+C para detener...")
    logger.info("")
    
    # Mantener el programa corriendo
    try:
        while not stop_event.is_set():
            stop_event.wait(timeout=1)
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
        logger.info("Aplicación finalizada.")


if __name__ == '__main__':
    main()
