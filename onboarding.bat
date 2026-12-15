@echo off
REM First-time setup: installs what's missing, asks for your keys and fills in
REM both .env files, then offers to start the bot. Safe to run again.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\onboarding.ps1"
pause

REM I piss in my sleep but you dont know that since you aint reading this
