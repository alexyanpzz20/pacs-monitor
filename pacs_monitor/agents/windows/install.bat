@echo off
REM ============================================================
REM PACS Monitor - Windows Agent Installer
REM Para Windows con gateway para reenviar metricas
REM ============================================================

setlocal enabledelayedexpansion

echo ==========================================
echo    PACS Monitor - Windows Agent Installer
echo ==========================================
echo.

REM Verificar parametros
if "%~1"=="" (
    echo USO: install.bat API_KEY SERVER_URL [GATEWAY]
    echo.
    echo Ejemplos:
    echo   Solo agente:               install.bat abc123 https://mi-app.onrender.com
    echo   Agente usando gateway:     install.bat abc123 http://192.168.1.100:8080
    echo   Agente + Gateway server:   install.bat abc123 https://mi-app.onrender.com GATEWAY
    echo.
    echo Parametros:
    echo   API_KEY    = Clave API de la institucion
    echo   SERVER_URL = URL del servidor central o del gateway local
    echo   GATEWAY    = Agregar "GATEWAY" si este PC es el gateway con internet
    echo.
    exit /b 1
)

set API_KEY=%~1
set SERVER_URL=%~2
set IS_GATEWAY=false
if /i "%~3"=="GATEWAY" set IS_GATEWAY=true

echo Configuracion:
echo   API Key: %API_KEY:~0,8%...
echo   Server:  %SERVER_URL%
echo   Gateway: %IS_GATEWAY%
echo.

REM Verificar Python
echo [1/5] Verificando Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python no esta instalado!
    echo Descarga Python de https://python.org
    exit /b 1
)
echo       Python encontrado.

REM Instalar dependencias
echo [2/5] Instalando dependencias...
pip install psutil requests wmi pywin32 --quiet

REM Crear directorio
echo [3/5] Creando configuracion...
set INSTALL_DIR=%~dp0
if not exist "%INSTALL_DIR%logs" mkdir "%INSTALL_DIR%logs"

REM Crear config.ini
(
echo [server]
echo server_url = %SERVER_URL%
echo api_key = %API_KEY%
echo interval = 300
echo.
echo [gateway]
echo gateway_mode = %IS_GATEWAY%
echo gateway_port = 8080
echo use_gateway = false
echo gateway_url = http://localhost:8080
echo.
echo [monitoring]
echo critical_services = DicomForwarder,DCM4CHEEExtractor
echo top_processes = 20
echo enable_smart = true
) > "%INSTALL_DIR%config.ini"

echo       Configuracion creada.

REM Probar conexion
echo [4/5] Probando conexion...
python agent.py --once
if errorlevel 1 (
    echo.
    echo ADVERTENCIA: No se pudo conectar al servidor.
    echo Verifica que el servidor/gateway este corriendo.
) else (
    echo       Conexion exitosa!
)

REM Crear scripts de inicio rapido
echo [5/5] Creando scripts de inicio...

(
echo @echo off
echo cd /d "%INSTALL_DIR%"
echo python agent.py
echo pause
) > "%INSTALL_DIR%run_agent.bat"

if "%IS_GATEWAY%"=="true" (
    (
    echo @echo off
    echo cd /d "%INSTALL_DIR%"
    echo echo Iniciando Gateway en puerto 8080...
    echo python gateway.py
    echo pause
    ) > "%INSTALL_DIR%run_gateway.bat"
)

echo.
echo ==========================================
echo    Instalacion completada!
echo ==========================================
echo.
echo Para ejecutar manualmente:
echo   - Agente:  run_agent.bat
if "%IS_GATEWAY%"=="true" (
echo   - Gateway: run_gateway.bat
)
echo.
echo Para instalar como servicio Windows:
echo   python agent.py install
echo   python agent.py start
echo.
echo Configuracion: %INSTALL_DIR%config.ini
echo.

pause
