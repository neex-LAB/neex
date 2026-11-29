# Creates the Neex shortcut on the Desktop and in the Start menu.
# Run: powershell -ExecutionPolicy Bypass -File launcher\install-shortcut.ps1

$ErrorActionPreference = "Stop"

$project = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$launcher = Join-Path $project "launcher\Neex.vbs"
$icon = Join-Path $project "assets\neex.ico"
$desktop = [Environment]::GetFolderPath("Desktop")
$startMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Neex.lnk"

if (-not (Test-Path $launcher)) { throw "Missing $launcher" }
if (-not (Test-Path $icon)) { throw "Missing $icon" }

$shell = New-Object -ComObject WScript.Shell

function New-NeexShortcut([string]$path) {
    $shortcut = $shell.CreateShortcut($path)
    $shortcut.TargetPath = "$env:WINDIR\System32\wscript.exe"
    $shortcut.Arguments = "`"$launcher`""
    $shortcut.WorkingDirectory = $project
    $shortcut.IconLocation = "$icon,0"
    $shortcut.Description = "Neex - your sound"
    $shortcut.WindowStyle = 1
    $shortcut.Save()
}

New-NeexShortcut (Join-Path $desktop "Neex.lnk")
New-NeexShortcut $startMenu

Write-Output "Done: Neex shortcut created on the Desktop and in the Start menu."
