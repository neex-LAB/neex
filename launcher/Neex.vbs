Option Explicit

' Neex — тихий запуск локального сервера и окна приложения.
' Ярлык на рабочем столе вызывает этот файл через wscript.exe.

Dim fso, shell, baseDir, pythonw, cmd

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

baseDir = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
pythonw = FindPythonw()

If pythonw = "" Then
    MsgBox "pythonw.exe was not found. Install Python 3.12+ and run the shortcut installer again.", 48, "Neex"
    WScript.Quit 1
End If

shell.CurrentDirectory = baseDir
cmd = """" & pythonw & """ """ & fso.BuildPath(baseDir, "app.py") & """"
shell.Run cmd, 0, False

Function FindPythonw()
    Dim candidates, i, candidate
    candidates = Array( _
        shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python315\pythonw.exe"), _
        shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe"), _
        shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"), _
        shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"), _
        "C:\Python315\pythonw.exe", _
        "C:\Python314\pythonw.exe", _
        "C:\Python313\pythonw.exe", _
        "C:\Python312\pythonw.exe")
    For i = 0 To UBound(candidates)
        candidate = candidates(i)
        If fso.FileExists(candidate) Then
            FindPythonw = candidate
            Exit Function
        End If
    Next
    ' Последний шанс — pythonw из PATH.
    FindPythonw = "pythonw.exe"
End Function
