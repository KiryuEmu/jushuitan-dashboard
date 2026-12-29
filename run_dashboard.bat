@echo off
chcp 65001 >nul
setlocal

set "PY="
call :try_python python
call :try_python "py -3"
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do call :try_python "%%~D\python.exe"
for /d %%D in ("C:\Python3*") do call :try_python "%%~D\python.exe"
call :try_python "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"

if not defined PY (
  echo [错误] 没有找到可用的 Python 3.8+。
  echo        请到 https://www.python.org/downloads/ 安装, 安装时勾选 "Add Python to PATH"。
  pause
  exit /b 1
)

echo 使用 Python: %PY%
%PY% -c "import openpyxl" >nul 2>nul
if errorlevel 1 echo [提示] 未安装 openpyxl, 将只能读取 .db 数据源。安装命令: %PY% -m pip install openpyxl

echo 正在启动聚水潭数据看板, 稍后会自动打开浏览器...
echo 关闭本窗口即停止服务; 默认数据源目录是 "Daily IO"。
echo.
%PY% "%~dp0dashboard\app.py" %*
if errorlevel 1 pause
goto :eof

:try_python
if defined PY exit /b 0
%~1 -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=%~1"
exit /b 0
