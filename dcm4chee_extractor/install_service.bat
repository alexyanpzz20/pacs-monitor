@echo off
chcp 65001 > nul
title DCM4CHEE Study Extractor - Instalador

echo.
echo ╔══════════════════════════════════════════════════════════════════╗
echo ║       DCM4CHEE STUDY EXTRACTOR - INSTALADOR DE SERVICIO          ║
echo ╚══════════════════════════════════════════════════════════════════╝
echo.

:: Verificar si se ejecuta como administrador
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Este script requiere permisos de Administrador.
    echo.
    echo Por favor, haz clic derecho y selecciona "Ejecutar como administrador"
    echo.
    pause
    exit /b 1
)

cd /d "%~dp0"

echo [1/6] Verificando instalación de Python...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python no está instalado o no está en el PATH.
    pause
    exit /b 1
)
echo       Python encontrado.
echo.

echo [2/6] Instalando dependencias...
pip install -r requirements.txt --quiet
if %errorlevel% neq 0 (
    echo [ERROR] Error instalando dependencias.
    pause
    exit /b 1
)
echo       Dependencias instaladas.
echo.

echo [3/6] Instalando post-install de pywin32...
python -m pywin32_postinstall -install -quiet >nul 2>&1
echo       pywin32 configurado.
echo.

echo [4/6] Instalando servicio de Windows...
python windows_service.py --startup=auto install
if %errorlevel% neq 0 (
    echo [ADVERTENCIA] El servicio ya podría estar instalado. Actualizando...
    python windows_service.py update
)
echo       Servicio instalado.
echo.

echo [5/6] Configurando inicio automático...
sc config DCM4CHEExtractorService start=auto >nul 2>&1
echo       Inicio automático configurado.
echo.

echo [6/6] Iniciando servicio...
python windows_service.py start
if %errorlevel% neq 0 (
    echo [ADVERTENCIA] No se pudo iniciar el servicio.
    echo              Verifica la configuración en config.ini
) else (
    echo       Servicio iniciado.
)
echo.

echo ╔══════════════════════════════════════════════════════════════════╗
echo ║                    INSTALACIÓN COMPLETADA                        ║
echo ╠══════════════════════════════════════════════════════════════════╣
echo ║                                                                  ║
echo ║  El servicio está configurado para:                              ║
echo ║    - Iniciar automáticamente al encender Windows                 ║
echo ║    - Correr en segundo plano                                     ║
echo ║                                                                  ║
echo ║  Comandos útiles:                                                ║
echo ║    python windows_service.py status   - Ver estado               ║
echo ║    python windows_service.py stop     - Detener                  ║
echo ║    python windows_service.py start    - Iniciar                  ║
echo ║    python windows_service.py restart  - Reiniciar                ║
echo ║                                                                  ║
echo ║  Dashboard (modo consola): python main.py                        ║
echo ║  Dashboard URL: http://localhost:5081                            ║
echo ║                                                                  ║
echo ╚══════════════════════════════════════════════════════════════════╝
echo.

:: Mostrar estado actual
echo Estado actual del servicio:
python windows_service.py status

pause
