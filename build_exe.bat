@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=.venv\Scripts\python.exe
if not exist %PY% if exist venv\Scripts\python.exe set PY=venv\Scripts\python.exe
if not exist %PY% python -m venv .venv
if not exist %PY% goto fail
%PY% --version
%PY% -m pip install --upgrade pip || goto fail
%PY% -m pip install --log install_log.txt --timeout 120 --retries 10 --resume-retries 50 -r requirements.txt -r requirements-browser.txt || goto fail
%PY% -m playwright install chromium || goto fail
%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:winexe /r:System.Windows.Forms.dll /out:Energik.exe launcher.cs || goto fail
echo Готово.
pause
exit /b
:fail
echo Ошибка, смотри текст выше.
pause
