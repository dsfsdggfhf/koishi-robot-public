"""Private video index. Only validated, canonical Bilibili links leave the account."""
import hashlib
import time
import re
from datetime import datetime
from pathlib import Path

from bilibili_api import video
from . import preferences
from . import catalog_sync
from .personal import safe_note

BV = re.compile(r'BV[0-9A-Za-z]{10}')
BASE = 'https://www.bilibili.com/video/'
NO_RESULT = '我还没找到符合要求又能核实的公开视频。可以换个关键词再试试。'


def refresh(svc):
    path = Path(svc.private)/'watched.json'
    try:
        info = path.stat()
        stamp = (info.st_mtime_ns, info.st_size, info.st_ino)
        if stamp == getattr(svc,'_catalog_stamp',None):
            return
        updated = catalog_sync.read(path)
    except (OSError, ValueError, TypeError, AttributeError):
        return
    svc.watched = updated
    svc._catalog_stamp = stamp
    svc.log('catalog_loaded',count=len(updated['videos']))


def key_for(index,uid):
    return hashlib.sha256((index['seed']+':'+str(uid)).encode()).hexdigest()


def album(store, uid, index, now, forbidden):
    first=store.db.execute("SELECT MIN(at) FROM messages WHERE uid=? AND sender=? AND at>0",(uid,uid)).fetchone()[0]
    starts=[datetime.fromtimestamp(first,now.tzinfo).date()] if first else []
    counts=dict(store.db.execute("""SELECT kind,COUNT(*) FROM jobs j
        WHERE uid=? AND status='sent' AND kind IN ('dm','morning','nightly')
        AND id NOT IN (SELECT child.value FROM jobs p,json_each(p.payload,'$.merged_ids') child
                       WHERE p.uid=? AND p.kind='dm' AND child.type='text') GROUP BY kind""",(uid,uid)))
    lines=[]
    if index:
        joint=index['shared'].get(key_for(index,uid),{})
        ordered=sorted(joint,key=joint.get,reverse=True)
        if ordered:
            starts.append(datetime.fromisoformat(joint[ordered[-1]]).date())
        lines.append(f"截至{index['as_of']}，一起看过 {len(ordered)} 个不同的视频。")
        for bv in ordered[:3]:
            title=index['videos'].get(bv,{}).get('title','')[:24]
            if safe_note(title,forbidden):lines.append('· '+title)
    else:
        lines.append('共同观看记录暂时不可用。')
    age=(now.date()-min(starts)).days+1 if starts else 0
    intro=f'从最早可查的互动算起，今天是第 {age} 天。' if age>0 else '还没有能核对的初次互动日期。'
    return '\n'.join(['【我们的互动纪念册】',intro,
        '云端已成功回复私信 %d 次，送出早晚安 %d 次。'%(counts.get('dm',0),counts.get('morning',0)+counts.get('nightly',0)),*lines])


def query(text):
    text=re.sub(r'^(?:你能不能|能不能|可不可以|你能|可以)(?=给我推荐|推荐)','',text)
    text=re.sub(r'[吗呢吧？?！!。~～]+$','',text)
    m=re.fullmatch(r'(?:请|帮我|给我|恋恋[，,]?)?(?:按需)?(?:视频推荐|推荐视频|推荐个视频|推荐一个视频|来个视频|换一个视频)(?:[：: ]+(.{0,30}))?',text)
    if m:return m[1] or ''
    m=re.fullmatch(r'(?:请|帮我|给我)?推荐(?:一?[个条部]|几条)?(.{0,24}?)的?视频(?:链接|吧|给我)?[！!。~～]*',text)
    if not m:return None
    return re.sub(r'^(?:你|恋恋)?(?:之前|最近)?(?:看过|看了|喜欢)(?:的)?','',m[1])


def _terms(value):
    return [s.casefold() for s in re.split(r'[，,、 &/。？！?！]+',value.strip()) if s]


def candidates(store,uid,index,topic):
    if not index:return []
    pref=preferences.context(store,uid)
    words=_terms(topic)
    preferred=_terms(pref.get('兴趣',''))
    excluded=_terms(pref.get('不喜欢',''))
    recent=store.get('recommended:'+uid,[])
    seen=index['shared'].get(key_for(index,uid),{})
    ranks=[]
    for bv,record in index['videos'].items():
        if not BV.fullmatch(bv):continue
        data=' '.join([record['title'],*record['tags']]).casefold()
        if any(t in data for t in excluded):continue
        hits=sum(w in data for w in words)
        if words and not hits:continue
        ranks.append((bv not in recent,hits,sum(w in data for w in preferred),bv not in seen,
                      hashlib.sha256((uid+bv).encode()).hexdigest(),bv))
    return [r[-1] for r in sorted(ranks,reverse=True)[:3]]


def approved(body,bvid,index,forbidden):
    if not bvid or not BV.fullmatch(bvid) or bvid not in index.get('videos',{}):return False
    title,sep,url=body.partition('\n')
    expected='推荐你看看《'+index['videos'][bvid]['title'][:38]+'》'
    return bool(sep and title==expected and url==BASE+bvid and safe_note(title,forbidden))


async def choose(svc,uid,topic):
    index=getattr(svc,'watched',{})
    forbidden=svc.cfg.get('forbidden_words',[])
    for bv in candidates(svc.store,uid,index,topic):
        try:
            info=await svc.read_api(lambda: video.Video(bvid=bv).get_info())
        except Exception:
            if svc.store.get('pause_until',0)>time.time():break
            continue
        if not isinstance(info,dict) or info.get('bvid')!=bv or info.get('state')!=0:continue
        rights=info.get('rights') or {}
        if not isinstance(rights,dict) or not isinstance(info.get('title'),str):continue
        if any(rights.get(k) for k in ('pay','ugc_pay','area_limit','is_upower_exclusive','is_upower_play')):continue
        title=(info.get('title') or '').strip()
        if not title or title != index['videos'][bv]['title'] or not safe_note(title,forbidden):continue
        body='推荐你看看《'+title[:38]+'》\n'+BASE+bv
        if approved(body,bv,index,forbidden):return body,bv
    return NO_RESULT,''
