@echo off
echo Installing Python packages...
pip install -r requirements.txt
echo.
echo Installing Chromium for Playwright...
python -m playwright install chromium
echo.
echo Done.
pause
