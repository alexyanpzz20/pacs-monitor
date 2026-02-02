@echo off
chcp 65001 > nul
title DCM4CHEE Study Extractor - Consola

echo.
echo ╔══════════════════════════════════════════════════════════════════╗
echo ║       DCM4CHEE STUDY EXTRACTOR - MODO CONSOLA                    ║
echo ╚══════════════════════════════════════════════════════════════════╝
echo.

cd /d "%~dp0"

echo Iniciando extractor con dashboard...
echo.
echo Dashboard disponible en: http://localhost:5081
echo.
echo Presiona Ctrl+C para detener.
echo.

python main.py

pause
