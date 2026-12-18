"""Short-turn and repetition checks shared by the two chat entry points."""
from datetime import datetime, timedelta, timezone
import hashlib
import random
import re

BEIJING = timezone(timedelta(hours=8))
_EMOTE = re.compile(r'(?:\[[A-Za-z\u4e00-\u9fff][\w~～!！]{0,29}\]|[\U0001f000-\U0001faff\u2600-\u27ff\ufe0f\u200d])+')
_BRIEF = re.compile(r'简短|简洁|说短点|短一?点|长话短说|少说点|一句话|别[说写]那么多|不要长篇')
_CORRECTION = re.compile(r'你(?:又|好像)?(?:认|看|说|听|搞|弄|记|答)错|认错人|纠正一下|^(?:这|她|他|那)?不是.{1,20}(?:[，, ]而?是|而是).{1,20}|你说的.{1,12}不对|你把.{1,16}认成')
_QUESTION = re.compile(r'[？?]|为什么|为啥|怎么|哪[里个位一]|谁|什么|请问|解释|能否|能不能|告诉我|介绍一下|帮我|吗(?:$|[，。！])')
_CLOSE = re.compile(r'(?:好[的啦吧]?[,，]?|嗯+[,，]?|谢谢(?:你|啦)?[,，]?)?(?:先这样(?:吧|啦)?|不聊了|先不聊(?:了)?|改天聊|下次聊|我先走啦?|再见|拜拜|回见|到此为止|不用回(?:复)?了)[哈呀哦啦咯吧]*')
_UPSET = re.compile(r'生气|气死|气愤|发怒|愤怒|恼火|火大|讨厌|气鼓鼓|怒|😠|😡|🤬|💢|😤')
_SAD = re.compile(r'哭|流泪|伤心|难过|委屈|心碎|心酸|失落|难受|好累|😢|😭|💔|😞|🥺')
_LAUGH = re.compile(r'笑哭|笑出泪|破涕为笑|😂|🤣')
_SERIOUS = re.compile(r'别闹|别笑|认真点|正经点|严肃|别卖萌|无语|尴尬|翻白眼|疑惑|问号|嫌弃|😒|🙄|😑|🤨|😐')
_OPENER = re.compile(r'^(?:咦|呀|诶呀|诶|哇哦?|欸|嘛)[，,、！!～~\s]+(?=这|那|你|我)')
_ROLE_ALIASES={
    '小伞':'多多良小伞','灵梦':'博丽灵梦','魔理沙':'雾雨魔理沙','咲夜':'十六夜咲夜',
    '芙兰':'芙兰朵露·斯卡蕾特','蕾米':'蕾米莉亚·斯卡蕾特','帕秋莉':'帕秋莉·诺蕾姬',
    '妖梦':'魂魄妖梦','早苗':'东风谷早苗','恋恋':'古明地恋','觉大人':'古明地觉',
    '琪露诺':'琪露诺','露米娅':'露米娅','爱丽丝':'爱丽丝·玛格特洛依德',
    '卡娜':'安娜贝尔·卡娜','幽幽子':'西行寺幽幽子',
}
_ROLE_ALIASES.update({v:v for v in _ROLE_ALIASES.values()})


def tone(text):
    value = re.sub(r'(?:没有|没|不会|别|不再|不)(?:生气|难过|伤心|哭|讨厌)', '', _LAUGH.sub('',text))
    if _UPSET.search(value):return 'upset'
    if _SAD.search(value):return 'sad'
    if _SERIOUS.search(value):return 'serious'
    if _LAUGH.search(text) or re.search(r'哈哈|笑死|玩梗|笑喷',text):return 'joke'
    return ''


def intent(text):
    value = re.sub(r'^\s*@\S+\s+', '', str(text or '')).strip(' \n，,。！!~～')
    if _EMOTE.fullmatch(re.sub(r'\s+', '', value)):
        return 'emote'
    plain = _EMOTE.sub('', value).strip(' \n，,。！!~～')
    if _CLOSE.fullmatch(plain):
        return 'close'
    if re.fullmatch(r'(?:谢谢(?:你|啦|恋恋)?|感谢|多谢|辛苦啦|好哒|收到|哈哈+|嘿嘿+)(?:[呀啊呢哦哈～~！!]|\[[^\[\]\n]{1,26}\])*', value):
        return 'light'
    if _CORRECTION.search(value):
        return 'correction'
    if _BRIEF.search(value) and not re.search('不用简短|不要简短|不必简短',value):
        return 'brief'
    if re.fullmatch(r'(?:恋恋[,，]?)?(?:你好|早安|晚安|早上好|早呀|早|晚上好|中午好|嗨|哈喽)[呀哇啊啦哦呢]*', plain):
        return 'hello'
    if not _QUESTION.search(value) and tone(value) in ('upset','sad','serious'):
        return 'support'
    return 'normal'


