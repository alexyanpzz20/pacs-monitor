#!/usr/bin/env python3
"""
DCM4CHEE Extractor - Windows Service Wrapper

Permite ejecutar el extractor como servicio de Windows que:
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


class DCM4CHEExtractorService(win32serviceutil.ServiceFramework):
    """Servicio de Windows para DCM4CHEE Extractor."""
    
    _svc_name_ = "DCM4CHEExtractorService"
    _svc_display_name_ = "DCM4CHEE Study Extractor Service"
    _svc_description_ = "Extrae estudios de DCM4CHEE y los reenvía a otro nodo PACS"
    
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
        self.logger = logging.getLogger('DCM4CHEExtractorService')
    
    def SvcStop(self):
        """Detiene el servicio."""
        self.logger.info("Deteniendo servicio DCM4CHEE Extractor...")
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
        self.logger.info("Iniciando servicio DCM4CHEE Extractor...")
        
        try:
            self.main()
        except Exception as e:
            self.logger.error(f"Error fatal en el servicio: {e}")
            servicemanager.LogErrorMsg(f"Error: {e}")
    
    def main(self):
        """Función principal del servicio."""
        import subprocess
        
        # Detectar el intÃ©rprete de Python correcto
        python_exe = sys.executable
        
        # Si estamos corriendo bajo pythonservice.exe, necesitamos encontrar python.exe
        if "pythonservice" in python_exe.lower():
            # Intentar encontrar python.exe en el mismo directorio
            python_dir = os.path.dirname(python_exe)
            candidate = os.path.join(python_dir, "python.exe")
            if os.path.exists(candidate):
                python_exe = candidate
            else:
                # Fallback: confiar en el PATH
                python_exe = "python"
        
        script_path = SERVICE_DIR / 'main.py'
        
        self.logger.info(f"Ejecutando: {python_exe} {script_path}")
        
        # Archivo de log para el proceso hijo
        child_log = SERVICE_DIR / 'logs' / 'service_child.log'
        self.child_log_file = open(child_log, 'a', encoding='utf-8')
        
        # Iniciar el proceso CON dashboard web
        process = subprocess.Popen(
            [python_exe, str(script_path)],
            cwd=str(SERVICE_DIR),
            stdout=self.child_log_file,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        self.logger.info(f"Log del proceso hijo: {child_log}")
        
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
                time.sleep(5)
                process = subprocess.Popen(
                    [python_exe, str(script_path)],
                    cwd=str(SERVICE_DIR),
                    stdout=self.child_log_file,
                    stderr=subprocess.STDOUT,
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
        
        if hasattr(self, 'child_log_file'):
            self.child_log_file.close()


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
        ['sc', 'query', 'DCM4CHEExtractorService'],
        capture_output=True,
        text=True
    )
    print(result.stdout)
    if result.returncode != 0:
        print("El servicio no está instalado.")


def print_help():
    """Imprime ayuda de uso."""
    print("""
╔══════════════════════════════════════════════════════════════════════╗
║         DCM4CHEE EXTRACTOR - Windows Service Manager                 ║
╠══════════════════════════════════════════════════════════════════════╣
║                                                                      ║
║  Comandos disponibles:                                               ║
║                                                                      ║
║    install   - Instalar el servicio (requiere admin)                 ║
║    start     - Iniciar el servicio                                   ║
║    stop      - Detener el servicio                                   ║
║    restart   - Reiniciar el servicio                                 ║
║    remove    - Eliminar el servicio (requiere admin)                 ║
║    status    - Ver estado del servicio                               ║
║                                                                      ║
║  Ejemplos:                                                           ║
║    python windows_service.py install                                 ║
║    python windows_service.py start                                   ║
║                                                                      ║
║  NOTA: Los comandos install y remove requieren ejecutar              ║
║        como Administrador.                                           ║
║                                                                      ║
║  Para ejecutar con dashboard (recomendado en desarrollo):            ║
║    python main.py                                                    ║
║                                                                      ║
╚══════════════════════════════════════════════════════════════════════╝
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
        win32serviceutil.HandleCommandLine(DCM4CHEExtractorService)
    else:
        win32serviceutil.HandleCommandLine(DCM4CHEExtractorService)
