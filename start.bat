@echo off
echo Starting LeadAtlas...  open http://localhost:8100
cd /d "%~dp0"
python -m uvicorn main:app --host 0.0.0.0 --port 8100
