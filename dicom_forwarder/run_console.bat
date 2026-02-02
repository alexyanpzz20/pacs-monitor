@echo off
chcp 65001 >nul
REM ============================================================
REM DICOM Forwarder - Ejecutar en primer plano (para pruebas)
REM ============================================================

echo.
echo  DICOM Forwarder - Modo Consola
echo  ==============================
echo.

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"

REM Verificar si existe el entorno virtual
if exist "%SCRIPT_DIR%venv\Scripts\python.exe" (
    echo Usando entorno virtual...
    "%SCRIPT_DIR%venv\Scripts\python.exe" dicom_forwarder.py
) else (
    echo NOTA: No se encontro entorno virtual. Usando Python del sistema.
    echo Para instalar el entorno virtual, ejecuta install_service.bat
    echo.
    python dicom_forwarder.py
)

echo.
echo Presiona una tecla para cerrar...
pause >nul
