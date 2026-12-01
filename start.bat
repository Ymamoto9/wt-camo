@echo off
chcp 65001 >nul
cd /d "%~dp0"
title WT Camo

if not exist ".venv\Scripts\python.exe" (
    echo [WT Camo] Первый запуск: создаю окружение Python и ставлю зависимости ^(1-2 минуты, нужен интернет^)...
    where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
    if not exist ".venv\Scripts\python.exe" (
        echo.
        echo [WT Camo] Python не найден. Установите Python 3.11 или новее с https://www.python.org/downloads/
        echo           ^(при установке отметьте "Add python.exe to PATH"^) и запустите start.bat снова.
        echo.
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" || (
        echo.
        echo [WT Camo] Найден Python старее 3.11. Установите Python 3.11 или новее с https://www.python.org/downloads/
        echo           ^(при установке отметьте "Add python.exe to PATH"^), удалите папку .venv и запустите снова.
        echo.
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>nul
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo [WT Camo] Не удалось установить зависимости. Проверьте интернет и запустите start.bat снова.
        echo.
        pause
        exit /b 1
    )
)

if not exist "data" mkdir data
".venv\Scripts\python.exe" run.py
if errorlevel 1 (
    echo.
    echo [WT Camo] Сервер остановлен. Текст ошибки, если она была, — выше. Окно можно закрыть.
    echo.
    pause
)
