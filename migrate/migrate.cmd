@echo off
rem =====================================================================
rem  migrate.cmd -- legacy data migration toolkit, single entry point
rem  Usage:  migrate.cmd check | meta | convert | report | all
rem          migrate.cmd all -Limit 20        (dry run on first 20 docs)
rem          migrate.cmd convert -Partitions 4
rem          migrate.cmd convert -NoResume
rem  Password: set MYSQL_PWD=<password>  before running (never stored).
rem  Notes: runs Windows PowerShell 5.1 only (Word COM adapter required).
rem         Keep this file ASCII-only; all Chinese output comes from Migrate.ps1.
rem =====================================================================
chcp 65001 >nul
setlocal

set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS%" set "PS=powershell.exe"

if "%~1"=="" (
  echo.
  echo Usage: migrate.cmd check ^| meta ^| convert ^| report ^| all
  echo.
  pause
  exit /b 1
)

"%PS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0Migrate.ps1" %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" echo [FAILED] exit code %RC%
if "%~2"=="" pause
exit /b %RC%
