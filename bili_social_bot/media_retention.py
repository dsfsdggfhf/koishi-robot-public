"""Expire reproducible media in the desktop bot's own cache, preserving text history."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import stat
import time

from .utils import project_root, resolve_path

_BV = re.compile(r'BV[A-Za-z0-9]{10}')
_IMAGE = re.compile(r'cover\.jpg|page_first_frames/page_\d{3,4}\.jpg|'
                    r'frames/frame_\d{3,4}(?:_\d{2,3})?\.jpg|storyboards/storyboard_\d{3,4}\.jpg')
_PRODUCT = re.compile(r'video(?:\.temp|\.f\d{1,8})?\.mp4|video\.f\d{1,8}\.m4a|'
                      r'segs/seg_\d{1,4}\.mp4(?:\.part)?|audio\.(?:wav|mp4|m4a|m4s)(?:\.part)?')
_EVENT = re.compile(
    r'^\[([0-9T:-]{19})\] \[(?:INFO|SUCCESS|WARN|ERROR)\] '
    r'(自适应关键帧：|已获取 \d+ 个分P首帧：|命中媒体分析缓存：|开始视觉分析：|视觉分析完成：|'
    r'分段抽帧完成：|故事板生成完成：|Bilidown下载失败 |视频下载失败 |音频转写中[： ]|'
    r'音频转写完成：|媒体理解超时[^B\r\n]{0,64}|减帧理解仍超时[^B\r\n]{0,64})'
    r'(BV[A-Za-z0-9]{10})')


def _real_dir(path):
    return (path.is_dir() and not path.is_symlink() and not path.is_junction()
            and path.resolve(strict=True) == path)


def _protected(root):
    """Do not infer that every video in history is pending, or every download is ours."""
    data = root / 'data'
    ids = set()
    for path in (root / 'config.json', data / 'vision_corrections.jsonl',
                 *data.glob('character_correction_samples*.json')):
        if path.exists():
            ids.update(_BV.findall(path.read_text(encoding='utf-8-sig')))
    for name in ('state.json', 'chat_state.json', 'at_video_tasks.json', 'bilidown_owned_files.json'):
        path = data / name
        if not path.exists():
            continue
        raw = path.read_text(encoding='utf-8-sig')
        payload = json.loads(raw)
        ids.update(re.findall(r'media[/\\]+(BV[A-Za-z0-9]{10})', raw))
        if name == 'at_video_tasks.json':
            ids.update(row.get('bvid') for row in payload['jobs'].values())
        elif name == 'bilidown_owned_files.json':
            ids.update(row.get('bvid') for row in payload['files'].values())
        else:
            for key in ('commenting_videos', 'shared_pending', 'comment_delivery_unknown',
                        'comment_quality_retries', 'dm_role_recognition_pending'):
                ids.update(_BV.findall(str(payload.get(key))))
    return ids


def _work_log(root):
    events = defaultdict(lambda: defaultdict(set))
    logs = root / 'logs'
    for path in (logs / 'supervised_run.log', logs / 'supervised_chat-run.log',
                 logs / 'bot.log', *logs.glob('bot.*.log')):
        if not path.is_file() or path.resolve() != path:
            continue
        with path.open(encoding='utf8', errors='replace') as stream:
            for line in stream:
                if 'BV' not in line or not (match := _EVENT.match(line)):
                    continue
                try:
                    events[match[3]][match[2][:3]].add(datetime.fromisoformat(match[1]).timestamp())
                except ValueError:
                    continue
    return events


def _references(folder, cutoff):
    """An expired analysis is a receipt only for the exact files listed by this BV."""
    refs = defaultdict(list)
    root = project_root()
    for path in folder.glob('*.json'):
        info = path.lstat()
        if (path.resolve(strict=True) != path or not stat.S_ISREG(info.st_mode)
                or info.st_size > 4_000_000 or info.st_mtime >= cutoff):
            return None
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        key = data['cache_key']
        item = data['analysis']
        if (not re.fullmatch('[0-9a-f]{64}', key) or path.name != f'analysis_{key[:16]}.json'
                or item['bvid'] != folder.name):
            return None
        for raw in [*item.get('image_paths', []), *item.get('storyboard_paths', [])]:
            p = root / raw
            if p.is_relative_to(folder):
                refs[p.relative_to(folder).as_posix()].append(info.st_mtime)
    return refs


def _birth(info):
    return getattr(info, 'st_birthtime', info.st_ctime)


def _stale(info, cutoff):
    return (stat.S_ISREG(info.st_mode) and info.st_size > 0
            and not getattr(info, 'st_file_attributes', 0) & 0x400
            and max(info.st_atime, info.st_mtime, _birth(info)) < cutoff)


def _inventory(folder):
    found = {}
    queue = ['']
    while queue:
        sub = queue.pop()
        base = folder / sub
        if not _real_dir(base):
            continue
        with os.scandir(base) as entries:
            for entry in entries:
                if not sub and entry.name in ('frames', 'page_first_frames', 'storyboards', 'segs'):
                    queue.append(entry.name)
                    continue
                if not sub and entry.name.startswith('.analysis-'):
                    return {}  # Private scratch area, possibly an active worker.
                name = f'{sub}/{entry.name}' if sub else entry.name
                if _IMAGE.fullmatch(name) or _PRODUCT.fullmatch(name):
                    found[name] = entry.stat(follow_symlinks=False)
    return found


def _owned(name, files, refs, events):
    """Legacy downloads require multiple recorded task events around creation."""
    info = files[name]
    born = _birth(info)
    if abs(info.st_mtime - born) > 900:
        return False
    if _IMAGE.fullmatch(name) and any(-2 <= when - max(born, info.st_mtime) <= 3600
                                     for when in refs.get(name, ())):
        return True

    def seen(prefix, low, high):
        return any(low <= t - born <= high for t in events.get(prefix, ()))

    began = seen('自适应', -1200, 2) or seen('已获取', -1200, 10)
    finished = any(seen(k, -3, 1200) for k in ('开始视', '视觉分', '分段抽', '故事板', '音频转', '媒体理', '减帧理'))
    if not (began and finished):
        return False
    if name.startswith('frames/'):
        return ((seen('开始视', -3, 1200) or seen('分段抽', -3, 750))
                and sum(k.startswith('frames/') for k in files) >= 2)
    if name.startswith('storyboards/'):
        return seen('故事板', -5, 90)
    if name == 'cover.jpg' or name.startswith('page_first_frames/'):
        return seen('已获取', -3, 120)
    if name.startswith('segs/'):
        index = int(name.split('_')[1].split('.')[0])
        return (seen('分段抽', -3, 900) and any(
            k.startswith(f'frames/frame_{index:03d}') and -2 <= _birth(v) - born <= 120
            for k, v in files.items()))
    if name.startswith('audio.'):
        return seen('音频转', -15, 600) and seen('自适应', -1200, 2)
    if not (seen('Bil', -600, 2) and seen('已获取', -600, 2) and seen('自适应', -1200, 2)):
        return False
    if name == 'video.mp4':
        return any(k.startswith('frames/') and -2 <= _birth(v) - born <= 300 for k, v in files.items())
    # An interrupted merge must have the companion streams and a matching failure.
    return (seen('视频下', -5, 600) and 'video.temp.mp4' in files
            and all(any(p.startswith('video.f') and p.endswith(suffix) and
                        abs(_birth(v) - born) <= 600 for p, v in files.items())
                    for suffix in ('.mp4', '.m4a')))


def _signature(info):
    return info.st_size, info.st_mtime_ns, getattr(info, 'st_birthtime_ns', 0)


def _valid_header(name, header):
    if name.endswith('.jpg'):
        return header.startswith(b'\xff\xd8\xff')
    if name.endswith('.wav'):
        return header[:4] == b'RIFF' and header[8:12] == b'WAVE'
    return header[4:8] in (b'ftyp', b'styp')


@lru_cache(maxsize=1)
def _windows_handles():
    import ctypes
    from ctypes import wintypes as wt
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    create = api.CreateFileW
    create.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
    create.restype = wt.HANDLE
    dispose = api.SetFileInformationByHandle
    dispose.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD]
    dispose.restype = wt.BOOL
    api.CloseHandle.argtypes = [wt.HANDLE]
    return create, api.CloseHandle, dispose


def _remove(path, expected, cutoff):
    """Delete through the same exclusive Windows handle that passed the final checks."""
    if os.name != 'nt' or path.resolve(strict=True) != path:
        return False
    import ctypes
    from ctypes import wintypes as wt
    import msvcrt

    before = path.lstat()
    if (before.st_nlink != 1 or not _stale(before, cutoff)
            or _signature(before) != _signature(expected)):
        return False
    create, close, dispose = _windows_handles()
    # GENERIC_READ | DELETE, no sharing, OPEN_EXISTING, OPEN_REPARSE_POINT
    handle = create(str(path), 0x80010000, 0, None, 3, 0x00200000, None)
    if handle == wt.HANDLE(-1).value:
        return False
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        close(handle)
        raise
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        if (not os.path.samestat(info, before) or info.st_nlink != 1
                or _signature(info) != _signature(before) or not _stale(info, cutoff)
                or path.resolve(strict=True) != path or not _valid_header(path.name, stream.read(12))):
            return False
        flag = wt.BOOL(1)
        if not dispose(handle, 4, ctypes.byref(flag), ctypes.sizeof(flag)):
            return False
    return not path.exists()


def _directories(base):
    for folder in base.iterdir():
        if _BV.fullmatch(folder.name) and _real_dir(folder):
            yield folder
        elif folder.name == 'pages' and _real_dir(folder):
            for page in folder.iterdir():
                if re.fullmatch(r'p[1-9]\d*', page.name) and _real_dir(page):
                    for video in page.iterdir():
                        if _BV.fullmatch(video.name) and _real_dir(video):
                            yield video


def _recent(folder, cutoff):
    marker = folder / '.media-use'
    try:
        info = marker.lstat()
    except FileNotFoundError:
        return False
    return not stat.S_ISREG(info.st_mode) or info.st_size != 0 or info.st_mtime >= cutoff


def _retention(config):
    base = config.get('media_understanding') or {}
    periods = [168]
    for rule in [{}, *config.get('comment_rules', []), *config.get('share_rules', [])]:
        cfg = base | (rule.get('media_understanding') or {})
        if not rule.get('enabled', True) or not cfg.get('analysis_cache_enabled', True):
            continue
        hours = int(cfg.get('analysis_cache_ttl_hours', 168) or 168)
        if hours < 0:
            return None
        periods.append(hours)
    return max(periods) * 3600


def prune_media(config, *, delete=False, busy=lambda: False, report=None, limit=4000):
    """Daily low-priority sweep. Only the built-in project cache can be a target."""
    result = dict(files=0, bytes=0, deleted_files=0, deleted_bytes=0, skipped=0, errors=0, paused=False)
    root = project_root()
    base = root / 'data' / 'media'
    cfg = config.get('media_understanding') or {}
    if busy():
        result["paused"] = True
        return result
    if resolve_path(cfg.get('cache_dir') or 'data/media') != base or not _real_dir(base):
        return result
    retention = _retention(config)
    if retention is None:
        return result
    cutoff = time.time() - retention
    protected = _protected(root)
    work = _work_log(root)
    checked = time.monotonic()
    for i, folder in enumerate(_directories(base)):
        if i % 40 == 0:
            time.sleep(.02)
        if busy():
            result['paused'] = True
            break
        if time.monotonic() - checked > 30:
            protected = _protected(root)
            checked = time.monotonic()
        events = work.get(folder.name, {})
        if folder.name in protected or any(t >= cutoff for ts in events.values() for t in ts):
            continue
        try:
            if _recent(folder, cutoff):
                continue
            files = _inventory(folder)
            if not files or any(not _stale(v, cutoff) for v in files.values()):
                continue
            refs = _references(folder, cutoff)
            if refs is None:
                continue
            candidates = [n for n in files if _owned(n, files, refs, events)]
            # Avoid splitting a cached frame set at the daily batch limit.
            if limit <= 0 or (result['files'] and result['files'] + len(candidates) > limit):
                result['paused'] = True
                return result
            for name in candidates:
                if busy():
                    result['paused'] = True
                    return result
                path = folder / name
                entry = files[name]
                result['files'] += 1
                result['bytes'] += entry.st_size
                if delete:
                    if _recent(folder, cutoff):
                        break
                    if not _remove(path, entry, cutoff):
                        result['skipped'] += 1
                        continue
                    result['deleted_files'] += 1
                    result['deleted_bytes'] += entry.st_size
                if report:
                    report(path.relative_to(base).as_posix(), _signature(entry))
                if result['files'] % 50 == 0:
                    time.sleep(.02)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            result['errors'] += 1
    return result
