"""Opt-in timing and one-shot reminders. Use the service's existing outbox."""
from datetime import date, datetime, timedelta
import re

from bili_social_bot.interaction_guard import is_rule_override, reject_generated_reply
from bili_social_bot.safety import validate_message
from .preferences import SENSITIVE
from .play import put

KINDS = {'早安':'morning', '晚安':'nightly'}
DAYS = ('工作日','周末')
HELP = ('可发“提醒我 明天 08:00 考试”“30分钟后提醒我看书”或“提醒我 2027-05-06 09:00 纪念日”。'
        '北京时间，单次私信，仅互关，可能延迟。发“查看提醒”“取消提醒 1”或“取消全部提醒”。')


def safe_note(value, forbidden):
    if not value or len(value) > 60 or re.search(r'[\x00-\x1f@<>]|www\.|b23\.tv|BV[0-9a-zA-Z]{10}',value,re.I):
        return False
    return (not SENSITIVE.search(value) and not is_rule_override(value)
            and not reject_generated_reply(value)
            and validate_message(value,forbidden,marker='',require_marker=False)[0])


def due(store, uid, kind, now):
    """None skips this date. A later time is a lower bound, never a promised ETA."""
    plan = store.get('hours:'+str(uid),{})
    if kind not in KINDS.values():
        return None if now.timestamp() < plan.get('mute',0) else 0
    daypart = DAYS[int(now.weekday() >= 5)]
    if plan.get('days','每天') not in ('每天',daypart):
        return None
    value = plan.get(daypart+kind, plan.get(kind))
    target=now.replace(hour=value//60,minute=value%60,second=0,microsecond=0).timestamp() if value is not None else 0
    return None if max(now.timestamp(),target)<plan.get('mute',0) else target


def _instructions(cfg, plan, now):
    lines = ['北京时间，'+plan.get('days','每天')+'，按队列发送。']
    for title, kind in KINDS.items():
        options = cfg[kind]
        def show(part):
            v = plan.get(part+kind,plan.get(kind))
            return f'{v//60:02d}:{v%60:02d}' if v is not None else '默认'
        lines.append(f"{title} {options['start_hour']:02d}点至{options['end_hour']:02d}点前，工作日{show('工作日')}、周末{show('周末')}。")
    if plan.get('mute',0)>now.timestamp():
        lines.append('免打扰至'+datetime.fromtimestamp(plan['mute'],now.tzinfo).strftime('%m月%d日 %H:%M')+'。')
    return '\n'.join(lines)+'\n可发“早安时间 07:30”“周末晚安 22:30”“只在工作日问候”“每天问候”“免打扰 2天”“取消免打扰”“恢复默认问候时间”。'


def settings(svc, uid, text, now):
    compact = re.sub(r'\s+','',text).replace('：',':')
    key = 'hours:'+uid
    plan = svc.store.get(key,{})
    if compact in ('问候设置','个性化问候设置','查看问候设置','早晚安设置','我的问候设置'):
        return _instructions(svc.cfg,plan,now)
    days = re.fullmatch(r'(?:只在|仅限|只要|仅)?(每天|工作日|周末)(?:发|接收)?(?:早晚安|问候)',compact)
    mute = re.fullmatch(r'(?:免打扰|暂停问候|暂停早晚安):?(\d{1,3})(天|小时)',compact)
    hours = re.fullmatch(r'(?:设置|修改)?(工作日|周末|每天)?(早安|晚安)(?:时间)?(?:改到|改为|设为|设置为|:)?(\d{1,2})(?::(\d\d)|点(?:(半)|(\d{1,2})分?)?)',compact)
    if compact in ('取消免打扰','结束免打扰','恢复问候'):
        plan.pop('mute',None)
        receipt='免打扰已结束。'
    elif compact in ('恢复默认问候时间','重置问候时间'):
        plan={k:v for k,v in plan.items() if k=='mute'}
        receipt='问候时间和日期已恢复默认。'
    elif mute:
        n=int(mute[1])
        if not 1<=n<=30:return '免打扰可选 1 至 30 小时或 1 至 30 天。'
        until=now+timedelta(hours=n*(24 if mute[2]=='天' else 1))
        plan['mute']=until.timestamp()
        receipt='已暂停主动消息至北京时间'+until.strftime('%m月%d日 %H:%M')+'，期间到时的个人提醒也会跳过。'
    elif days:
        plan['days']=days[1]
        receipt='问候日期已设为'+days[1]+'。'
    elif hours:
        part, title, h, minute, half, cn = hours.groups()
        kind=KINDS[title]
        h,m=int(h),int(minute or cn or (30 if half else 0))
        options=svc.cfg[kind]
        if not (options['start_hour']<=h<options['end_hour'] and 0<=m<60):
            return f"{title}可选 {options['start_hour']:02d}:00 到 {options['end_hour']-1:02d}:59，这次没改。"
        if not part or part=='每天':
            for prefix in DAYS:plan.pop(prefix+kind,None)
            part=''
        plan[(part or '')+kind]=h*60+m
        receipt=f'{part}{title}已设为北京时间 {h:02d}:{m:02d} 起排队，繁忙时可能延后。'
    else:
        return None
    put(svc.store,key,plan)
    if svc.store.get(key)!=plan:raise RuntimeError('hours_not_saved')
    if mute:
        # A delayed poll just after the quiet period must not revive a reminder
        # whose requested time fell inside it.
        svc.store.db.execute("""UPDATE jobs SET status='blocked',body='' WHERE uid=? AND kind='reminder'
            AND status='queued' AND COALESCE(json_extract(payload,'$.due'),available)<?""",(uid,plan['mute']))
    if mute or compact in ('取消免打扰','结束免打扰','恢复问候'):
        # A first notice gates every future greeting. Defer the same receipt
        # instead of discarding it even when quiet hours exceed its normal TTL.
        until=plan.get('mute',now.timestamp())
        svc.store.db.execute("""UPDATE jobs SET available=?,expires=MAX(expires,?)
            WHERE uid=? AND kind='greeting_notice' AND status='queued' AND expires>?""",
            (until,until+7*86400,uid,now.timestamp()))
    # Do not create a second delivery or revive blocked/expired work.
    rows=svc.store.db.execute("SELECT id,kind FROM jobs WHERE uid=? AND day=? AND status='queued' AND kind IN ('morning','nightly')",
                              (uid,now.date().isoformat())).fetchall()
    for row in rows:
        when=due(svc.store,uid,row['kind'],now)
        if when is not None:
            svc.store.db.execute("UPDATE jobs SET available=? WHERE id=? AND status='queued'",
                                 (max(now.timestamp(),when),row['id']))
    return receipt+'已有拒收和单项开关保持不变。'


_NUM = r'(?:\d{1,4}|[零一二两三四五六七八九十]{1,3})'
_AT = (r'(?:(今天|明天|后天|明早|今晚|明晚|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}月\d{1,2}[日号])\s*)?'
       r'(早上|上午|中午|下午|晚上)?\s*(' + _NUM + r')(?:[:：](\d{2})|点(?:(半)|(\d{1,2})分?)?)')
_WHEN = r'(?:(?:过)?(半|'+_NUM+r')\s*(分钟|个?小时|天)后?|'+_AT+r')'


def _digits(value):
    if value.isdigit():return int(value)
    value=value.replace('两','二')
    numerals='零一二三四五六七八九'
    if '十' in value:
        a,_,b=value.partition('十')
        if len(a)>1 or len(b)>1 or '十' in b:raise ValueError
        return numerals.index(a or '一')*10+numerals.index(b or '零')
    return int(''.join(str(numerals.index(ch)) for ch in value))


def _parse_reminder(text, received):
    if '提醒' not in text:return None
    m=(re.fullmatch(r'(?:请|请你|帮我)?(?:提醒我|个人提醒|添加提醒|设置提醒)[ ：:]*'+_WHEN+r'[ ，,：:]*(.+)',text)
       or re.fullmatch(_WHEN+r'\s*(?:请)?提醒我[ ：:]*(.+)',text))
    if not m:return None
    count,unit,day,ampm,h,minute,half,cn,note=m.groups()
    if re.search('怎么用|是什么意思|会怎么样|能不能|[？?]$',note):return None
    if count:
        if count=='半' and not unit.endswith('小时'):raise ValueError
        minutes=30 if count=='半' else _digits(count)*{'分钟':1,'小时':60,'天':1440}[unit.lstrip('个')]
        return received+timedelta(minutes=minutes),note.strip()
    h=_digits(h)
    if (ampm in ('下午','晚上','中午') or day in ('今晚','明晚')) and h<12:h+=12
    if (ampm in ('上午','早上') or day=='明早') and h>12:raise ValueError
    if day and '-' in day:
        d=date(*map(int,day.split('-')))
    elif day and '月' in day:
        month,number=map(int,re.findall(r'\d+',day))
        d=date(received.year,month,number)
        if d<received.date():d=d.replace(year=d.year+1)
    else:
        d=received.date()+timedelta(days={'明早':1,'明天':1,'明晚':1,'后天':2}.get(day,0))
    return datetime.combine(d,datetime.min.time(),tzinfo=received.tzinfo).replace(
        hour=h,minute=int(minute or cn or (30 if half else 0))),note.strip()


def reminder(svc,uid,text,now,received):
    if text in ('提醒帮助','个人提醒','提醒怎么用'):return HELP
    listing=text.rstrip('？?') in ('查看提醒','我的提醒','提醒列表','查看个人提醒','提醒设好了吗','我的提醒设好了吗')
    cancel=re.fullmatch(r'(?:取消|删除)(全部|所有)?(?:个人)?提醒[ #号]*(\d{1,6})?',text)
    try:
        parsed=None if listing or cancel else _parse_reminder(text,received)
    except (ValueError,OverflowError):
        return '日期或时间不对，这次没设提醒。'+HELP
    if not (listing or cancel or parsed):
        return HELP if text.startswith(('提醒我','添加提醒','设置提醒','个人提醒 ')) else None
    store=svc.store
    rows=store.db.execute("SELECT id,COALESCE(json_extract(payload,'$.due'),available) AS due,body FROM jobs WHERE uid=? AND kind='reminder' AND status='queued' AND expires>? ORDER BY due",
                          (uid,now.timestamp())).fetchall()
    if listing:
        if not rows:return '目前没有待发送的个人提醒。'
        lines=['待发送提醒（北京时间）']
        for row in rows:
            stamp=datetime.fromtimestamp(row['due'],now.tzinfo).strftime('%m-%d %H:%M')
            lines.append(f"#{row['id'].split(':')[-1]} {stamp} {row['body'].partition('｜')[2][:16]}")
        return '\n'.join(lines)+'\n可发“取消提醒 编号”。'
    if cancel:
        if bool(cancel[1])==bool(cancel[2]):return '请发“取消提醒 1”或“取消全部提醒”。'
        ids=[row['id'] for row in rows if cancel[1] or row['id'].endswith(':'+cancel[2])]
        if not ids:return '没有找到对应的待发送提醒。'
        result=store.db.executemany("UPDATE jobs SET status='blocked',body='' WHERE id=? AND uid=? AND status='queued'",
                                    [(key,uid) for key in ids])
        if result.rowcount!=len(ids):raise RuntimeError('reminder_cancel_failed')
        return f'已取消 {len(ids)} 条个人提醒。'
    target,note=parsed
    if not svc.allowed(uid,'reminder') or not store.user(uid)['flags'].get('greeting_member'):
        return '个人提醒需要互关并允许主动消息，这条没有安排。'
    if not now < target <= now+timedelta(days=366):
        return '只接受未来 366 天内的时间，这次没设提醒。'
    if due(store,uid,'reminder',target) is None:
        return '这个时间在免打扰期间，这次没设提醒。'
    if not safe_note(note,svc.cfg.get('forbidden_words',[])):
        return '提醒内容请用 1 到 60 个字，别带链接、账号或隐私信息。这次没有安排。'
    if len(rows)>=5:return '最多同时保留五个待发提醒。可以先发“查看提醒”。'
    body='你预约的提醒｜'+note
    if any(row['body']==body and abs(row['due']-target.timestamp())<60 for row in rows):
        return '同一时间已经有这个提醒啦，不重复安排。'
    number=store.get('reminder_counter:'+uid,0)+1
    key=f'reminder:{uid}:{number}'
    if not store._enqueue(key,uid,'reminder',target.date().isoformat(),body=body,priority=2,
                          available=target.timestamp(),expires=target.timestamp()+1800,
                          payload={'due':target.timestamp()}):
        raise RuntimeError('reminder_collision')
    put(store,'reminder_counter:'+uid,number)
    if not store.job(key):raise RuntimeError('reminder_not_saved')
    return (f'已加入提醒 #{number}，北京时间{target:%Y-%m-%d %H:%M}。'
            '仅互关时发送一次，可能延迟，超过半小时跳过。重要的事请另设闹钟。')
