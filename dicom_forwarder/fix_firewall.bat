@echo off
chcp 65001 >nul
REM ============================================================
REM DICOM Forwarder - Corrección de Firewall
REM Abre el puerto 11115 y permite a Python comunicarse
REM ============================================================

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"

echo.
echo  ========================================================
echo   Configurando Firewall de Windows...
echo  ========================================================
echo.

REM Verificar adm
net session >nul 2>&1
if %errorLevel% neq 0 (
    echo ERROR: Requiere permisos de Administrador.
    pause
    exit /b 1
)

echo [1/3] Abriendo puerto TCP 11115...
netsh advfirewall firewall delete rule name="DICOM Forwarder Port 11115" >nul 2>&1
netsh advfirewall firewall add rule name="DICOM Forwarder Port 11115" dir=in action=allow protocol=TCP localport=11115 profile=any
if %errorLevel% equ 0 (
    echo OK: Puerto 11115 abierto.
) else (
    echo ERROR: No se pudo abrir el puerto.
)

echo [2/3] Permitiendo Python del entorno virtual...
if exist "venv\Scripts\python.exe" (
    set "PY_PATH=%SCRIPT_DIR%venv\Scripts\python.exe"
) else (
    echo ADVERTENCIA: No se encontro venv, intentando python del sistema...
    for /f "tokens=*" %%i in ('where python') do set "PY_PATH=%%i" & goto :found
    :found
)

if defined PY_PATH (
    echo Permitiendo: %PY_PATH%
    netsh advfirewall firewall delete rule name="DICOM Forwarder App" >nul 2>&1
    netsh advfirewall firewall add rule name="DICOM Forwarder App" dir=in action=allow program="%PY_PATH%" enable=yes profile=any
) else (
    echo ERROR: No se encontro Python para agregar reglas.
)

echo [3/3] Reiniciando servicio para aplicar cambios...
schtasks /run /tn "DicomForwarder" >nul 2>&1
python windows_service.py restart >nul 2>&1

echo.
echo  LISTO. Intenta enviar la imagen nuevamente.
echo.
pause
