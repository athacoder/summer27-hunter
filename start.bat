@echo off
rem Starts the hunter at http://127.0.0.1:8777 . Refreshes every 6 hours while this window is open.
cd /d "%~dp0"
start "" http://127.0.0.1:8777/
python -m hunter.server
