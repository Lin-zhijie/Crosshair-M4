@echo off
rem Rebuilds the official launcher "FPS Crosshair.exe" from tools\launcher.cs.
rem Uses the C# compiler that ships with Windows (.NET Framework 4.x).
setlocal
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" set "CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if not exist "%CSC%" (
    echo 找不到 csc.exe，无法重新编译启动器。
    exit /b 1
)
pushd "%~dp0.."
"%CSC%" /nologo /target:winexe /optimize+ /win32icon:crosshair.ico ^
    /reference:System.Windows.Forms.dll /out:"FPS Crosshair.exe" tools\launcher.cs
set "RESULT=%ERRORLEVEL%"
popd
if not "%RESULT%"=="0" exit /b %RESULT%
echo 已生成 "FPS Crosshair.exe"
exit /b 0

