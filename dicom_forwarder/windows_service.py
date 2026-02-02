#!/usr/bin/env python3
"""
DICOM Forwarder - Windows Service Wrapper

Permite ejecutar el DICOM Forwarder como servicio de Windows que:
- Inicia automáticamente al encender el equipo
- Se ejecuta en segundo plano
- Se reinicia automáticamente si falla

Uso:
    python windows_service.py install    # Instalar servicio
    python windows_service.py start      # Iniciar servicio
    python windows_service.py stop       # Detener servicio
    python windows_service.py remove     # Eliminar servicio
    python windows_service.py status     # Ver estado
"""

import os
import sys
import time
import logging
from pathlib import Path

# Agregar directorio actual al path
SERVICE_DIR = Path(__file__).parent.absolute()
sys.path.insert(0, str(SERVICE_DIR))

try:
    import win32serviceutil
    import win32service
    import win32event
    import servicemanager
    import socket
except ImportError:
    print("ERROR: pywin32 no está instalado.")
    print("Ejecuta: pip install pywin32")
    print("Luego ejecuta: python -m pywin32_postinstall -install")
    sys.exit(1)


class DicomForwarderService(win32serviceutil.ServiceFramework):
    """Servicio de Windows para DICOM Forwarder."""
    
    _svc_name_ = "DicomForwarderService"
    _svc_display_name_ = "DICOM Forwarder Service"
    _svc_description_ = "Servicio de reenvío de estudios DICOM con reintentos automáticos"
    
    def __init__(self, args):
        win32serviceutil.ServiceFramework.__init__(self, args)
        self.stop_event = win32event.CreateEvent(None, 0, 0, None)
        self.running = True
        
        # Configurar logging para el servicio
        self.setup_service_logging()
    
    def setup_service_logging(self):
        """Configura logging específico para el servicio."""
        log_dir = SERVICE_DIR / 'logs'
        log_dir.mkdir(parents=True, exist_ok=True)
        
        log_file = log_dir / 'service.log'
        
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s | %(levelname)-8s | %(message)s',
            handlers=[
                logging.FileHandler(str(log_file), encoding='utf-8'),
            ]
        )
        self.logger = logging.getLogger('DicomForwarderService')
    
    def SvcStop(self):
        """Detiene el servicio."""
        self.logger.info("Deteniendo servicio DICOM Forwarder...")
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        win32event.SetEvent(self.stop_event)
        self.running = False
    
    def SvcDoRun(self):
        """Ejecuta el servicio."""
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STARTED,
            (self._svc_name_, '')
        )
        self.logger.info("Iniciando servicio DICOM Forwarder...")
        
        try:
            self.main()
        except Exception as e:
            self.logger.error(f"Error fatal en el servicio: {e}")
            servicemanager.LogErrorMsg(f"Error: {e}")
    
    def main(self):
        """Función principal del servicio."""
        import subprocess
        
        python_exe = sys.executable
        script_path = SERVICE_DIR / 'dicom_forwarder.py'
        
        self.logger.info(f"Ejecutando: {python_exe} {script_path}")
        
        # Iniciar el proceso
        process = subprocess.Popen(
            [python_exe, str(script_path)],
            cwd=str(SERVICE_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        
        self.logger.info(f"Proceso iniciado con PID: {process.pid}")
        
        # Esperar hasta que se solicite detener
        while self.running:
            rc = win32event.WaitForSingleObject(self.stop_event, 1000)
            if rc == win32event.WAIT_OBJECT_0:
                break
            
            # Verificar si el proceso sigue vivo
            if process.poll() is not None:
                self.logger.warning("El proceso terminó inesperadamente. Reiniciando...")
                time.sleep(5)
                process = subprocess.Popen(
                    [python_exe, str(script_path)],
                    cwd=str(SERVICE_DIR),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW
                )
                self.logger.info(f"Proceso reiniciado con PID: {process.pid}")
        
        # Detener el proceso
        self.logger.info("Terminando proceso...")
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
        
        self.logger.info("Servicio detenido correctamente.")


def check_admin():
    """Verifica si se está ejecutando como administrador."""
    try:
        import ctypes
        return ctypes.windll.shell32.IsUserAnAdmin()
    except:
        return False


def print_status():
    """Imprime el estado del servicio."""
    import subprocess
    result = subprocess.run(
        ['sc', 'query', 'DicomForwarderService'],
        capture_output=True,
        text=True
    )
    print(result.stdout)
    if result.returncode != 0:
        print("El servicio no está instalado.")


def print_help():
    """Imprime ayuda de uso."""
    print("""
╔══════════════════════════════════════════════════════════════════╗
║           DICOM Forwarder - Windows Service Manager              ║
╠══════════════════════════════════════════════════════════════════╣
║                                                                  ║
║  Comandos disponibles:                                           ║
║                                                                  ║
║    install   - Instalar el servicio (requiere admin)             ║
║    start     - Iniciar el servicio                               ║
║    stop      - Detener el servicio                               ║
║    restart   - Reiniciar el servicio                             ║
║    remove    - Eliminar el servicio (requiere admin)             ║
║    status    - Ver estado del servicio                           ║
║                                                                  ║
║  Ejemplos:                                                       ║
║    python windows_service.py install                             ║
║    python windows_service.py start                               ║
║                                                                  ║
║  NOTA: Los comandos install y remove requieren ejecutar          ║
║        como Administrador.                                       ║
║                                                                  ║
╚══════════════════════════════════════════════════════════════════╝
""")


if __name__ == '__main__':
    if len(sys.argv) == 1:
        print_help()
    elif sys.argv[1] == 'status':
        print_status()
    elif sys.argv[1] in ['install', 'remove']:
        if not check_admin():
            print("ERROR: Este comando requiere permisos de Administrador.")
            print("Ejecuta el script como Administrador.")
            sys.exit(1)
        win32serviceutil.HandleCommandLine(DicomForwarderService)
    else:
        win32serviceutil.HandleCommandLine(DicomForwarderService)
