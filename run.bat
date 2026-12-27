@echo off
cd /d "%~dp0"
where pyw >nul 2>nul || (echo Python is not installed. See README.md. & pause & exit /b 1)
start "" pyw -3 -m sensrand.app
