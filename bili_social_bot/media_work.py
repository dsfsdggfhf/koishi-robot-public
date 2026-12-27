"""Isolated per-analysis scratch files. Legacy media and user downloads are never adopted."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import os
import re
import stat
import tempfile

_current = ContextVar('media_job', default=None)
_INTERMEDIATE = re.compile(r'(?:video|audio|seg_\d{1,4})(?:\.f[\w-]{1,40})?'
                           r'\.(?:mp4|wav|m4a|m4s|webm|mkv|mov|flv|opus|ogg|mp3|aac)(?:\.part|\.ytdl|\.tmp)?',re.I)


def _regular(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or path.resolve(strict=True)!=path:
        return None
    return info.st_dev,info.st_ino,info.st_mtime_ns,info.st_size


class Scratch:
    def __init__(self,root,bvid):
        self.base=Path(root).absolute()
        self.bvid=bvid
        self.path=None
        self.released=0

    def folder(self):
        if self.path is None:
            if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',self.bvid):
                raise ValueError('invalid video directory')
            parent=self.base/self.bvid
            parent.mkdir(parents=True,exist_ok=True)
            if parent.resolve(strict=True)!=parent:
                raise ValueError('redirected video directory')
            path=Path(tempfile.mkdtemp(prefix='.analysis-',dir=parent))
            self.token=os.urandom(24)
            receipt=path/'.owner'
            with receipt.open('xb') as handle:
                handle.write(self.token)
            self.identity=_regular(receipt)
            self.path=path
        return self.path

    def _owns(self):
        proof=self.path/'.owner'
        return (self.path.resolve(strict=True)==self.path and self.identity
                and _regular(proof)==self.identity and proof.read_bytes()==self.token)

    def finish(self):
        if self.path is None:
            return
        try:
            if not self._owns():
                return
            for folder in (self.path/'segs',self.path):
                if not folder.is_dir() or folder.resolve(strict=True)!=folder:
                    continue
                for file in folder.iterdir():
                    if not _INTERMEDIATE.fullmatch(file.name):
                        continue
                    try:
                        stamp=_regular(file)
                        if stamp and self._owns() and _regular(file)==stamp:
                            file.unlink()
                            self.released+=stamp[-1]
                    except OSError:
                        continue
                if folder!=self.path and not any(folder.iterdir()):
                    folder.rmdir()
            if self._owns() and all(p.name=='.owner' for p in self.path.iterdir()):
                (self.path/'.owner').unlink()
                self.path.rmdir()
        except (OSError,RuntimeError):
            # Leave unknown or in-use files alone, including any replaced path.
            return


def _mark_use(task):
    # Cache hits may read only JSON. Record them without refreshing the analysis TTL.
    if not re.fullmatch(r'BV[A-Za-z0-9]{10}', task.bvid):
        return
    parent = task.base / task.bvid
    try:
        if not parent.is_dir() or parent.resolve(strict=True) != parent:
            return
        marker = parent / '.media-use'
        if not marker.exists():
            marker.touch(exist_ok=False)
        elif _regular(marker) and not marker.stat().st_size:
            os.utime(marker, None)
    except (OSError, RuntimeError, NotImplementedError):
        pass


@contextmanager
def analysis_job(root,bvid):
    task=Scratch(root,bvid)
    _mark_use(task)
    token=_current.set(task)
    try:
        yield task
    finally:
        _current.reset(token)
        task.finish()
        _mark_use(task)


def folder(root,bvid):
    task=_current.get()
    if task is None:
        # Helper calls outside analyze() have no cleanup authority.
        return Path(root)/bvid
    if task.bvid!=bvid or task.base!=Path(root).absolute():
        raise ValueError('cross-task media access')
    return task.folder()
