@echo off
chcp 65001 >nul
setlocal

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  echo [错误] 未找到 Python, 请先安装 Python 3.8+ : https://www.python.org/downloads/
  echo        安装时请勾选 "Add Python to PATH"
  pause
  exit /b 1
)

%PY% "%~dp0jst.py" %*
