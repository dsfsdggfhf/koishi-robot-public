"""Create a private snapshot of completed video invitations. No API calls or uploads."""
import argparse
import hashlib
import json
import os
import re
import secrets
from datetime import date
from pathlib import Path


def catalog(jobs, *, seed=None):
    seed = seed or secrets.token_hex(16)
    videos, shared = {}, {}
    for j in jobs:
        if j.get('status') != 'done' or j.get('phase') not in ('reply_sent','root_sending'):
            continue
        video, analysis = j.get('video') or {}, j.get('analysis') or {}
        bvid = j.get('bvid','')
        if not re.fullmatch(r'BV[0-9A-Za-z]{10}',bvid) or bvid != analysis.get('bvid') or bvid != video.get('bvid'):
            continue
        if not any(analysis.get(k) for k in ('vision_text','premium_vision_text','subtitle_text','audio_text')):
            continue
        day = str(j.get('created_at',''))[:10]
        try:date.fromisoformat(day)
        except ValueError:continue
        title = str(video.get('title') or '').strip()
        unsafe = r'https?://|b23\.tv/|www\.|[\x00-\x1f]'
        if not title or re.search(unsafe,title,re.I):continue
        videos[bvid] = dict(title=title[:90], tags=[s[:24] for s in (video.get('tags') or [])[:16]
                            if isinstance(s,str) and not re.search(unsafe,s,re.I)])
        uid = str(j.get('uid') or '')
        if uid.isdigit():
            owner=hashlib.sha256((seed+':'+uid).encode()).hexdigest()
            shared.setdefault(owner,{})[bvid] = day
    return dict(as_of=date.today().isoformat(),seed=seed,videos=videos,shared=shared)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=Path('data/at_video_tasks.json'))
    parser.add_argument('--output',type=Path,default=Path('data/watched.json'))
    args=parser.parse_args()
    jobs=json.loads(args.source.read_text('utf-8-sig'))['jobs']
    snapshot=catalog(jobs.values())
    if not snapshot['videos']:raise ValueError('empty_catalog')
    if args.source.resolve()==args.output.resolve():raise ValueError('cannot_replace_invitation_log')
    with args.output.with_suffix('.json.tmp').open('x',encoding='utf8') as out:
        json.dump(snapshot,out,ensure_ascii=False)
    os.replace(args.output.with_suffix('.json.tmp'),args.output)
    print('exported',snapshot['as_of'],len(snapshot['videos']),'videos')


if __name__ == '__main__':
    main()
