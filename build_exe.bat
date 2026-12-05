@echo off
rem Builds Demons_Tools_Classic.exe with PyInstaller (run this on Windows, in this folder).
python -m pip install --upgrade pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --name Demons_Tools_Classic --icon Demons_Tools_Classic.ico Demons_Tools_Classic.pyw
echo.
echo Done: dist\Demons_Tools_Classic.exe
echo Put the exe next to the images folder and Demons_Tools_Classic.ico, then zip them with README.md and LICENSE.
pause
