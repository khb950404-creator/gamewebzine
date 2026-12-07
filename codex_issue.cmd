@echo off
rem AltTab Codex issue picker. Run by Windows task "AltTab-Codex" 3 times a day. See codex_issue.py.
rem Keep this file ASCII only: cmd.exe misreads UTF-8 Korean text.
cd /d "D:\Claude Local\GameWebzine"
set PYTHONIOENCODING=utf-8
set "PATH=%APPDATA%\npm;C:\Program Files\nodejs;%PATH%"
if not exist "reports\codex" mkdir "reports\codex"
"D:\Python\python.exe" -u codex_issue.py >> "reports\codex\runner.log" 2>&1
