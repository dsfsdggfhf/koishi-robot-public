"""Low-cost inputs to scene selection, comment review and quality reporting."""
from datetime import datetime
import hashlib
import re
import sys
import wave


def silent_wav(path):
    """Skip ASR only for a complete, effectively silent 16-bit PCM clip."""
    if sys.byteorder!='little':
        return False
    try:
        with wave.open(str(path),'rb') as src:
            count=src.getnframes()
            channels=src.getnchannels()
            if (src.getsampwidth()!=2 or src.getcomptype()!='NONE' or not count
                    or count*channels>10_000_000):
                return False
            while count>0:
                n=min(count,8192)
                block=src.readframes(n)
                if len(block)!=2*channels*n:
                    return False
                samples=memoryview(block).cast('h')
                if max(samples)>8 or min(samples)<-8:
                    return False
                count-=n
        return True
    except (OSError,ValueError,EOFError,wave.Error):
        return False


def speech_lines(segments):
    """Respect decoder confidence. Repeated low-confidence loops are poor speech evidence."""
    lines=[]
    for segment in segments:
        def value(key,default):
            return segment.get(key,default) if isinstance(segment,dict) else getattr(segment,key,default)
        text=str(value('text','') or '').strip()
        if not text:
            continue
        low=(value('avg_logprob',0) or 0)<-1
        if low and ((value('no_speech_prob',0) or 0)>.6 or (value('compression_ratio',0) or 0)>2.4):
            continue
        if low and lines and lines[-1]==text:
            continue
        lines.append(text)
    return '\n'.join(lines)


def corroborated_speech(candidate, analysis):
    """Only reinstate a short ASR result, never promote OCR to dialogue."""
    if (not candidate or analysis.music_identify_text or analysis.audio_text
            or analysis.subtitle_text or len(candidate) > 12):
        return ''
    def plain(s):
        return re.sub(r'[\s，。！？、,.!?…]+', '', s)
    words = plain(candidate)
    if (not re.fullmatch(r'[\u4e00-\u9fff]{4,8}', words) or len(set(words)) < 3
            or words in plain(analysis.title)
            or re.search(r'感谢|谢谢|观看|关注|点赞|字幕|投币|开始|结束|继续|退出|暂停|完成|'
                         r'分享|重试|返回|菜单|广告|提示|收藏|三连|频道|订阅|播放', words)):
        return ''
    matches = sum(any(plain(line) == words for line in group.splitlines())
                  for group in (analysis.screen_lines or {}).values())
    return candidate if matches >= 2 else ''


def audio_source(analysis):
    sources=[]
    if (getattr(analysis,'subtitle_text','') or '').strip():
        sources.append('subtitle')
    if (getattr(analysis,'audio_text','') or '').strip():
        sources.append('transcript')
    if (getattr(analysis,'music_identify_text','') or '').strip():
        sources.append('music')
    return '+'.join(sources) or 'unverified'


_EPISODE=re.compile(r'第\s*(\d{1,4})\s*[集话期章回]|(?<![a-z])(?:ep|part)\.?\s*(\d{1,4})\b',re.I)


def series(item):
    """Only a numbered series by the same uploader. Store no names or raw title."""
    title=str(item.title or '')
    matches=list(_EPISODE.finditer(title))
    if len(matches)!=1:
        return {}
    m=matches[0]
    stem=re.sub(r'[\W_]+','',title[:m.start()]).casefold()
    owner=(getattr(item,'raw',{}) or {}).get('owner') or {}
    mid=owner.get('mid') if isinstance(owner,dict) else None
    uploader=('mid:'+str(mid)) if mid else str(getattr(item,'author','') or '').strip()
    if len(stem)<4 or not uploader:
        return {}
    key=hashlib.blake2s((uploader+'\0'+stem).encode(),digest_size=12).hexdigest()
    return dict(series_key=key,episode=int(m[1] or m[2]))


def continuity(item,history):
    meta=series(item)
    if not meta:
        return None
    return next((r for r in reversed(history) if r.get('action')=='comment_sent'
                 and r.get('series_key')==meta['series_key'] and r.get('episode')==meta['episode']-1
                 and r.get('bvid')!=item.bvid),None)


def explicit_feedback(history):
    """Use a bounded set of independent threads. Silence and new topics cast no vote."""
    last={}
    votes={}
    for row in history[-300:]:
        if row.get('action') not in ('at_reply','comment_auto_reply','dynamic_comment_reply'):
            continue
        key=tuple(str(row.get(k) or '') for k in ('uid','aid','root_id'))
        if not all(key):
            continue
        try:
            t=datetime.fromisoformat(row['time']).timestamp()
        except (TypeError,KeyError,ValueError,OverflowError,OSError):
            continue
        prev=last.get(key)
        signal=row.get('incoming_signal')
        if (prev and 0<t-prev[0]<=900 and prev[1]>40 and signal in ('negative','positive','corrected')):
            votes[key[0]]=signal
        last[key]=(t,row.get('reply_chars') or 0)
    if len(votes)<4:
        return ''
    if sum(v=='corrected' for v in votes.values())*2>=len(votes):
        return 'cautious'
    if sum(v=='negative' for v in votes.values())*3>=2*len(votes):
        return 'brief'
    return ''


def direction(analysis,rule):
    result=''
    source=audio_source(analysis)
    if source=='music':
        result+='只有曲目指纹。不能据此写演奏、唱词、说话人或具体声音。'
    elif source=='unverified':
        result+='没核准声音或台词。只聊画面中的具体变化。'
    elif 'transcript' in source:
        result+='语音转写不标说话者。不要把某句台词指给画面中的人。'
    if rule.get('_series_continues'):
        result+='上一集已有评论。本次换个细节切入，只说本集明示的内容，不续写前情。'
    if rule.get('_audience_signal')=='cautious':
        result+='近期多次被纠错。只选能直接核对的动作，不补动机或人物关系。'
    return result
