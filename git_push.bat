@echo off
rem Pushes this folder to github.com/adham5010/advisor-hub (branch main).
rem config.json, secrets.env, data\ and tools\ are excluded by .gitignore.
cd /d "%~dp0"
set GIT=git
where git >nul 2>nul || set GIT="C:\Program Files\Git\cmd\git.exe"
set LOG=data\git_push.txt
echo Advisor git push %date% %time% > %LOG%
if not exist .git (
  %GIT% init -b main >> %LOG% 2>&1
  %GIT% remote add origin https://github.com/adham5010/advisor-hub.git >> %LOG% 2>&1
  %GIT% fetch origin main >> %LOG% 2>&1
  %GIT% reset --soft origin/main >> %LOG% 2>&1
)
%GIT% config user.name >nul 2>nul || %GIT% config user.name "adham5010"
%GIT% config user.email >nul 2>nul || %GIT% config user.email "adham5010@users.noreply.github.com"
%GIT% add -A >> %LOG% 2>&1
%GIT% status --short >> %LOG% 2>&1
set MSG=Update advisor
if exist data\commit_msg.txt set /p MSG=<data\commit_msg.txt
%GIT% commit -m "%MSG%" >> %LOG% 2>&1
%GIT% push -u origin main >> %LOG% 2>&1
echo EXIT %errorlevel% >> %LOG%
