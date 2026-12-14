param(
    [Parameter(Mandatory=$true)]
    [string]$ImagePath,
    [double]$CropX = 0.0,
    [double]$CropY = 0.0,
    [double]$CropW = 1.0,
    [double]$CropH = 1.0,
    [double]$Scale = 1.0
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Runtime.WindowsRuntime

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime] | Out-Null

$resolvedPath = (Resolve-Path $ImagePath).Path
$tempPath = $null
$ocrInputPath = $resolvedPath

if ($CropW -lt 0.999 -or $CropH -lt 0.999 -or $CropX -gt 0.001 -or $CropY -gt 0.001 -or $Scale -gt 1.01) {
    Add-Type -AssemblyName System.Drawing
    $src = [System.Drawing.Bitmap]::FromFile($resolvedPath)
    $sx = [int][math]::Floor($src.Width * $CropX)
    $sy = [int][math]::Floor($src.Height * $CropY)
    $sw = [int][math]::Max(1, [math]::Floor($src.Width * $CropW))
    $sh = [int][math]::Max(1, [math]::Floor($src.Height * $CropH))
    $dw = [int][math]::Max(1, [math]::Floor($sw * $Scale))
    $dh = [int][math]::Max(1, [math]::Floor($sh * $Scale))
    $dst = New-Object System.Drawing.Bitmap($dw, $dh)
    $g = [System.Drawing.Graphics]::FromImage($dst)
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $g.DrawImage($src, (New-Object System.Drawing.Rectangle(0, 0, $dw, $dh)), (New-Object System.Drawing.Rectangle($sx, $sy, $sw, $sh)), [System.Drawing.GraphicsUnit]::Pixel)
    $g.Dispose()
    $src.Dispose()
    $tempPath = [System.IO.Path]::ChangeExtension([System.IO.Path]::GetTempFileName(), ".png")
    $dst.Save($tempPath, [System.Drawing.Imaging.ImageFormat]::Png)
    $dst.Dispose()
    $ocrInputPath = $tempPath
}

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ocrInputPath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$stream.Dispose()
if ($null -ne $tempPath -and (Test-Path $tempPath)) { Remove-Item $tempPath -Force -ErrorAction SilentlyContinue }

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    $lang = New-Object Windows.Globalization.Language("en-US")
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
}

$ocrResult = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

$linesOut = @()
foreach ($line in $ocrResult.Lines) {
    $wordsOut = @()
    $minX = [double]::MaxValue
    $minY = [double]::MaxValue
    $maxX = 0.0
    $maxY = 0.0

    foreach ($w in $line.Words) {
        $r = $w.BoundingRect
        if ($r.X -lt $minX) { $minX = $r.X }
        if ($r.Y -lt $minY) { $minY = $r.Y }
        if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
        if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }

        $wordsOut += @{
            text = $w.Text
            x = [math]::Round($r.X, 1)
            y = [math]::Round($r.Y, 1)
            w = [math]::Round($r.Width, 1)
            h = [math]::Round($r.Height, 1)
        }
    }

    if ($wordsOut.Count -gt 0) {
        $linesOut += @{
            text = $line.Text
            x = [math]::Round($minX, 1)
            y = [math]::Round($minY, 1)
            w = [math]::Round(($maxX - $minX), 1)
            h = [math]::Round(($maxY - $minY), 1)
            words = $wordsOut
        }
    }
}

$out = @{
    width = $bitmap.PixelWidth
    height = $bitmap.PixelHeight
    lines = $linesOut
}

$out | ConvertTo-Json -Depth 5 -Compress
