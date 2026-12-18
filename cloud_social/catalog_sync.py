"""Signed transfer of a fixed-format watched-video snapshot, separate from backup data."""
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

MAX_BYTES = 2 * 1024 * 1024
CONTEXT = b'koishi-watched-v1\n'
BV = re.compile(r'BV[0-9A-Za-z]{10}')
DIGEST = re.compile(r'[0-9a-f]{64}')


def _text(s, limit):
    return isinstance(s,str) and len(s)<=limit and not re.search(
        r'[\x00-\x1f]|https?://|b23\.tv/|www\.',s,re.I)


def validate(data):
    """Reject extra fields, invalid dates, unrecognised participants and links."""
    if (not isinstance(data,dict) or set(data) != {'videos','shared','as_of','seed'}
            or not isinstance(data['seed'],str) or not re.fullmatch(r'[a-f0-9]{32}',data['seed'])):
        raise ValueError('catalog_format')
    end = date.fromisoformat(data['as_of'])
    videos, shared = data['videos'], data['shared']
    if not isinstance(videos,dict) or not videos or not isinstance(shared,dict):
        raise ValueError('catalog_empty')
    for bv, item in videos.items():
        if (not BV.fullmatch(bv) or not isinstance(item,dict) or set(item) != {'title','tags'}
                or not _text(item['title'],90) or not item['title'].strip()
                or not isinstance(item['tags'],list) or len(item['tags'])>16
                or not all(_text(tag,24) for tag in item['tags'])):
            raise ValueError('catalog_video')
    for owner, entries in shared.items():
        if not DIGEST.fullmatch(owner) or not isinstance(entries,dict):
            raise ValueError('catalog_owner')
        for bv, day in entries.items():
            if bv not in videos or date.fromisoformat(day)>end:
                raise ValueError('catalog_reference')
    return data


def read(path):
    if path.is_symlink() or path.stat().st_size>MAX_BYTES:
        raise ValueError('catalog_size')
    return validate(json.loads(path.read_bytes()))


def _replace(path, raw):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as output:
        tmp = Path(output.name)
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())
    try:
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def version(data):
    # Never return the private index or a participant's identifier to a caller.
    return hashlib.sha256(json.dumps(
        [data['videos'],data['shared']],sort_keys=True,separators=(',',':')).encode()).hexdigest()


def signed(data, key):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    raw = json.dumps(validate(data),separators=(',',':')).encode('ascii')
    if len(raw)>MAX_BYTES:
        raise ValueError('catalog_size')
    issued = str(int(time.time()))
    signature = Ed25519PrivateKey.from_private_bytes(key).sign(CONTEXT+issued.encode()+b'\n'+raw)
    header = dict(action='catalog-v1', issued=issued, signature=signature.hex())
    return json.dumps(header)+'\n'+raw.decode('ascii')+'\n'


def accept(private, header, stream):
    """Only signed data can reach this one file. Never take a path from the wire."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    issue = header['issued']
    if not re.fullmatch('[0-9]{10}',issue) or abs(time.time()-int(issue))>600:
        raise ValueError('catalog_clock')
    public = Ed25519PublicKey.from_public_bytes((private/'catalog-verify.pub').read_bytes())
    raw = stream.readline(MAX_BYTES+2).rstrip('\n').encode('ascii')
    if not raw or len(raw)>MAX_BYTES:
        raise ValueError('catalog_size')
    public.verify(bytes.fromhex(header['signature']),CONTEXT+issue.encode()+b'\n'+raw)
    new = validate(json.loads(raw))
    path = private/'watched.json'
    # Serialise transfers only. The bot reads an atomic snapshot without this lock.
    with (private/'catalog-verify.pub').open('rb') as lock:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX)
        if path.exists():
            old = read(path)
            if (new['seed']!=old['seed'] or new['as_of']<old['as_of']
                    or old['videos'].keys()-new['videos'].keys()
                    or any(entries.keys()-new['shared'].get(k,{}).keys()
                           for k,entries in old['shared'].items())):
                raise ValueError('catalog_regression')
            if version(new)==version(old):
                return 'unchanged'
            if int(issue)<int(path.stat().st_mtime):
                raise ValueError('catalog_stale')
        _replace(path,raw)
    return 'updated'


def publish(client, settings, build):
    """Optional, after the backup verification receipt. Never read the message database."""
    cfg = json.loads(settings.read_text(encoding='utf-8-sig'))
    source = Path(cfg['source'])
    if source.is_symlink() or source.name!='at_video_tasks.json':
        raise ValueError('catalog_input')
    state = settings.with_name('watched-sync-state.json')
    previous = json.loads(state.read_text('utf8')) if state.is_file() else {}
    stat = source.stat()
    mark = [stat.st_mtime_ns,stat.st_size]
    if mark==previous.get('mark'):
        return 'unchanged'
    jobs = json.loads(source.read_text('utf-8-sig'))['jobs']
    data = validate(build(jobs.values(),seed=cfg['seed']))
    digest = version(data)
    result = 'unchanged'
    if digest!=previous.get('digest'):
        key = settings.with_name('catalog-sign.key')
        if key.is_symlink() or not key.is_file() or (os.name!='nt' and key.stat().st_mode & 0o077):
            raise PermissionError('catalog_private_key')
        body = signed(data,key.read_bytes())
        stdin,stdout,_ = client.exec_command('backup-export',timeout=25)
        stdin.write(body)
        stdin.flush()
        stdin.channel.shutdown_write()
        result = stdout.read(32).decode('ascii').strip()
        if stdout.channel.recv_exit_status() or result not in ('updated','unchanged'):
            raise RuntimeError('catalog_not_confirmed')
    _replace(state,json.dumps(dict(mark=mark,digest=digest,count=len(data['videos']))).encode())
    return result
