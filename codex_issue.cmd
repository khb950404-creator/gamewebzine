@echo off
rem 알트탭 Codex 이슈 선정 — Windows 예약 작업(AltTab-Codex)이 하루 세 번 부른다. codex_issue.py 설명 참고.
cd /d "D:\Claude Local\GameWebzine"
set PYTHONIOENCODING=utf-8
if not exist "reports\codex" mkdir "reports\codex"
"D:\Python\python.exe" -u codex_issue.py >> "reports\codex\runner.log" 2>&1
