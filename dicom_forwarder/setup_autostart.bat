@echo off
chcp 65001 >nul
REM ============================================================
REM DICOM Forwarder - Configurar Inicio Automatico con Windows
REM Usa el Programador de Tareas de Windows
REM ============================================================

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"

echo.
echo  ========================================================
echo   Configurar DICOM Forwarder para Inicio Automatico      
echo  ========================================================
echo.

REM Verificar permisos de administrador
net session >nul 2>&1
if %errorLevel% neq 0 (
    echo ERROR: Este script requiere permisos de Administrador.
    echo Haz clic derecho y selecciona "Ejecutar como administrador"
    pause
    exit /b 1
)

REM Verificar que existe el venv
if not exist "%SCRIPT_DIR%venv\Scripts\python.exe" (
    echo ERROR: Primero ejecuta install_service.bat para instalar.
    pause
    exit /b 1
)

echo Configurando tarea programada...
echo.

REM Crear script VBS para ejecutar sin ventana visible
echo Set WshShell = CreateObject("WScript.Shell") > "%SCRIPT_DIR%start_hidden.vbs"
echo WshShell.Run """%SCRIPT_DIR%venv\Scripts\pythonw.exe"" ""%SCRIPT_DIR%dicom_forwarder.py""", 0, False >> "%SCRIPT_DIR%start_hidden.vbs"

REM Eliminar tarea anterior si existe
schtasks /delete /tn "DicomForwarder" /f >nul 2>&1

REM Crear nueva tarea programada que inicie al arrancar Windows
schtasks /create /tn "DicomForwarder" /tr "wscript.exe \"%SCRIPT_DIR%start_hidden.vbs\"" /sc onstart /ru SYSTEM /rl highest /f

if %errorLevel% neq 0 (
    echo.
    echo ERROR: No se pudo crear la tarea programada.
    echo Intenta ejecutar este comando manualmente como Administrador:
    echo.
    echo schtasks /create /tn "DicomForwarder" /tr "wscript.exe \"%SCRIPT_DIR%start_hidden.vbs\"" /sc onstart /ru SYSTEM /rl highest /f
    echo.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo  CONFIGURACION EXITOSA
echo ============================================================
echo.
echo  DICOM Forwarder ahora iniciara automaticamente cuando
echo  enciendas tu computadora.
echo.
echo  Para iniciar AHORA sin reiniciar:
echo    schtasks /run /tn "DicomForwarder"
echo.
echo  Para detener:
echo    taskkill /im pythonw.exe /f
echo.
echo  Para eliminar el inicio automatico:
echo    schtasks /delete /tn "DicomForwarder" /f
echo.
echo  Panel web: http://127.0.0.1:5080
echo.
echo ============================================================
echo.

set /p INICIAR="Deseas iniciar DICOM Forwarder ahora? (S/N): "
if /i "%INICIAR%"=="S" (
    echo Iniciando...
    schtasks /run /tn "DicomForwarder"
    echo.
    echo Listo! Espera 5 segundos y accede a http://127.0.0.1:5080
)

echo.
pause
