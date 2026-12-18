"""Time and intent checks with no platform I/O."""
from datetime import datetime
import json
import re
from bili_social_bot import answer_facts
from bili_social_bot.reply_style import BEIJING, intent
from . import birthdays, preferences

SHORT={
    'morning':('{nickname}，早安呀～今天也给自己留点慢慢来的时间。','早呀，{nickname}！愿今天有件小事让你笑出来。','{nickname}，早安～恋恋把第一声招呼送给你啦。'),
    'nightly':('{nickname}，晚安。今天辛苦啦，做个好梦～','晚安呀，{nickname}，没忙完的事明天再想也来得及。','{nickname}，晚安～愿你今晚睡得又香又沉。'),
}


def auto_notice(message):
    if str(message.get('msg_type'))!='1':return False
    raw=message.get('content')
    try:text=str((json.loads(raw) if isinstance(raw,str) else raw).get('content') or '')
    except (TypeError,ValueError,AttributeError):return False
    value=re.sub(r'[\s，,。！!~～]','',text)
    if value=='我们已互相关注开始聊天吧':return True
    return (str(message.get('msg_source')) in ('8','17')
            and bool(re.match(r'^(?:关注自动回复|自动回复|自动应答|关键词回复)[:：]',text)))


def expired_greeting(payload,now,latest_seq=0):
    received=payload.get('received',0)
    if not received or payload.get('image_url') or payload.get('consent'):return False
    value=re.sub(r'\[[^]\n]{1,20}\]|\s+','',payload.get('incoming',''))
    if intent(value)!='hello':return False
    if latest_seq>payload.get('seq',0) or now-received>7200:return True
    first=datetime.fromtimestamp(received,BEIJING)
    current=datetime.fromtimestamp(now,BEIJING)
    if '晚安' in value or '晚上好' in value:
        return (first.hour>=18 and first.date()!=current.date()) or first.hour<6<=current.hour
    if '中午好' in value:return first.hour<14<=current.hour
    return '早' in value and first.hour<12<=current.hour


def personal_answer(question,store,uid):
    """Read back the owner's settings. Never infer delivery from a switch."""
    text=re.sub(r'\s+', '', question).strip('。？！?!～~')
    if re.fullmatch(r'(?:恋恋[，,]?)?(?:(?:你)?(?:还)?(?:记得|知道|记不记得)我(?:的)?生日|'
                    r'(?:你还记得|你知道)?我(?:的)?生日(?:是)?(?:几月几[日号]|哪天|什么时候))[吗呀呢]?',text):
        return birthdays.command('查看生日',store,uid)
    match=re.fullmatch(r'(?:我(?:的)?)?(早安|晚安|节日|节气)(?:提醒|问候)?'
                       r'(?:开着|关了|关闭了|开启了|打开了|停了|还在发|还开着|还会发)(?:了)?[吗么呢]?',text)
    if match:
        kind=match[1]
        flags=store.user(uid)['flags']
        key={'早安':'no_morning','晚安':'no_nightly'}.get(kind,'no_events')
        if any(flags.get(k) for k in (key,'no_proactive','hard_blocked')):
            return f'你的接收设置里，{kind}提醒已停用。'
        return f'你的接收设置里没有关闭{kind}。实际发送还要看互关状态和发送时段。'
    return preferences.preference_answer(text,store,uid)


def no_false_promises(reply,*,question='',user_history=()):
    alternative=answer_facts.unverified_claim(reply,question=question,user_history=user_history)
    if alternative:return alternative
    if re.search(r'(?:给你|帮你|已经?|保证|答应你|以后|下次|从现在起|明天起|再也)[^。！？\n]{0,18}'
                 r'(?:关掉|停掉|不发|不再发|不会发|不打扰|不联系|不再联系|改成短句|换成短句|缩短问候|改短|多发图|存进|记在|记下)',reply):
        return '这条还没改设置。想停主动消息可以发“拒收”，想换成短问候可以发“早晚安简短一点”。'
    if re.search(r'(?:已经?|记好|记住了|以后|今后|明天起|再也|保证|不会再|不再|我会|恋恋会)'
                 r'[^。！？\n]{0,16}(?:改.{0,3}设置|取消.{0,3}订阅|拒收|恢复接收|停发|主动发|发[图送]|配图|发.{0,5}(?:问候|早安|晚安|私信|消息)|'
                 r'早晚安|定时|保存|记住|联系你|打扰你)|(?:已|帮你)(?:记住|记下|存好|保存|关闭|开启)',reply):
        return '这条还没改设置。想停主动消息可以直接发“拒收”，其他偏好可以发“偏好帮助”看看。'
    return reply
