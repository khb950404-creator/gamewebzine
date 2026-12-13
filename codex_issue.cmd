@echo off
rem AltTab Codex issue picker. Run by Windows task "AltTab-Codex" 3 times a day. See codex_issue.py.
rem Keep this file ASCII only: cmd.exe misreads UTF-8 Korean text.
cd /d "D:\Claude Local\GameWebzine"
set PYTHONIOENCODING=utf-8
rem Codex CLI was installed from inside the Claude desktop app, so it lives in the app's private folder.
rem A Windows scheduled task cannot see it under %APPDATA%\npm (every run failed 2026-12-08..13). Add the real folder.
set "PATH=%APPDATA%\npm;%LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\npm;C:\Program Files\nodejs;C:\Program Files\GitHub CLI;%PATH%"
if not exist "reports\codex" mkdir "reports\codex"
"D:\Python\python.exe" -u codex_issue.py >> "reports\codex\runner.log" 2>&1
