@echo off
REM Builds dist\PyPCBStudio\PyPCBStudio.exe on Windows (needs Python 3.12 installed).
py -3.12 -m venv .venv || goto :err
call .venv\Scripts\activate || goto :err
python -m pip install --upgrade pip
pip install -r requirements.txt pyinstaller || goto :err
pyinstaller --noconfirm --windowed --name PyPCBStudio main.py || goto :err
echo.
echo Done: dist\PyPCBStudio\PyPCBStudio.exe
exit /b 0
:err
echo Build failed.
exit /b 1
