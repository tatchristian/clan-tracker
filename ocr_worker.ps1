$ErrorActionPreference = "Stop"
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Runtime.WindowsRuntime

Add-Type -TypeDefinition '
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;

public class DpiHelper {
    [DllImport("shcore.dll")] public static extern int SetProcessDpiAwareness(int v);
}

public static class ColorMaskHelper {
    public static void Apply(Bitmap bmp, string mode) {
        int w = bmp.Width, h = bmp.Height;
        Rectangle rect = new Rectangle(0, 0, w, h);
        BitmapData data = bmp.LockBits(rect, ImageLockMode.ReadWrite, PixelFormat.Format32bppArgb);
        int bytes = Math.Abs(data.Stride) * h;
        byte[] buf = new byte[bytes];
        Marshal.Copy(data.Scan0, buf, 0, bytes);
        bool isHonor = mode == "honor";
        for (int y = 0; y < h; y++) {
            int row = y * data.Stride;
            for (int x = 0; x < w; x++) {
                int i = row + x * 4;
                byte b = buf[i], g = buf[i + 1], r = buf[i + 2];
                bool keep = isHonor
                    ? (g >= 160 && g >= (r + 18) && b >= 95 && r <= 185)
                    : (r >= 180 && g >= 130 && b <= 130 && r >= (b + 60));
                byte v = keep ? (byte)0 : (byte)255;
                buf[i] = v; buf[i + 1] = v; buf[i + 2] = v; buf[i + 3] = 255;
            }
        }
        Marshal.Copy(buf, 0, data.Scan0, bytes);
        bmp.UnlockBits(data);
    }
}
' -ReferencedAssemblies System.Drawing -ErrorAction SilentlyContinue
try { [DpiHelper]::SetProcessDpiAwareness(2) | Out-Null } catch {}

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

[Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime] | Out-Null

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    $lang = New-Object Windows.Globalization.Language("en-US")
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
}

function Run-OcrOnBitmap([System.Drawing.Bitmap]$srcBmp, [double]$cx, [double]$cy, [double]$cw, [double]$ch, [double]$scale, [string]$colorFilter) {
    $fullW = $srcBmp.Width
    $fullH = $srcBmp.Height
    $sx = [int][math]::Floor($fullW * $cx)
    $sy = [int][math]::Floor($fullH * $cy)
    $sw = [int][math]::Max(1, [math]::Floor($fullW * $cw))
    $sh = [int][math]::Max(1, [math]::Floor($fullH * $ch))
    $dw = [int][math]::Max(1, [math]::Floor($sw * $scale))
    $dh = [int][math]::Max(1, [math]::Floor($sh * $scale))

    $workBmp = $srcBmp
    $ownsWork = $false
    if ($cw -lt 0.999 -or $ch -lt 0.999 -or $cx -gt 0.001 -or $cy -gt 0.001 -or $scale -gt 1.01 -or $colorFilter -ne "") {
        $workBmp = New-Object System.Drawing.Bitmap($dw, $dh)
        $g = [System.Drawing.Graphics]::FromImage($workBmp)
        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g.DrawImage($srcBmp, (New-Object System.Drawing.Rectangle(0, 0, $dw, $dh)), (New-Object System.Drawing.Rectangle($sx, $sy, $sw, $sh)), [System.Drawing.GraphicsUnit]::Pixel)
        $g.Dispose()
        $ownsWork = $true
        if ($colorFilter -eq "honor" -or $colorFilter -eq "glory") {
            [ColorMaskHelper]::Apply($workBmp, $colorFilter)
        }
    }

    $ms = New-Object System.IO.MemoryStream
    $workBmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
    if ($ownsWork) { $workBmp.Dispose() }
    $bytes = $ms.ToArray()
    $ms.Dispose()

    $ras = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $outStream = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForWrite($ras)
    $outStream.Write($bytes, 0, $bytes.Length)
    $outStream.Flush()
    $ras.Seek(0)

    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $swBmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $ocrResult = Await ($engine.RecognizeAsync($swBmp)) ([Windows.Media.Ocr.OcrResult])
    $swBmp.Dispose()
    $ras.Dispose()

    $linesOut = @()
    foreach ($line in $ocrResult.Lines) {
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
        }
        if ($line.Words.Count -gt 0) {
            # Map coordinates back into full-image pixel space.
            $fx = $sx + ($minX / $scale)
            $fy = $sy + ($minY / $scale)
            $fw = ($maxX - $minX) / $scale
            $fh = ($maxY - $minY) / $scale
            $linesOut += @{
                text = $line.Text
                x = [math]::Round($fx, 1)
                y = [math]::Round($fy, 1)
                w = [math]::Round($fw, 1)
                h = [math]::Round($fh, 1)
            }
        }
    }

    return @{
        width = $fullW
        height = $fullH
        lines = $linesOut
    }
}

while ($true) {
    $rawLine = [Console]::In.ReadLine()
    if ($null -eq $rawLine) { break }
    $trimmed = $rawLine.Trim()
    if ($trimmed -eq "" -or $trimmed -eq "EXIT") { break }

    try {
        $req = $trimmed | ConvertFrom-Json
        $cx = if ($null -ne $req.crop) { [double]$req.crop[0] } else { 0.0 }
        $cy = if ($null -ne $req.crop) { [double]$req.crop[1] } else { 0.0 }
        $cw = if ($null -ne $req.crop) { [double]$req.crop[2] } else { 1.0 }
        $ch = if ($null -ne $req.crop) { [double]$req.crop[3] } else { 1.0 }
        $scale = if ($null -ne $req.scale) { [double]$req.scale } else { 1.0 }
        $colorFilter = if ($null -ne $req.color_filter) { [string]$req.color_filter } else { "" }

        if ($req.cmd -eq "capture_ocr") {
            $bmp = New-Object System.Drawing.Bitmap([int]$req.width, [int]$req.height)
            $g = [System.Drawing.Graphics]::FromImage($bmp)
            $g.CopyFromScreen([int]$req.left, [int]$req.top, 0, 0, $bmp.Size)
            $g.Dispose()
            if ($req.out_path -and $req.out_path -ne "") {
                $bmp.Save([string]$req.out_path, [System.Drawing.Imaging.ImageFormat]::Png)
            }
            $res = Run-OcrOnBitmap $bmp $cx $cy $cw $ch $scale $colorFilter
            $bmp.Dispose()
            [Console]::Out.WriteLine(($res | ConvertTo-Json -Depth 5 -Compress))
            [Console]::Out.Flush()
        }
        elseif ($req.cmd -eq "ocr_file") {
            $bmp = [System.Drawing.Bitmap]::FromFile([string]$req.path)
            $res = Run-OcrOnBitmap $bmp $cx $cy $cw $ch $scale $colorFilter
            $bmp.Dispose()
            [Console]::Out.WriteLine(($res | ConvertTo-Json -Depth 5 -Compress))
            [Console]::Out.Flush()
        }
    }
    catch {
        $errObj = @{ error = $_.Exception.Message }
        [Console]::Out.WriteLine(($errObj | ConvertTo-Json -Compress))
        [Console]::Out.Flush()
    }
}
