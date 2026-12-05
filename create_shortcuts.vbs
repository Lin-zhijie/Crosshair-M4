Option Explicit

Dim shell, shellApp, fso, launcher, iconPath, desktopLink, taskbarDir, taskbarLink
Set shell = CreateObject("WScript.Shell")
Set shellApp = CreateObject("Shell.Application")
Set fso = CreateObject("Scripting.FileSystemObject")

If WScript.Arguments.Count < 2 Then WScript.Quit 0
launcher = WScript.Arguments(0)
iconPath = WScript.Arguments(1)

desktopLink = shell.ExpandEnvironmentStrings("%USERPROFILE%") & "\Desktop\FPS Crosshair.lnk"
CreateLink desktopLink, launcher, iconPath
TryPin desktopLink

taskbarDir = shell.ExpandEnvironmentStrings("%APPDATA%") & "\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"
If Not fso.FolderExists(taskbarDir) Then
    EnsureFolder shell.ExpandEnvironmentStrings("%APPDATA%") & "\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"
End If
taskbarLink = taskbarDir & "\FPS Crosshair.lnk"
CreateLink taskbarLink, launcher, iconPath

Sub CreateLink(linkPath, targetPath, iconFile)
    Dim link
    Set link = shell.CreateShortcut(linkPath)
    link.TargetPath = "wscript.exe"
    link.Arguments = """" & targetPath & """"
    link.WorkingDirectory = fso.GetParentFolderName(targetPath)
    link.IconLocation = iconFile & ",0"
    link.Description = "FPS 外置准星"
    link.Save
End Sub

Sub EnsureFolder(folderPath)
    Dim parentPath
    If fso.FolderExists(folderPath) Then Exit Sub
    parentPath = fso.GetParentFolderName(folderPath)
    If Not fso.FolderExists(parentPath) Then EnsureFolder parentPath
    fso.CreateFolder folderPath
End Sub

Sub TryPin(linkPath)
    Dim parentFolder, item, verb, cleanName
    Set parentFolder = shellApp.Namespace(fso.GetParentFolderName(linkPath))
    If parentFolder Is Nothing Then Exit Sub
    Set item = parentFolder.ParseName(fso.GetFileName(linkPath))
    If item Is Nothing Then Exit Sub
    For Each verb In item.Verbs
        cleanName = LCase(Replace(Replace(verb.Name, "&", ""), " ", ""))
        If InStr(cleanName, "pintotaskbar") > 0 Or InStr(cleanName, "固定到任务栏") > 0 Then
            verb.DoIt
            Exit For
        End If
    Next
End Sub

