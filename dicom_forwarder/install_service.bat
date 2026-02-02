@echo off
chcp 65001 >nul
REM ============================================================
REM DICOM Forwarder - Instalador Completo
REM Instala, configura inicio automatico, y arranca la aplicacion
REM ============================================================

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"

set "LOGFILE=%SCRIPT_DIR%install_log.txt"
echo ===== INSTALACION DICOM FORWARDER ===== > "%LOGFILE%"
echo Fecha: %DATE% %TIME% >> "%LOGFILE%"
echo. >> "%LOGFILE%"

echo.
echo  ========================================================
echo       DICOM Forwarder - Instalador Completo
echo  ========================================================
echo.
echo  Este script:
echo    1. Instala las dependencias
echo    2. Configura inicio automatico con Windows
echo    3. Inicia la aplicacion inmediatamente
echo.

REM Verificar permisos de administrador
net session >nul 2>&1
if %errorLevel% neq 0 (
    echo ERROR: Este script requiere permisos de Administrador.
    echo Haz clic derecho y selecciona "Ejecutar como administrador"
    echo ERROR: Sin permisos de administrador >> "%LOGFILE%"
    pause
    exit /b 1
)

echo [1/5] Verificando Python...
python --version >> "%LOGFILE%" 2>&1
if %errorLevel% neq 0 (
    echo ERROR: Python no esta instalado.
    echo Descarga Python desde https://python.org
    pause
    exit /b 1
)
python --version

echo.
echo [2/5] Creando entorno virtual...
if exist "venv" rmdir /s /q venv 2>nul
python -m venv venv >> "%LOGFILE%" 2>&1
if %errorLevel% neq 0 (
    echo ERROR: No se pudo crear el entorno virtual.
    pause
    exit /b 1
)

echo.
echo [3/5] Instalando dependencias (esto tarda 1-2 minutos)...
"%SCRIPT_DIR%venv\Scripts\python.exe" -m pip install --upgrade pip >> "%LOGFILE%" 2>&1
"%SCRIPT_DIR%venv\Scripts\pip.exe" install pydicom pynetdicom flask >> "%LOGFILE%" 2>&1
if %errorLevel% neq 0 (
    echo ERROR: No se pudieron instalar las dependencias.
    echo Revisa: %LOGFILE%
    pause
    exit /b 1
)

echo.
echo [4/5] Configurando inicio automatico con Windows...

REM Crear script VBS para ejecutar sin ventana
echo Set WshShell = CreateObject("WScript.Shell") > "%SCRIPT_DIR%start_hidden.vbs"
echo WshShell.Run """%SCRIPT_DIR%venv\Scripts\pythonw.exe"" ""%SCRIPT_DIR%dicom_forwarder.py""", 0, False >> "%SCRIPT_DIR%start_hidden.vbs"

REM Eliminar tarea anterior si existe
schtasks /delete /tn "DicomForwarder" /f >nul 2>&1

REM Crear tarea programada para inicio automatico
schtasks /create /tn "DicomForwarder" /tr "wscript.exe \"%SCRIPT_DIR%start_hidden.vbs\"" /sc onstart /ru SYSTEM /rl highest /f >> "%LOGFILE%" 2>&1

if %errorLevel% neq 0 (
    echo ADVERTENCIA: No se pudo configurar inicio automatico.
    echo La aplicacion funcionara pero deberas iniciarla manualmente.
    echo ADVERTENCIA: Tarea programada no creada >> "%LOGFILE%"
) else (
    echo OK: Inicio automatico configurado
    echo OK: Tarea programada creada >> "%LOGFILE%"
)

echo.
echo [5/5] Iniciando DICOM Forwarder...

REM Detener instancia anterior si existe
taskkill /im pythonw.exe /f >nul 2>&1

REM Iniciar la aplicacion en segundo plano
start "" wscript.exe "%SCRIPT_DIR%start_hidden.vbs"

REM Esperar un momento para que arranque
timeout /t 3 /nobreak >nul

REM Verificar que esta corriendo
tasklist /fi "imagename eq pythonw.exe" 2>nul | find /i "pythonw.exe" >nul
if %errorLevel% equ 0 (
    echo OK: DICOM Forwarder esta corriendo en segundo plano
    echo OK: Aplicacion iniciada >> "%LOGFILE%"
) else (
    echo ADVERTENCIA: La aplicacion puede no haber iniciado correctamente.
    echo Intenta ejecutar run_console.bat para ver errores.
)

echo.
echo ============================================================
echo  INSTALACION COMPLETADA
echo ============================================================
echo.
echo  DICOM Forwarder ya esta corriendo en segundo plano.
echo.
echo  Panel de control: http://127.0.0.1:5080
echo.
echo  La aplicacion iniciara automaticamente cada vez que
echo  enciendas tu computadora.
echo.
echo  IMPORTANTE: Edita config.ini con los datos de tu PACS
echo.
echo  Comandos utiles:
echo    - Detener: taskkill /im pythonw.exe /f
echo    - Ver logs: carpeta "logs" en esta ubicacion
echo    - Quitar auto-inicio: schtasks /delete /tn "DicomForwarder" /f
echo.
echo ============================================================
echo.

pause
