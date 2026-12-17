@echo off
rem Daily run for the "Summer27 Hunter daily" scheduled task: refresh, self-check, picks, resumes, email drafts, digest.
rem Output goes to data\digests\last_run.log; the digest itself is data\digests\YYYY-MM-DD.md.
cd /d "%~dp0"
if not exist data\digests mkdir data\digests
set PYTHONIOENCODING=utf-8
echo Started %date% %time% > data\digests\last_run.log
python -m hunter.daily >> data\digests\last_run.log 2>&1
echo Finished %date% %time% exit %errorlevel% >> data\digests\last_run.log
