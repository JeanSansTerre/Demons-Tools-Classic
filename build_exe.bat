@echo off
rem Builds Demons_Tools_Classic.exe with PyInstaller (run this on Windows, in this folder).
python -m pip install --upgrade pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --name Demons_Tools_Classic --icon Demons_Tools_Classic.ico --add-data "Demons_Tools_Classic.ico;." --add-data "header;header" --add-data "plugin/demons_tools_classic.dll;plugin" Demons_Tools_Classic.pyw
echo.
echo Done: dist\Demons_Tools_Classic.exe
echo The icon, pictures and hitbox plugin are packed inside the exe.
pause