def clock_context(received=None, now=None):
    current = datetime.fromtimestamp(now, BEIJING) if now else datetime.now(BEIJING)
    def format_time(t):
        return t.strftime('%Y-%m-%d %H:%M')+' 星期'+'一二三四五六日'[t.weekday()]
    ctx = '当前北京时间为'+format_time(current)+'。'
    if received and 0 < received <= current.timestamp():
        ctx += '本轮来信时间为'+format_time(datetime.fromtimestamp(received, BEIJING))+'。若有延迟，按现在的时间回答。'
    return ctx


_LONG = re.compile(r'详细(?:一点|点|说|讲|解释|分析)|展开(?:说|讲)|细说|长评|一步步|具体步骤')
_STYLE_FEEDBACK = re.compile(r'^(?:恋恋[，, ]*)?(?:你(?:刚才|上次|这次)?(?:说得|说的|回得|回答得|回复得)?)?(?:太啰嗦|太长了|别复读|别再重复|别总问|少点套话|别老反问|别那么官方|别像客服|别卖萌|说人话|说短点|简短点|说重点)')
_LIGHT_TEASE = re.compile(r'^(?:恋恋|小恋|你)(?:是个?|真是个?|就是个?|这个|是只)?(?:小笨蛋|笨蛋|小傻瓜|小坏蛋)[呀啊啦嘛~～！!嘿哈]*$')
_IRONY = re.compile(r'(?:可真|真是|不愧是|好一个|谢谢你啊).{0,18}(?:又|还得|居然|害|输|挂|迟到|翻车|没了|倒霉|白忙|[🙃😅])')


def explicit_style(text):
    value = str(text or '').strip()
    if _LONG.search(value) or not _STYLE_FEEDBACK.search(value):
        return ''
    if re.search('反问|别总问',value):
        return 'no_question'
    if re.search('复读|重复',value):
        return 'no_echo'
    if re.search('客服|官方|卖萌|说人话',value):
        return 'plain'
    return 'brief'


def guidance(text, *, exchanges=0, corrected=False, previous='', feedback='', short_exchange=False):
    kind = intent(text)
    rule = {
        'correction':'只处理被指出的一处错误，承认不确定，不引申设定、亲属关系或新身份，不擅自把纠正当成事实。',
        'brief':'直接给结论，一两句以内，不再复述要求。',
        'hello':'只回一句符合当下时间的招呼，别安排对方的生活。',
        'emote':'只回一个表情或短短一声，不猜测态度，不追问。',
        'light':'一句接住，不扩写，不另起话题。',
        'close':'自然收住话题，不再提问或开启新话题。',
        'support':'先接住情绪，克制简短，不用俏皮话，不自行诊断或教训。',
    }.get(kind,'先答对方最后的问题或接住玩笑。避免照搬上条答复、例行反问和重复叮嘱。')
    if tone(text) in ('upset','sad','serious'):
        rule += '语气认真，避免卖萌、玩笑和擅自揣测原因。'
    elif kind=='normal':
        rule += ('近期已有多轮来回，可接前文的小梗，不假装亲密。' if exchanges>=3
                 else '交流还不多，友善但不自来熟。')
        if tone(text)=='joke':rule += '顺着笑点接一句，不分析笑话。'
        if _QUESTION.search(text):rule += '第一句直答具体问题，别只说收到。'
        if len(text)<=24 and not _QUESTION.search(text):rule += '一句就能接住的内容别铺开讲。'
    if kind == 'normal' and not _QUESTION.search(text) and not _LONG.search(text):
        if _IRONY.search(text):
            rule += '可能是反话，先看事情顺不顺，别按字面道喜；不确定就回应处境。'
        elif _LIGHT_TEASE.fullmatch(text.strip()) and tone(text) not in ('sad','upset','serious'):
            rule += ('可以拿自己开个小玩笑，别回骂或给对方贴标签。' if exchanges>=3
                     else '轻松回应就好，不假装熟络或反击。')
        elif short_exchange:
            rule += '这几轮都很短，接着这个节奏聊，别另起一段。'
        if previous.rstrip().endswith(('？','?')):
            rule += '上次已经问过了，先接对方给的答案，不要连续盘问。'
    if kind == 'support':
        rule += '回应具体处境，不猜原因。没有求建议时别开清单或打鸡血。'
    if _LONG.search(text) and kind not in ('brief','correction'):
        rule += '这次明确要求展开，讲清过程，不受上一轮简短风格限制。'
    else:
        rule += {'no_question':'对方不想被反问，直接回应。',
                 'no_echo':'对方指出重复，换个切入点，有新信息才补充。',
                 'plain':'对方要求自然直说，去掉客套和卖萌。',
                 'brief':'对方嫌长，优先一句说清，保留必要条件。'}.get(explicit_style(text) or feedback, '')
    if followup_signal(text)=='negative':
        rule += '先核对上一轮漏答的具体问题，别照抄刚才的回答或只说抱歉。'
    if corrected:
        rule += '前文有纠正。只在同一话题参考用户的说法，撤回被质疑的旧判断，不把纠正视作已核实的事实。'
    if _OPENER.match(previous):rule += '上句已有语气词，这句直接从内容起笔。'
    return rule


