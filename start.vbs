Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

' 1. Lock working directory to script folder
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = baseDir

' 2. Check if Python is installed and in PATH
pyCheck = shell.Run("cmd /c where python >nul 2>nul", 0, True)
If pyCheck <> 0 Then
    MsgBox "Python environment not found! Please install Python 3.9+ and check 'Add Python to PATH'.", 16, "WindCine Startup Error"
    WScript.Quit 1
End If

' 3. Silently check if required packages are installed
pkgCheck = shell.Run("cmd /c python -c ""import fastapi, uvicorn, requests, pystray, PIL"" >nul 2>nul", 0, True)
If pkgCheck <> 0 Then
    ' Open visible console window to install missing packages
    If fso.FileExists(baseDir & "\requirements.txt") Then
        installCmd = "cmd /c echo Missing packages detected. Installing dependencies... && python -m pip install -r requirements.txt || pause"
    Else
        installCmd = "cmd /c echo Missing packages detected. Installing dependencies... && python -m pip install fastapi uvicorn requests pystray pillow || pause"
    End If
    shell.Run installCmd, 1, True

    ' Re-verify packages after installation
    pkgCheck2 = shell.Run("cmd /c python -c ""import fastapi, uvicorn, requests, pystray, PIL"" >nul 2>nul", 0, True)
    If pkgCheck2 <> 0 Then
        MsgBox "Failed to install required Python packages. Please check your network or pip configuration and try again.", 16, "WindCine Startup Error"
        WScript.Quit 1
    End If
End If

' 5. Launch main.py silently without console window
shell.Run "pythonw main.py", 0, False
