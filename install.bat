@echo off
echo ============================================
echo  Screenshot Annotator - Installation
echo ============================================
echo.

:: Install Python dependencies
echo Installing Python dependencies...
pip install -r "%~dp0requirements.txt"
if %ERRORLEVEL% NEQ 0 (
    echo ERROR: Failed to install dependencies. Make sure Python and pip are in PATH.
    pause
    exit /b 1
)
echo Dependencies installed successfully.
echo.

:: Create screenshots directory
if not exist "%~dp0screenshots" mkdir "%~dp0screenshots"

:: Create startup shortcut using PowerShell
echo Creating Windows Startup shortcut...
set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "SHORTCUT=%STARTUP_DIR%\ScreenshotAnnotator.lnk"
set "SCRIPT=%~dp0screenshot_annotator.py"

:: Find pythonw.exe path
for /f "tokens=*" %%i in ('where pythonw.exe 2^>nul') do set "PYTHONW=%%i"
if "%PYTHONW%"=="" (
    echo WARNING: pythonw.exe not found. Trying python.exe location...
    for /f "tokens=*" %%i in ('where python.exe 2^>nul') do set "PYTHON_DIR=%%~dpi"
    set "PYTHONW=%PYTHON_DIR%pythonw.exe"
)

:: Use PowerShell to create the .lnk shortcut
powershell -NoProfile -Command ^
    "$ws = New-Object -ComObject WScript.Shell; ^
     $sc = $ws.CreateShortcut('%SHORTCUT%'); ^
     $sc.TargetPath = '%PYTHONW%'; ^
     $sc.Arguments = '\"%SCRIPT%\"'; ^
     $sc.WorkingDirectory = '%~dp0'; ^
     $sc.Description = 'Screenshot Annotator for Claude Code'; ^
     $sc.Save()"

if exist "%SHORTCUT%" (
    echo Startup shortcut created successfully.
    echo Location: %SHORTCUT%
) else (
    echo WARNING: Could not create startup shortcut.
)

echo.
echo ============================================
echo  Installation complete!
echo  - Press Ctrl+Shift+F12 to take a screenshot
echo  - The tool will auto-start with Windows
echo  - Screenshots saved to: %~dp0screenshots\
echo ============================================
echo.

:: Ask user if they want to start the tool now
set /p START="Start the tool now? (Y/N): "
if /i "%START%"=="Y" (
    echo Starting Screenshot Annotator...
    start "" "%PYTHONW%" "%SCRIPT%"
)

pause