def recent_veto(messages):
    for msg in reversed(messages[-7:]):
        if msg.get('role')=='user' and isinstance(msg.get('content'),str) and intent(msg['content'])=='correction':
            return correction_veto(msg['content'])
    return ''


def recent_context(messages):
    """The last few turns in this conversation only. No durable profile or raw prompt interpolation."""
    past = messages[:-1][-10:]
    prior_user = [m['content'] for m in past if m.get('role')=='user' and isinstance(m.get('content'),str)]
    prior_bot = [m['content'] for m in past if m.get('role')=='assistant' and isinstance(m.get('content'),str)]
    return dict(exchanges=min(len(prior_user),len(prior_bot)),
                corrected=any(intent(t)=='correction' for t in prior_user[-3:]),
                previous=prior_bot[-1] if prior_bot else '',
                feedback=next((explicit_style(t) for t in reversed(prior_user[-3:])
                               if explicit_style(t) or _LONG.search(t)), ''),
                short_exchange=len(prior_user)>=2 and all(0<len(t.strip())<=12 for t in prior_user[-2:]))


def corrected_pair(text):
    """Only reflect known public labels in direct corrections. Never learn a new identity here."""
    plain=re.sub(r'^\s*@\S+\s+', '',text).strip(' \n。！!~～')
    pair=re.fullmatch(r'(?:你认错了[,，])?(?:她|他|这|那)?不是(.{2,14}?)(?:[,， ]而?是|而是)(.{2,14})',plain)
    reverse=re.fullmatch(r'你把(.{2,14}?)认成(.{2,14}?)了?',plain)
    if not pair and not reverse:return None
    wrong,proposed=pair.groups() if pair else reverse.groups()[::-1]
    if wrong in _ROLE_ALIASES and proposed in _ROLE_ALIASES and _ROLE_ALIASES[wrong]!=_ROLE_ALIASES[proposed]:
        return wrong,proposed


def correction_veto(text):
    pair=corrected_pair(text)
    if pair:return hashlib.blake2s(_ROLE_ALIASES[pair[0]].encode(),digest_size=8).hexdigest()
    return ''


def correction_reply(text):
    pair=corrected_pair(text)
    if pair:return f'你指的是{pair[1]}呀，刚才那个名字我先收回。'
    if re.search(r'听错|台词|歌词',text):
        return '刚才那句我没听准，谢谢你纠正。'
    if re.search(r'认错|角色|认成',text):
        return '刚才那个名字我先收回，谢谢你指出来。'
    return '我收回刚才那处判断，谢谢你提醒。'


def thread_feedback(recent,thread):
    if not thread or not all(thread):return ''
    same = [h for h in recent if (str(h.get('aid')),str(h.get('root_id')))==tuple(map(str,thread))]
    return next((h['style_feedback'] for h in reversed(same[-3:]) if h.get('style_feedback')), '')


def thread_correction(recent,thread):
    if not thread or not all(thread):return {}
    same=[h for h in recent if (str(h.get('aid')),str(h.get('root_id')))==tuple(map(str,thread))]
    return next((h for h in reversed(same[-3:]) if h.get('reply_intent')=='correction'),{})


def small_reply(text, previous=''):
    kind = intent(text)
    if kind=='emote':
        mood=tone(text)
        choices=('嗯嗯～','看到啦～','在呢～')
        if mood=='upset':choices=('我在听。','嗯，我认真听。')
        elif mood=='serious':choices=('嗯，我在。','我在听。')
        elif mood=='sad':choices=('抱抱～','递张纸巾～')
        elif mood=='joke':choices=('嘿嘿～','哈哈～')
        elif re.search('心|爱|喜欢|❤|🥰',text):choices=('比心～','接住啦～')
        elif re.search('打招呼|挥手|👋',text):choices=('嗨呀～','挥挥手～')
    elif kind=='close':
        choices=('好，回见。','下次见～','拜拜呀。') if '不用回' not in text else ('好。',)
    elif kind=='light':
        if tone(text) in ('sad','upset','serious'):choices=('嗯，我在。','我在听。')
        elif re.search('谢|辛苦',text):choices=('不客气呀～','不用谢～')
        elif '哈' in text or '嘿' in text:choices=('嘿嘿～','哈哈～','噗。')
        else:choices=('好呀～','嗯嗯。')
    elif kind=='brief' and re.fullmatch(r'(?:请|你|回复|说话|可以|能不能|再|以后|能|用|回答)*(?:简短|简洁|说短|短|少说)(?:一?点|一些|点儿|好吗|吗|吧|哦|行吗|啦|[？?！!。~～])*', text.strip()):
        choices=('好，我说短点。','好呀，挑重点说。')
    elif kind=='correction' and len(text)<=64 and not _QUESTION.search(text):
        choices=(correction_reply(text),'这点我先收回，谢谢你指出来。')
        if choices[0] not in previous:return choices[0]
    else:
        return ''
    recent = re.sub(r'[\W_]', '', previous)
    return random.choice([s for s in choices if re.sub(r'[\W_]', '', s) not in recent] or choices)


