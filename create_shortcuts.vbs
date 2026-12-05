Option Explicit

' Creates the launcher shortcuts for the crosshair.
' Usage: wscript create_shortcuts.vbs <target> <arguments|-> <workingDir> <icon>
' The file is intentionally ASCII only: wscript reads .vbs as ANSI, so any
' non-ASCII literal would be mangled on a Chinese Windows install.

Dim shell, shellApp, fso, target, arguments, workingDir, iconPath
Dim desktopDir, desktopLink, programsDir, programsLink, taskbarDir, taskbarLink
Set shell = CreateObject("WScript.Shell")
Set shellApp = CreateObject("Shell.Application")
Set fso = CreateObject("Scripting.FileSystemObject")

If WScript.Arguments.Count < 4 Then WScript.Quit 0
target = WScript.Arguments(0)
arguments = WScript.Arguments(1)
workingDir = WScript.Arguments(2)
iconPath = WScript.Arguments(3)

If arguments = "-" Then arguments = ""
If Not fso.FileExists(target) Then WScript.Quit 0

desktopDir = shellApp.Namespace(&H10).Self.Path
desktopLink = desktopDir & "\FPS Crosshair.lnk"
CreateLink desktopLink, target, arguments, workingDir, iconPath

programsDir = shellApp.Namespace(&H02).Self.Path
If Not fso.FolderExists(programsDir) Then EnsureFolder programsDir
programsLink = programsDir & "\FPS Crosshair.lnk"
CreateLink programsLink, target, arguments, workingDir, iconPath

' Windows 10 still reads this folder; Windows 11 needs the pin verb, which the
' Python side performs through PowerShell.
taskbarDir = shell.ExpandEnvironmentStrings("%APPDATA%") & "\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"
If Not fso.FolderExists(taskbarDir) Then EnsureFolder taskbarDir
taskbarLink = taskbarDir & "\FPS Crosshair.lnk"
CreateLink taskbarLink, target, arguments, workingDir, iconPath

Sub CreateLink(linkPath, targetPath, argumentText, workDir, iconFile)
    Dim link
    Set link = shell.CreateShortcut(linkPath)
    link.TargetPath = targetPath
    link.Arguments = argumentText
    link.WorkingDirectory = workDir
    link.IconLocation = iconFile & ",0"
    link.Description = "FPS Crosshair"
    link.Save
End Sub

Sub EnsureFolder(folderPath)
    Dim parentPath
    If fso.FolderExists(folderPath) Then Exit Sub
    parentPath = fso.GetParentFolderName(folderPath)
    If Not fso.FolderExists(parentPath) Then EnsureFolder parentPath
    fso.CreateFolder folderPath
End Sub

