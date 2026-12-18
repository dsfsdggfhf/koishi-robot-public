"""Bounded local verification of on-screen text. Never send OCR output to a model."""
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import unicodedata

from .scene_selection import highlights, is_frame


# Static script. The files are passed as JSON on stdin, never as PowerShell code.
_WINDOWS_OCR = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStreamWithContentType, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$method = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Length -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'
} | Select-Object -First 1
function Read-RecognitionResult($operation, $type) {
    $task = $method.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}
$ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $ocr) {exit 2}
$batch = [Console]::In.ReadToEnd() | ConvertFrom-Json
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
foreach ($file in $batch.files) {
    $stream = $null
    $bitmap = $null
    $text = ''
    try {
        $item = Read-RecognitionResult ([Windows.Storage.StorageFile]::GetFileFromPathAsync($file)) ([Windows.Storage.StorageFile])
        $stream = Read-RecognitionResult ($item.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
        $decoder = Read-RecognitionResult ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        if ($decoder.PixelWidth -le 1920 -and $decoder.PixelHeight -le 1920) {
            $bitmap = Read-RecognitionResult ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            $result = Read-RecognitionResult ($ocr.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            $text = ($result.Lines | ForEach-Object { $_.Text }) -join '|'
        }
    } catch { $text = '' }
    finally {
        if ($bitmap) { $bitmap.Dispose() }
        if ($stream) { $stream.Dispose() }
    }
    [Console]::WriteLine((ConvertTo-Json -InputObject ($text.Substring(0,[Math]::Min(480,$text.Length))) -Compress))
}
foreach ($layer in $batch.layers) {
    $bitmap = $null
    $text = ''
    try {
        $bytes = [Convert]::FromBase64String($layer.data)
        $buffer = [System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeBufferExtensions]::AsBuffer($bytes)
        $bitmap = [Windows.Graphics.Imaging.SoftwareBitmap]::CreateCopyFromBuffer(
            $buffer, [Windows.Graphics.Imaging.BitmapPixelFormat]::Gray8, [int]$layer.w, [int]$layer.h)
        $result = Read-RecognitionResult ($ocr.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $text = ($result.Lines | ForEach-Object { $_.Text }) -join '|'
    } catch { $text = '' }
    finally { if ($bitmap) { $bitmap.Dispose() } }
    [Console]::WriteLine((ConvertTo-Json -InputObject ($text.Substring(0,[Math]::Min(480,$text.Length))) -Compress))
}
"""

_CUES = re.compile(r'字幕|对白|漫画|标语|标题卡|宣传|招牌|大字|写着|文字|告示|标牌|字样|歌词|对话框|路牌|横幅|门牌|牌子|广告|字母|字卡|弹窗|台词|台本|对话|气泡|标识|提示框|[“「]')


_NUMBERS = re.compile(r'数字|编号牌|比分|计时|用时|结算|计分|得分|分数|连击|[“「『"]\s*\d{2,}|\d{2,}\s*分\b|score|combo', re.I)
_VERTICAL = re.compile(r'竖排|竖着|横排|印有|题字|落款|封面字|题名|大号字')


def inputs(analysis, cache_dir):
    cues = analysis.title + analysis.vision_text + analysis.premium_vision_text
    if not (_CUES.search(cues) or _NUMBERS.search(cues) or _VERTICAL.search(cues)):
        return []
    if not re.fullmatch(r'BV[0-9A-Za-z]{10}', analysis.bvid):
        return []
    root = (Path(cache_dir).resolve() / analysis.bvid / 'frames')
    if root.resolve() != root:
        return []
    paths = []
    for raw in analysis.image_paths:
        path = Path(raw)
        if (not is_frame(raw) or not re.fullmatch(r'frame_[0-9]{1,6}(?:_[0-9]{2})?\.jpg', path.name)
                or path.absolute().parent != root or path.is_symlink() or not path.is_file()):
            continue
        if 0 < path.stat().st_size <= 4 * 1024 * 1024:
            paths.append(str(path.absolute()))
    return highlights(paths, 12)


def _layers(analysis, paths):
    """Additional bounded OCR passes in memory, each tied to its source frame."""
    cues = analysis.vision_text + analysis.premium_vision_text
    numeric = _NUMBERS.search(cues)
    subtitles = (re.search('双语|字幕|歌词', getattr(analysis, 'title', '') + cues)
                 and any(re.fullmatch(r'frame_[0-9]{1,6}_[0-9]{2}', Path(p).stem) for p in paths))
    if not paths or not (numeric or subtitles):
        return []
    from PIL import Image, ImageChops, ImageFilter
    layers = []
    remaining = 1_250_000

    def add(path, pixels):
        nonlocal remaining
        size = pixels.width * pixels.height
        if size > remaining or pixels.getextrema()[0] == pixels.getextrema()[1]:
            return
        layers.append(dict(frame=Path(path).stem, w=pixels.width, h=pixels.height,
                           data=base64.b64encode(pixels.tobytes()).decode('ascii')))
        remaining -= size

    # Keep the score panel first in the same memory and time budget.
    targets = list(dict.fromkeys([paths[-1], paths[0]])) if numeric else []
    if subtitles:
        targets.extend(p for p in paths if p not in targets)
    for path in targets:
        try:
            with Image.open(path) as image:
                if min(image.size)<48 or max(image.size)>1920:
                    continue
                image.thumbnail((850, 850))
                if numeric and path == paths[-1] and re.search(r'结算|用时|得分|比分|计时|分数|score|combo',cues,re.I):
                    # Small central labels on end screens. Keep decimal points and colons.
                    gray = image.convert('L')
                    w,h = image.size
                    dx,dy = int(w*.33),int(h*.33)
                    mid = gray.crop((dx,dy,w-dx,h-dy))
                    add(path,mid.resize((mid.width*4,mid.height*4),Image.Resampling.LANCZOS))
                    panel = gray.crop((w//4,h//4,w-w//4,h-h//4))
                    add(path,panel.point(lambda x: 255 if x<=130 else 0).resize((w,h)))
                # Suppress a colourful illustration behind large neutral-colour lettering.
                if numeric and path in (paths[0], paths[-1]) and image.width*image.height <= min(remaining,420000):
                    _,sat,value = image.convert('HSV').split()
                    mask = ImageChops.multiply(sat.point(lambda x: 255 if x<50 else 0),
                                               value.point(lambda x: 255 if 60<x<200 else 0))
                    mask = mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
                    add(path,mask.point(lambda x: 255-x))
                if subtitles and remaining:
                    # High-contrast lower captions on bright or textured backgrounds.
                    w, h = image.size
                    band = image.crop((0, h//2, w, int(h*.90))).convert('L')
                    add(path, band.point(lambda x: 255 if x < 245 else 0))
        except (OSError,ValueError,AttributeError,Image.DecompressionBombError):
            continue
    return layers


def _merge_lines(frames, lines):
    if len(lines)!=len(frames):
        return {}
    found = {}
    for frame, raw in zip(frames, lines):
        value = json.loads(raw)
        if not isinstance(value, str):
            continue
        for s in value.split('|'):
            s = unicodedata.normalize('NFC',s).strip()
            # Never glue separate numbers or adjacent signs into a new value.
            s = re.sub(r'(?<!\d) | (?!\d)', '', ' '.join(s.split()))
            if 2 <= len(s) <= 120 and not re.search(r'\d{7}|https?://|@|b23\.tv|www\.|BV\w{10}',s,re.I):
                parts = found.setdefault(frame,[])
                if s not in parts and sum(map(len,parts))+len(parts)+len(s)<=400:
                    parts.append(s)
    return {name:'\n'.join(parts) for name,parts in found.items() if parts}


def read_screen(analysis, cache_dir):
    if os.name != 'nt':
        return {}
    try:
        paths = inputs(analysis, cache_dir)
        if not paths:
            return {}
        try:
            layers = _layers(analysis,paths)
        except ImportError:
            layers = []
        frames = [Path(p).stem for p in paths] + [layer['frame'] for layer in layers]
        program = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        result = subprocess.run(
            [str(program), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', _WINDOWS_OCR],
            input=json.dumps(dict(files=paths,layers=layers)).encode('ascii'), capture_output=True, timeout=7,
            creationflags=subprocess.CREATE_NO_WINDOW, check=True)
        return _merge_lines(frames,result.stdout.decode('utf-8').splitlines())
    except (OSError, KeyError, ValueError, subprocess.SubprocessError):
        return {}