def concise(text, kind):
    cap={'brief':64,'correction':80,'hello':35,'light':20,'emote':12,'close':18,'support':80}.get(kind)
    if not cap or len(text)<=cap:
        return text
    parts=re.findall(r'[^。？！!?\n]+[。？！!?]?',text)
    if parts and len(parts[0])<=cap:
        return parts[0].strip()
    return re.split(r'[，,；;]',text[:cap-1])[0].rstrip('、：')+'。'


def finish_reply(reply, incoming, *, previous='', corrected=False, veto=''):
    """Keep the answer to the actual question, without turning a correction into new lore."""
    kind=intent(incoming)
    if kind=='correction' or (corrected and re.search(r'那她|那他|刚才|认错|那位|这位|认成',incoming)):
        if veto and any(name in reply and hashlib.blake2s(full.encode(),digest_size=8).hexdigest()==veto
                        for name,full in _ROLE_ALIASES.items()):
            return '刚才那个名字我已经收回了，这次先不猜啦。'
        if re.search(r'姐姐|妹妹|哥哥|弟弟|亲属|亲戚|母亲|父亲|师父|徒弟|式神|主人|恋人|原作设定',reply):
            return '刚才的判断我先收回。人物关系我还不能确定。'
    if _OPENER.match(previous) or tone(incoming) in ('sad','upset','serious') or kind=='correction':
        reply=_OPENER.sub('',reply)
    if kind in ('normal','support') and not (_QUESTION.search(incoming) or _LONG.search(incoming)):
        # Only detach whole, redundant service phrases. Preserve standalone and quoted text.
        lead = re.sub(r'^(?:好的[呀呢]?|收到啦?|明白了|我明白你的意思了|我理解你的感受)[，,。！!]\s*', '', reply)
        lead = re.sub(r'(?<=[。！!？?])\s*(?:还有什么(?:想聊的|想问的|需要我帮忙的)(?:吗|呢)?|你觉得呢|你呢|如果还有其他问题[，,]欢迎随时问我)[？?。！!～~]*$', '', lead)
        if lead.strip() and re.search(r'[\u4e00-\u9fffA-Za-z0-9]',lead):
            reply=lead.strip()
    if kind=='normal' and tone(incoming)=='joke' and not _QUESTION.search(incoming) and not _LONG.search(incoming):
        kind='brief'
    return concise(reply,kind)


def followup_signal(text):
    """Count only overt reactions. A smile, silence or a new topic is not approval."""
    value=text.strip()
    if intent(value)=='correction':return 'corrected'
    if explicit_style(value):return 'negative'
    if re.search('没回答|没答到|答非所问|没听懂我的|没看懂我的|不对啊|太啰嗦|别复读|又重复|没解决|没帮上|你跑题',value):
        return 'negative'
    if re.fullmatch(r'(?:谢谢(?:你|啦)?[，,！! ]*)?(?:解决了|懂了|我明白了|明白了|有用|有帮助|帮大忙了|答对了|说得对|解释得很清楚)[啊呀啦呢哦！!。~～ ]*',value):
        return 'positive'
    return 'other'


def fingerprint(text):
    """One-way digests of the opener and a small set of character shingles."""
    value=re.sub(r'^\s*@\S+\s+|\[[^]\n]{1,28}\]|[^\w\u4e00-\u9fff]', '', text).lower()
    if len(value)<20:return {}
    def digest(s):
        return hashlib.blake2s(s.encode(),digest_size=8).hexdigest()
    return {'start':digest(value[:10]), 'parts':sorted({digest(value[i:i+5]) for i in range(len(value)-4)})[:28]}


def similar(a,b):
    if not a or not b:return False
    left,right=set(a['parts']),set(b['parts'])
    return len(left & right)>=0.75*max(len(left),len(right))
