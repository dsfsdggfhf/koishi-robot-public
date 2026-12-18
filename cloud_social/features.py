"""Opt-in private commands. No sender or model outside the existing service."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from . import personal, play, watched

TZ = ZoneInfo('Asia/Shanghai')
MENU = ('【恋恋的口袋】直接发下面的短句试试吧～\n'
        '表情包仓库｜发个开心的表情包\n功能建议箱｜建议 增加…\n'
        '东方猜谜｜可选角色、符卡、原曲、作品\n个人互动纪念册｜查看已记录的互动\n'
        '问候设置｜改时间、工作日、免打扰\n开启晚安故事｜故事选A 或 故事选B\n'
        '提醒帮助｜查看和取消个人提醒\n推荐视频 音乐｜从已看视频里挑一条\n'
        '在视频评论区 @ 我可说“只回复我”“详细评价”“寻找彩蛋”。七天内在同一楼追问。\n'
        '发“拒收”可停主动消息。')
EMOTIONS = ('开心','抱抱','爱心','害羞','晚安','早安','送花','庆祝','难过','疑惑','生气','可爱')
ALIASES = {'高兴':'开心','快乐':'开心','笑':'开心','大笑':'开心','抱一抱':'抱抱','安慰':'抱抱',
           '抱':'抱抱','比心':'爱心','喜欢':'爱心','心心':'爱心','哭':'难过','伤心':'难过',
           '委屈':'难过','疑问':'疑惑','困惑':'疑惑','愤怒':'生气','生日':'庆祝','花花':'送花','害臊':'害羞'}


def private_receipt(message):
    return message.get('role')=='assistant' and message.get('content','').startswith(
        ('你预约的提醒｜','待发送提醒（北京时间）','你最近的建议（编号可用于撤回）','【我们的互动纪念册】'))


def library(root, private):
    """Only local files with known tags. A user's message never becomes a path."""
    path = Path(private)/'sticker_tags.json'
    tags = json.loads(path.read_text('utf8')) if path.is_file() else {}
    choices = {}
    for asset in sorted(Path(root).glob('*')):
        if (asset.is_symlink() or not asset.is_file() or asset.suffix.lower() not in ('.png','.jpg','.jpeg','.gif','.webp')
                or not 0 < asset.stat().st_size <= 8*1024*1024):continue
        labels = tags.get(hashlib.sha256(asset.read_bytes()).hexdigest(),[])
        if not labels:
            labels = [k for k in EMOTIONS if k in asset.stem]
        for name in labels:
            if name in EMOTIONS:choices.setdefault(name,[]).append(asset)
    return choices


def sticker(svc, uid, text, payload):
    compact=re.sub(r'\s+','',text).strip('！!。～~')
    m=(re.fullmatch(r'(?:表情包?|来张表情包)[：:]?([\u4e00-\u9fff]{1,5})',compact)
       or re.fullmatch(r'(?:请)?(?:给我|帮我|我想要|想要)?(?:来|发|给|求)?(?:一?[个张])?'
                       r'([\u4e00-\u9fff]{1,5}?)的?表情包?(?:吧|呀|啦)?',compact))
    if compact not in ('表情包仓库','表情仓库','表情列表','表情包列表','查看表情包') and not m:return None
    available=getattr(svc,'sticker_library',{})
    if not svc.allowed(uid,'sticker'):return '你当前的图片表情已停用，这次不发图。'
    listing='可以点这些表情～'+'、'.join(k for k in EMOTIONS if available.get(k))+'。试试“表情 开心”。'
    if not available:return '现在没有可用的分类表情。'
    if compact in ('表情包仓库','表情仓库','表情列表','表情包列表','查看表情包'):return listing
    name=ALIASES.get(m[1],m[1])
    if name not in EMOTIONS and not re.match(r'表情包?[ ：:]|(?:请)?(?:给我|帮我)?(?:发|来|求)一?[个张]',text):
        return None
    if not available.get(name):return '没找到这个分类。'+listing
    payload['sticker_mood']=name
    return '这张表情暂时发不出来，先用文字陪你一会儿。'


