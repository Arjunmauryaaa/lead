@echo off
rem Keeps LeadAtlas running on this PC: if it ever stops or crashes, it restarts after 10 seconds.
cd /d "%~dp0\..\.."
:loop
echo [%date% %time%] starting LeadAtlas >> leadatlas-service.log
python -m uvicorn main:app --host 0.0.0.0 --port 8100 >> leadatlas-service.log 2>&1
echo [%date% %time%] LeadAtlas stopped (exit %errorlevel%) - restarting in 10s >> leadatlas-service.log
timeout /t 10 /nobreak > nul
goto loop
