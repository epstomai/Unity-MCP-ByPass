@echo off
title Unity MCP Bypass Activator
echo ===================================================
echo           Unity MCP Unlimited Bypass Activator     
echo ===================================================
echo.
echo [*] Checking Python environment...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [-] Error: Python is not installed or not in PATH!
    echo Please install Python first.
    pause
    exit /b 1
)

echo [+] Python environment verified.
echo [*] Executing bypass activator...
echo.
python "%~dp0bypass_unity_mcp.py"
echo.
echo ===================================================
echo Done. Press any key to exit.
echo ===================================================
pause