def suggestion(store, uid, text, now, forbidden):
    key='ideas:'+uid
    entries=store.get(key,[])
    if text in ('功能建议箱','建议箱','提交建议'):
        return '发“建议 增加一个功能”就能投递。只写功能想法，不留个人信息。可发“我的建议”或“撤回建议 1”。'
    if text in ('我的建议','查看建议'):
        if not entries:return '你还没有提交功能建议。'
        return '你最近的建议（编号可用于撤回）\n'+'\n'.join(
            f"#{e['id']} {e['category']} · {e['text'][:14]}" for e in entries[-5:])
    erase=re.fullmatch(r'(?:撤回|删除)(?:功能)?建议[ #]*(\d{1,8})',text)
    if erase:
        kept=[e for e in entries if e['id']!=int(erase[1])]
        if len(kept)==len(entries):return '没有找到你提交的这个编号。'
        play.put(store,key,kept)
        return '已从建议箱撤回这条建议。'
    m=re.fullmatch(r'(?:(?:功能建议|提交建议|建议箱|建议)[：: ]+|(?:我)?(?:建议|希望)(?:你|恋恋|机器人)?(?:能|可以)?(?=添加|增加|新增|支持|加入|改进|优化))(.+)',text)
    if not m:return None
    note=m[1].strip()
    if len(note)<2 or not personal.safe_note(note,forbidden):
        return '建议请用 2 到 60 个字，只写功能想法，不带隐私和链接。这条还没收录。'
    if any(e['text']==note for e in entries):return '这条想法已经在你的建议箱里啦。'
    if len(entries)>=10:return '建议箱最多保留十条。可先发“我的建议”再按编号撤回。'
    rules={'问候':'早安|晚安|问候|祝福','视频':'视频|影视|番剧|评论|投稿','表情':'图片|表情|贴纸',
           '互动':'游戏|猜谜|故事|答题','提醒':'提醒|纪念日|闹钟','聊天':'记忆|回复|聊天|私信'}
    category=next((k for k,v in rules.items() if re.search(v,note)),'其他')
    number=store.get('idea_counter:'+uid,0)+1
    entries.append(dict(id=number,day=now.date().isoformat(),category=category,text=note))
    play.put(store,key,entries)
    play.put(store,'idea_counter:'+uid,number)
    return f'已收进“{category}”类建议，编号 #{number}。谢谢你告诉我！需要撤回就发“撤回建议 {number}”。'


def respond(svc, uid, text, payload, now, received):
    store=svc.store
    if text in ('功能菜单','菜单','功能帮助','帮助菜单','功能列表','机器人功能','使用帮助'):
        return MENU
    if (text.rstrip('？?。') in ('互动纪念册','个人互动纪念册','我的纪念册','我们认识多久了','我们认识几天了','我的互动记录','一起看过的视频')
            or re.fullmatch(r'(?:咱们|我们)(?:之前|已经|一共)?(?:认识(?:多少天|几天|多久)|一起看过多少个?视频|聊过多少次)(?:了)?[呀啦？?]*',text)):
        return watched.album(store,uid,getattr(svc,'watched',{}),now,svc.cfg.get('forbidden_words',[]))
    topic=watched.query(text)
    if topic is not None:
        if topic and not personal.safe_note(topic,svc.cfg.get('forbidden_words',[])):
            return '给我一个简短的兴趣关键词就好，不用发链接。'
        payload['recommend']=topic
        return watched.NO_RESULT
    return (sticker(svc,uid,text,payload)
            or suggestion(store,uid,text,now,svc.cfg.get('forbidden_words',[]))
            or personal.settings(svc,uid,text,now)
            or personal.reminder(svc,uid,text,now,received)
            or play.quiz(store,uid,text)
            or play.story(store,uid,text,now.date(),svc.allowed(uid,'nightly')))


def handle(svc, uid, text, key, seq, received, now):
    """Commit side effects and a non-mergeable receipt exactly once, also on restart."""
    if not text or len(text)>200 or received+7200<=now or received>now+120:return False
    if not svc.allowed(uid,'dm'):return False
    store=svc.store
    current=datetime.fromtimestamp(now,TZ)
    payload={'seq':seq,'received':received,'no_sticker':True,'feature':True}
    with store.db:
        if store.job(key):return True
        body=respond(svc,uid,text.strip(),payload,current,datetime.fromtimestamp(received,TZ))
        if not body:return False
        if not store._enqueue(key,uid,'dm',current.date().isoformat(),payload=payload,body=body,
                              priority=1,expires=min(now,received)+7200):
            raise RuntimeError('feature_receipt_collision')
        # Do not pass personal notes, suggested features or game commands on
        # to external chat models as part of the next ordinary turn.
        store.db.execute("UPDATE messages SET text='' WHERE uid=? AND sender=? AND seq=?",(uid,uid,seq))
    return True
