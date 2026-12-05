Option Explicit

' Creates the launcher shortcuts for Crosshair-M4.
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
desktopLink = desktopDir & "\Crosshair-M4.lnk"
CreateLink desktopLink, target, arguments, workingDir, iconPath
RemoveLegacyLink desktopDir & "\FPS Crosshair.lnk", workingDir

programsDir = shellApp.Namespace(&H02).Self.Path
If Not fso.FolderExists(programsDir) Then EnsureFolder programsDir
programsLink = programsDir & "\Crosshair-M4.lnk"
CreateLink programsLink, target, arguments, workingDir, iconPath
RemoveLegacyLink programsDir & "\FPS Crosshair.lnk", workingDir

' Windows 10 still reads this folder; Windows 11 needs the pin verb, which the
' Python side performs through PowerShell.
taskbarDir = shell.ExpandEnvironmentStrings("%APPDATA%") & "\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"
If Not fso.FolderExists(taskbarDir) Then EnsureFolder taskbarDir
taskbarLink = taskbarDir & "\Crosshair-M4.lnk"
CreateLink taskbarLink, target, arguments, workingDir, iconPath
RemoveLegacyLink taskbarDir & "\FPS Crosshair.lnk", workingDir

Sub CreateLink(linkPath, targetPath, argumentText, workDir, iconFile)
    Dim link
    Set link = shell.CreateShortcut(linkPath)
    link.TargetPath = targetPath
    link.Arguments = argumentText
    link.WorkingDirectory = workDir
    link.IconLocation = iconFile & ",0"
    link.Description = "Crosshair-M4"
    link.Save
End Sub

' Removes the shortcut created before the rename, but only when it really
' points into this project folder.
Sub RemoveLegacyLink(linkPath, projectDir)
    Dim link, target, args
    If Len(projectDir) < 4 Then Exit Sub
    If Not fso.FileExists(linkPath) Then Exit Sub
    On Error Resume Next
    Set link = shell.CreateShortcut(linkPath)
    target = link.TargetPath
    args = link.Arguments
    On Error GoTo 0
    If InStr(1, target & " " & args, projectDir, 1) > 0 Then
        On Error Resume Next
        fso.DeleteFile linkPath, True
        On Error GoTo 0
    End If
End Sub

Sub EnsureFolder(folderPath)
    Dim parentPath
    If fso.FolderExists(folderPath) Then Exit Sub
    parentPath = fso.GetParentFolderName(folderPath)
    If Not fso.FolderExists(parentPath) Then EnsureFolder parentPath
    fso.CreateFolder folderPath
End Sub

