@echo off
rem Rebuilds the official launcher "Crosshair-M4.exe" from tools\launcher.cs.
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
    /reference:System.Windows.Forms.dll /out:"Crosshair-M4.exe" tools\launcher.cs
set "RESULT=%ERRORLEVEL%"
popd
if not "%RESULT%"=="0" exit /b %RESULT%
"%CSC%" /nologo /target:exe /optimize+ /out:"tools\shortcut_tool.exe" tools\shortcut_tool.cs
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" exit /b %RESULT%
echo 已生成 "Crosshair-M4.exe" 与 "tools\shortcut_tool.exe"
exit /b 0

