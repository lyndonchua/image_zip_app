@echo off
pip install -r requirements.txt
python -m playwright install chromium
pyinstaller --onefile --windowed app.py --name PinterestStyleImageDownloader
echo.
echo EXE created in dist folder.
pause
