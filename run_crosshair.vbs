Option Explicit

Dim shell, fso, folder, scriptPath
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
scriptPath = folder & "\crosshair.py"

' Window style 0 keeps the launcher and Python process console-free.
shell.Run "pythonw.exe """ & scriptPath & """", 0, False

