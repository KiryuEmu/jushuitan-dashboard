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

if "%~1"=="" (
  echo 用法:
  echo   run_web.bat login                                    打开浏览器登录一次
  echo   run_web.bat record orders --start-url https://www.erp321.com/
  echo   run_web.bat test orders                              抓第一页看看字段
  echo   run_web.bat pull orders --days 30 --cn-headers        翻页抓完并导出
  echo   run_web.bat dom --url "https://..." --table "#grid" --next ".btn-next"
  echo   run_web.bat selftest                                 离线自测
  echo.
  echo 详细说明见 README-WEB.md
  pause
  exit /b 0
)

%PY% "%~dp0jst_web.py" %*
