# Builds Vocalys.exe in the project folder with the compiler included in Windows.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$ico = Join-Path $env:TEMP 'vocalys.ico'
Add-Type -AssemblyName System.Drawing
$bmp = New-Object Drawing.Bitmap 256, 256
$g = [Drawing.Graphics]::FromImage($bmp); $g.SmoothingMode = 'AntiAlias'
$path = New-Object Drawing.Drawing2D.GraphicsPath
foreach ($c in @(8, 8, 180), @(168, 8, 270), @(168, 168, 0), @(8, 168, 90)) { $path.AddArc($c[0], $c[1], 80, 80, $c[2], 90) }
$path.CloseFigure()
$g.FillPath((New-Object Drawing.SolidBrush ([Drawing.Color]::FromArgb(11, 92, 102))), $path)
$pen = New-Object Drawing.Pen ([Drawing.Color]::White), 18; $pen.LineJoin = 'Round'; $pen.StartCap = 'Round'; $pen.EndCap = 'Round'
$g.DrawLines($pen, [Drawing.Point[]]@('40,132', '88,132', '112,68', '146,190', '170,132', '216,132'))
$g.Dispose()
$png = New-Object IO.MemoryStream; $bmp.Save($png, 'Png')
$w = New-Object IO.BinaryWriter ([IO.File]::Create($ico))
foreach ($n in 0, 1, 1) { $w.Write([uint16]$n) }
foreach ($n in 0, 0, 0, 0) { $w.Write([byte]$n) }
$w.Write([uint16]1); $w.Write([uint16]32); $w.Write([uint32]$png.Length); $w.Write([uint32]22); $w.Write($png.ToArray()); $w.Close()
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /codepage:65001 /target:winexe /optimize /win32icon:$ico "/out:$root\Vocalys.exe" `
  /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Management.dll /r:System.Core.dll "$PSScriptRoot\Vocalys.cs"
if ($LASTEXITCODE -ne 0) { exit 1 }
Write-Host "Vocalys.exe pret : $root\Vocalys.exe"
