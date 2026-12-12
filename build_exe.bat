@echo off
cd /d "%~dp0"
echo Building VoidExtract.exe, please wait...
py -m pip install pyinstaller tkinterdnd2 stream-unzip "backports.zstd; python_version<'3.14'" || goto fail
py -m PyInstaller --noconfirm --onefile --noconsole --name VoidExtract --icon voidextract.ico --add-data "voidextract.ico;." --add-data "ChakraPetch-Regular.ttf;." --add-data "ChakraPetch-Bold.ttf;." --collect-all tkinterdnd2 voidextract.py || goto fail
copy /y dist\VoidExtract.exe . || goto fail
echo.
echo Done! VoidExtract.exe is now in this folder.
pause
exit /b

:fail
echo.
echo Something went wrong. Take a screenshot of this window and send it to Claude.
pause
