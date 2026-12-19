"""Local checks shared by independent comments, invitations and follow-up answers."""
from __future__ import annotations

import re
import unicodedata

from .textnorm import normalize_traditional

_FRAME = re.compile(r'第\s*[零一二三四五六七八九十百\d]+\s*帧|(?:图|拼图|帧)[#号]?\s*\d+|(?:frame_|S\d+-)\d+', re.I)
_WRITING = re.compile(r'写(?:了什么|着|的什么|的啥|的是|有)|印着|标着|几个字|什么字|什么语言|字样|标语|招牌|宣传单|门牌|广告牌|路牌|横幅|屏幕上.{0,6}字')
_QUOTES = re.compile(r'[“「『‘"《\x60]([^”」』’"》\x60\n]{1,80})[”」』’"》\x60]')
_LAYOUT = re.compile(r'竖着|竖排|竖写|竖列|横排|横着写|一行大字|题字|落款|刻着|印有|写上|标有|标成|读作|大字|字样|字母')
_DISPLAY = re.compile(r'画面(?:里|上|中)|屏幕|角落|右下角|左下角|下方|正中|中央|封面|大号|醒目|显眼|水印|标题为|大大的|牌子|字形|可辨|看见了|上面是|色的?[“「『"\d]|[一二三四五六七八九十\d]+个字')
_SCORE = re.compile(r'结算|计时|比分|用时|得分|分数|积分|连击|数字|多少分|几连|编号|倒数|倒计时|(?:score|combo)\b',re.I)
_READ = re.compile(r'写着|刻着|印着|写的是|标着|标有|印有|标成|字样是|竖着(?!耳朵|一[根把条面])|竖排(?:着|写着|的是|是)|题字是|落款是|读作|字幕(?:上)?是')
_NUM = re.compile(r'(?<![A-Za-z\d])\d+(?::\d{2}){0,2}(?:\.\d+)?(?:\^\d+)?(?![A-Za-z\d])')
_BARE = re.compile(r'^(?:是|好像是|应该是|我看到的是)?\s*\d+(?:[.:]\d+)*(?:分|秒|连击)?[呀啦吧。！!~～\s]*$')
_UNREAD = '那几个字我没看清，先不猜具体写了什么。可以给我一张清晰的截图吗？'
_UNCLEAR_NUMBER = '这个数字我没看准，先不报具体数值啦。'
_LABEL = re.compile(r'([\u4e00-\u9fff]{2,12}?)(?:的)?(?:招牌|宣传单|门牌|广告牌|路牌|横幅)')
_LANGUAGE = re.compile(r'(日|英|中|韩|俄)(?:文|语)(?:大?字|字符|标语|台词|招牌|字幕)')
_SCRIPTS = {'日':r'[ぁ-ヿ]', '英':r'[A-Za-z]{3,}', '中':r'[\u4e00-\u9fff]{2}', '韩':r'[가-힣]', '俄':r'[А-Яа-я]'}
_ABSOLUTE = re.compile(r'(每次都|全程|从头到尾|始终|一直都|一直没|一直不|从未).{0,18}(?:中央|中间|右边|左边|不动|没变|换|站在|一个位置|同一|出现|挪)')
_ACTION = (r'托起|举起|举着|托着|拿起|拿着|递给|递出|扔出|发射|放出|发出|释放|打出|接住|甩出|推开|'
           r'握着|握住|手握|抱着|提着|捧着|扛着|抓着|攥着|冲向|击中|打中|击败|赶走|打败|救下|推倒|摔倒|搂着|抱住|打开|瞄准|掀开|喝下|吃掉|挥动|开口|喊出')
_ACTOR = re.compile(r'(?:^|[，,。！!？?；;：:\n])(?:是|我看见|我看到|原来是|画面里|没想到|然后|接着|偏偏|镜头里)?'
                    r'([\u4e00-\u9fff]{2,8}?|[A-Za-z]{2,18})(?:正在|突然|竟然|又|在|正|把.{1,8})?('+_ACTION+r')')
_GENERIC = re.compile(r'角色|人物|战士|女孩|男孩|人影|少女|少年|主角|身影|人|队友|玩家|手|对面|那位|自己|镜头|屏幕|画面|东西|时候|之前|之后|终于|突然|直接|居然|接着|头发|红发|金发|绿衣|对方|对手|一下|开始|最后|刚刚|慢慢|^一边|^那个|^那只|^这只|^这个|^有人')
_NOT_FACT = re.compile(r'不确定|无法确定|认不出|看不清|可能|猜测|似乎|疑似|没法|并未|并非|没有|不是|没能|也许|[?？]')
_CUT = re.compile(r'转眼|偏偏|结果|居然|竟然|原来|反倒|反转|反差|前后|没想到|突然|变成|换成|只剩|不见|消失|撞上|落下|躲开|切到|掉下|翻转|飞出|清空|打翻|打断|破功|却|反而|转头|下一秒')
_ACTIONABLE = re.compile(_ACTION+r'|伸手|转身|挥手|走进|跳起|落地|起身|回头|追着|拦住|压住|低头|起跳|躲过|踩空|收起|露出|移到|转场|操作|切换')
_PALETTE = re.compile(r'配色|色调|颜色|色彩|穿着|裙摆|衣服|背景|光晕|色块|服饰|氛围|构图|光影|有质感|很漂亮|好好看')
_REACTION = re.compile(r'我还|以为|还以为|愣|笑|忍不住|差点|担心|想起|没忍住|想问|才发现|看懂|舍不得|吓|松了|好险|心疼|不敢|原以为|难怪')


def compact(s):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', s)).casefold()


def written_lines(analysis):
    return tuple(line for value in (getattr(analysis, 'screen_lines', {}) or {}).values()
                 for line in value.splitlines() if line)


_FORMS = str.maketrans('東萊鄉郷','东莱乡乡')


def _width(s):
    # NFKC alone would turn 9 cubed into the unrelated number 93.
    return unicodedata.normalize('NFKC',re.sub(r'([⁰¹²³⁴⁵⁶⁷⁸⁹]+)',r'^\1',s))


def _normal(s):
    s = normalize_traditional(_width(s)).translate(_FORMS)
    s = re.sub(r'(?<=\d)[·](?=\d)', '.', s)
    return re.sub(r'(?<!\d) | (?!\d)','',' '.join(s.split())).casefold()


def _contains(line, phrase):
    if not phrase:
        return False
    if not any(c.isdigit() for c in phrase):
        return phrase in line
    # Numeric boundaries must survive normalization, including scores and timers.
    return bool(re.search(r'(?<!\d)(?<!\d[.:^])'+re.escape(phrase)+r'(?!\d|[.:^]\d)',line))


def _numbers(text, question, title=''):
    if not re.search(r'\d',text):
        return []
    value = _width(text)
    # A grid size from the actual title is usable as metadata, never as an inscription.
    if '×' in value and not (_DISPLAY.search(text) or _WRITING.search(text) or _LAYOUT.search(text)):
        sizes = set(re.findall(r'(?<!\d)\d+x\d+(?!\d)',_normal(title).replace('×','x')))
        value = re.sub(r'(?<!\d)\d+[xX×]\d+(?!\d)',lambda m: ' ' if m[0].lower().replace('×','x') in sizes else m[0],value)
    visual = bool(_SCORE.search(value+question) or _BARE.fullmatch(value))
    claims = []
    for m in _NUM.finditer(value):
        nearby = value[max(0,m.start()-10):m.end()+8]
        quoted = bool(m.start() and value[m.start()-1] in '“「『"‘《')
        bare_digits = m[0].isdigit() and len(m[0])>=2 and not re.match(
            r'(?:年|月|日|岁|个|条|次|只|帧|人|张|秒|分钟|元|倍|级|话|集|章|部|％|%)',value[m.end():])
        if visual or quoted or bare_digits or _DISPLAY.search(nearby) or _LAYOUT.search(nearby) or re.search(
                r'\d+(?:分[！!，,。]|连击|分的成绩)|\d{3,}分|×|计数|数值|标到',nearby):
            claims.append(m[0])
    return claims


def _possible_label(phrase, analysis, focused):
    # A quoted guess copied without its context still needs independent proof.
    # Use the description only to identify risk, never to validate the reading.
    if len(phrase)<2:
        return False
    views = (getattr(analysis,'focus_vision',''),) if focused else (
        getattr(analysis,'vision_text',''),getattr(analysis,'premium_vision_text',''))
    target = _normal(phrase)
    for view in views:
        for line in re.split(r'[。！？\n]',view[:20000]):
            if (_LAYOUT.search(line) or _WRITING.search(line)) and target in _normal(line):
                return True
    return False


_SECTION = re.compile(
    r'(?:^|[，,。；：\s])(?:在|说到|说起|到了|关于|再看)?'
    r'(?:《([^》]{2,24})》(?:里|中|的?(?:那|这)一?[段关])|'
    r'([\u4e00-\u9fffA-Za-z0-9]{2,12}?)(?:的)?(?:那一?段|这一?段|那一?关|这一?关|篇里))')
_DURATION = re.compile(r'(?<![\d.])\d+(?:\.\d+)?(?:秒|分钟)')
_HINT = re.compile(r'提示(?:框|语)?|说明卡|字卡|时间表|倒计时')
_DIRECT = re.compile(r'(?:那句|这句|一句|台词|原话|读到|听到|写到|唱到|说到|冒出|念出|接了句|补了句|喊了句|歌词里|回答(?:还是|是)?|音频里|对白)(?:是|的|了)?[：:，, ]*$')
_MONEY = re.compile(r'(?:[一二三四五六七八九十百千万两几\d]+(?:张|枚|块|元|角|文|毛)(?:钞票|纸币|现金|钱币|钱|金币|硬币)|纸币|钞票|现金|硬币|金币|[一二三四五六七八九十百千万两\d]+元钱?)')
_TRADE = re.compile(r'(?:拿|用)(?:了|着|一个|一张|一块|一枚|两张|两枚|两块)*([\u4e00-\u9fff]{1,8}?)(?:来|跟[你他她我]|和[你他她我]|去)?(?:交换|换取|换来|换回|换给|(?<![切更替变轮交转调兑])换(?!成|上|下|掉))')


def _local_words(analysis, focused):
    if focused:
        return (getattr(analysis,'focus_audio',''),)
    return (getattr(analysis,'subtitle_text',''), getattr(analysis,'audio_text',''), *written_lines(analysis))


def _trade_issue(text, analysis, focused):
    # Visual guesses about a price are particularly unreliable in barter scenes.
    if not ('换' in text or _MONEY.search(text)):
        return ''
    words = [_normal(s) for s in _local_words(analysis,focused) if s]
    if not focused:
        # A wrapped subtitle may continue on the next line of this frame only.
        words.extend(_normal(value.replace('\n','')) for value in
                     (getattr(analysis,'screen_lines',{}) or {}).values() if '\n' in value)
    for amount in _MONEY.findall(text):
        if not any(_contains(line, _normal(amount)) for line in words):
            return '交换的东西和金额我没核实清楚，先不猜价格啦。'
    offers = [noun for line in words for noun in _TRADE.findall(line)]
    if any(_normal(noun) not in offers for noun in _TRADE.findall(text)):
        return '我还没核对清楚拿什么换的，先不猜啦。'
    return ''


def _screen_frames(analysis, focused):
    if focused:
        return []
    return [tuple(_normal(line) for line in group.splitlines() if line)
            for group in (getattr(analysis,'screen_lines',{}) or {}).values()]


def _section_issue(text, analysis, section, question, focused):
    """A label and a prompt found somewhere in a compilation need a common shot."""
    label = _normal(section[1] or section[2])
    if label in ('开头','结尾','最后','开场','前面','里面','中间','后面','结算'):
        return ''
    hints = [_normal(m[1]) for m in _QUOTES.finditer(text) if m[0][0] != '《'
             and (_HINT.search(text) or re.search(r'\d',m[1]))]
    values = (_numbers(text, question, getattr(analysis,'title',''))
              + _DURATION.findall(_width(text)) + hints)
    if values and not any(any(_contains(s,label) for s in group)
                          and all(any(_contains(s,value) for s in group) for value in values)
                          for group in _screen_frames(analysis, focused)):
        return '这条提示和具体片段还没对上，我先不把它们算在一起。'
    return ''


def _check_writing(question, text, analysis, focused):
    topic = question + text
    layout = _LAYOUT.search(topic)
    numbers = _numbers(text,question,getattr(analysis,'title',''))
    quotes = _QUOTES.findall(text)
    writing = _WRITING.search(topic)
    if _HINT.search(topic):
        numbers.extend(_DURATION.findall(_width(text)))
    if not (writing or numbers or layout or quotes or _LANGUAGE.search(text) or '字幕' in topic):
        return ''
    # A whole-video reading cannot answer a question about one particular second.
    frames = _screen_frames(analysis,focused)
    lines = [line for group in frames for line in group]
    if numbers:
        if not all(any(_contains(s,n) for s in lines) for n in numbers):
            return _UNCLEAR_NUMBER
        if len(numbers)>1 and re.search('结算|得分|用时|比分',topic):
            if not any(all(any(_contains(s,n) for s in frame) for n in numbers) for frame in frames):
                return _UNCLEAR_NUMBER
    physical = bool(layout or re.search(r'标语|招牌|宣传单|门牌|广告牌|路牌|横幅|牌子',topic))
    subtitle = '字幕' in topic and not physical
    if subtitle and not focused:
        lines.extend(_normal(s) for s in getattr(analysis,'subtitle_text','').splitlines())
    if not subtitle and (physical or _DISPLAY.search(text)) and (numbers or len(quotes)>1):
        # Do not assemble a sign and a score from unrelated shots.
        labels=[_normal(m[1]) for m in _QUOTES.finditer(text) if m[0][0]!='《']
        if labels and not re.search(r'接着|然后|换成|变成|转场|下一(?:秒|幕)',text):
            if not any(all(any(_contains(s,label) for s in group) for label in labels+numbers)
                       for group in frames):
                return _UNREAD
    for lang in _LANGUAGE.findall(text):
        if not any(re.search(_SCRIPTS[lang], line,re.I) for line in lines):
            return _UNREAD
    # A direct quotation that appears without "写着" can still claim a screen label.
    screen_quote = physical or writing or subtitle or _DISPLAY.search(topic) or re.search(
        r'(?:停在|弹出|出现|显示|标成|一行|印着|写着)[了的]?[“「『"]',topic) or re.fullmatch(
        r'(?:是|就是)?[“「『"].{1,60}[”」』"][呀啦。！! ]*',text)
    for match in _QUOTES.finditer(text):
        phrase = match[1]
        if not (physical or writing or subtitle or _DISPLAY.search(topic)) and re.search(
                r'标题(?:里|说|叫|中的|中)|这个题目|投稿名',text):
            if not _contains(_normal(getattr(analysis,'title','')),_normal(phrase)):
                return '这个标题我没有核对上，先不猜原文啦。'
            continue
        prefix = text[:match.start()]
        suffix = text[match.end():]
        if re.match(r'的?(?:提示|字卡|标语)',suffix) or re.search('提示(?:是|写着)?[：:]?$',prefix):
            if not any(_contains(s,_normal(phrase)) for group in frames for s in group):
                return _UNREAD
            continue
        direct = (_DIRECT.search(prefix) or re.search(r'歌词|这首歌把|文字又写|唱的是',text)
                  or re.search(r'从[“「『"].{1,60}[”」』"]到[“「『"]',text))
        if direct and match[0][0] != '《' and not (physical or subtitle or writing):
            if not any(_contains(_normal(line),_normal(phrase)) for source in _local_words(analysis,focused)
                       for line in source.splitlines()):
                return '这句原话我没核对上，就不逐字引用啦。'
            continue
        speech = re.search(r'(?:说|问|喊|唱|念|回)(?:了|的是)?[：:]?$',text[:match.start()])
        if speech and not (physical or subtitle):
            audio = (getattr(analysis,'focus_audio',''),) if focused else (
                getattr(analysis,'subtitle_text',''),getattr(analysis,'audio_text',''))
            if not any(_contains(_normal(s),_normal(phrase)) for s in audio):
                return '这句原话我没听清，先不乱引啦。'
        elif (screen_quote or _possible_label(phrase,analysis,focused)) and not any(
                _contains(s,_normal(phrase)) for s in lines):
            return _UNREAD
    for label in _LABEL.findall(text):
        label = re.split(r'看到|看了|拿到|递来|接上了|居然是|写着|这张|一张|那张|贴着|出现了|上是|原来是|就是',label)[-1]
        if re.fullmatch(r'(?:店|门|路|街)口|路边|画面里|墙上|旁边|那块|这块|一块',label):
            continue
        if len(label) >= 2 and not any(_contains(s,_normal(label)) for s in lines):
            return _UNREAD
    if not quotes and (_WRITING.search(question) or _LAYOUT.search(question) or _READ.search(text)):
        value = _READ.split(text)[-1]
        value = re.split(r'上是|就是|看见了|看到了|^是',value)[-1]
        value = _normal(re.split(r'[。！？!，,；\n]',value)[0].strip('：: ').removesuffix('这几个字').rstrip('呀啦呢哦'))
        if len(value)<2 or not any(_contains(s,value) for s in lines):
            return _UNREAD
    return ''


_HOLD = {'握着','握住','手握','拿起','拿着','举起','举着','抱着','抱住','托着','提着','捧着','扛着','挥动','抓着','攥着'}


def _held_object(tail):
    noun = re.split(r'[，,。！!？?；;：:\n“「]|(?:慌张|突然|正在|急忙|赶紧|回头|然后|说|喊|跑|走|冲|笑|时|的样子)',tail,maxsplit=1)[0]
    noun = re.sub(r'^(?:一|两)(?:根|把|个|只|张|本|枚|块|朵|束|柄|支|条|双|件|颗)', '', noun)
    return noun if re.fullmatch(r'[\u4e00-\u9fff]{1,10}', noun) else ''


def _binding(source, names, action, obj):
    for clause in re.split(r'[，,。！？；;\n|]', source):
        if action not in clause or _NOT_FACT.search(clause):
            continue
        head, _, tail = clause.partition(action)
        if obj and _normal(obj) not in _normal(re.split('然后|接着|但是|转身|却|换成',tail[:16])[0]):
            continue
        if any(re.search(re.escape(name)+r'(?:正在|突然|竟然|又|在|正|用[左右双]手|伸手|把.{1,8})?$',head)
               for name in names):
            return True
    return False


def _speaker_issue(text,analysis,focused):
    identity=getattr(analysis,'role_identity',{}) or {}
    groups=identity.get('assertion_aliases',{})
    sources=(getattr(analysis,'focus_audio',''),) if focused else (
        getattr(analysis,'subtitle_text',''),getattr(analysis,'audio_text',''))
    lines=[line.strip() for source in sources for line in source.splitlines()]
    names=set(identity.get('confirmed',())) | set(groups)
    if not names:
        return ''
    for sentence in sentences(text):
        if _NOT_FACT.search(sentence):
            continue
        for name in names:
            aliases={name,*(n for n in groups.get(name,()) if len(n)>=2)}
            who='(?:'+'|'.join(re.escape(n) for n in sorted(aliases,key=len,reverse=True))+')'
            quote=re.search(who+r'(?:说|喊|唱|问|回)(?:了句|了一句|的是|道|了)?[：:，, ]*[“「『"]([^”」』"\n]{1,90})',sentence)
            if quote:
                label=re.compile(r'^(?:【'+who+r'】|'+who+r'(?:说|喊|唱|问|回)?[：:])\s*')
                if not any(label.match(line) and _contains(_normal(label.sub('',line)),_normal(quote[1]))
                           for line in lines):
                    return '这句话和说话的人还没对上，我先不把台词算在谁头上。'
            relation=re.search(who+r'(?:是|就是|原来是)[^，。！？\n]{1,12}的(?:妹妹|姐姐|哥哥|弟弟|主人|式神|恋人|师父|徒弟)',sentence)
            if relation and not any(_normal(relation[0]) in _normal(line)
                                    and not _NOT_FACT.search(line) for line in lines):
                return '这段里没有核准两人的关系，我先不猜。'
    return ''


def _impersonal_action(who, action, obj, views):
    """A door opening or a pronoun + location isn't a named actor.

    Only accept a matching observation within a single affirmative clause.
    Never treat an arbitrary prefix or a location alone as a supported actor.
    """
    door = re.fullmatch(r'(?:等|待)?((?:木|铁|大|房|窗|玻璃)?门|窗户)', who)
    place = re.fullmatch(r'(?:我?看见|看到)?[它他她]在([\u4e00-\u9fff]{1,4}?)(底下|下面|下|旁边|旁|里面|里|上面|上)', who)
    if door and action in ('推开','打开'):
        noun = re.escape(door[1])
        evidence = rf'(?:{action}了?{noun}|{noun}被?{action})'
    elif place and obj:
        verb = r'抱[着住]' if action in ('抱着','抱住') else action
        side = next(part for part in ('上','下','里','旁') if part in place[2])
        position = r'底?下' if side == '下' else side
        evidence = re.escape(place[1]) + position + r'.{0,8}' + verb + r'了?' + re.escape(obj)
    else:
        return False
    return any(not _NOT_FACT.search(clause) and not _UNRELIABLE.search(clause)
               and not re.search(r'没|不|未', clause)
               and re.search(evidence, clause)
               for source in views for clause in re.split(r'[，,。！？；;\n|]', source[:20000]))


def _actor_claims(text, analysis, focused):
    identity = getattr(analysis, 'role_identity', {}) or {}
    confirmed = set(identity.get('confirmed', ()))
    groups = identity.get('assertion_aliases', {})
    views = ((getattr(analysis,'focus_vision',''),) if focused else
             (getattr(analysis,'vision_text',''), getattr(analysis,'premium_vision_text','')))
    words = _local_words(analysis,focused)
    # A viewpoint prefix followed by a location can otherwise push a name
    # outside the actor matcher or hide it behind the location.
    text = re.sub(r'(^|[，,。！!？?；;：:\n])(?:我?看见|我?看到)([\u4e00-\u9fff]{2,6}?)'
                  r'在[\u4e00-\u9fff]{1,4}?(?:底下|下面|下|旁边|旁|里面|里|上面|上)(?=' + _ACTION + ')',
                  r'\1\2', text)
    for match in _ACTOR.finditer(text):
        who, action = match.groups()
        obj = _held_object(text[match.end():]) if action in _HOLD else ''
        who = re.sub(r'^(直到|这时|接下来|最后|前面的|我看到|只见|随后|当时|等到|当)', '', who)
        options = [(alias, label) for label, aliases in groups.items() for alias in aliases
                   if len(alias) >= 2 and who.endswith(alias)]
        alias, label = max(options, key=lambda p:len(p[0]), default=(who, who))
        if not options and who not in confirmed and _impersonal_action(who, action, obj, views):
            continue
        if not options and (_GENERIC.search(who) or re.search(
                r'冲出去|跑过去|冲上去|跟着|飞起来|顺势|转身|起身|随即|顺手|赶紧|扑过来|圆球|光球|^我[也还就才]?$',who)):
            continue
        names = {label, alias, *(n for n in groups.get(label, ()) if len(n)>=2)}
        # Screen text, transcript or a verified identity tied to the action in a
        # shot. Two model descriptions alone may repeat exactly the same error.
        if any(_binding(s, names, action, obj) for s in words):
            continue
        if label in confirmed and any(_binding(s, names, action, obj) for s in views):
            # Whole-video recognition cannot settle competing descriptions of a prop.
            others = {n for other in confirmed-{label} for n in (other,*groups.get(other,())) if len(n)>=2} - names
            if not obj or not others or not any(_binding(s, others, action, obj) for s in (*words, *views)):
                continue
        return '这个动作具体是谁做的，我还没认准，先不报名字啦。'
    return ''


def visual_issue(text, analysis, *, question='', focused=False):
    """Return a user-facing uncertainty response, or empty if the checks pass."""
    if _FRAME.search(text):
        return '我看到的是抽样画面，对不上原片的帧号。可以给我一个时间点吗？'
    if _ABSOLUTE.search(text):
        return '我只看到了几个片段，不能确定整段都这样。'
    issue = context_issue(text,analysis,question=question,focused=focused)
    if issue:
        return issue
    for sentence in sentences(text):
        issue = _check_writing(question,sentence,analysis,focused)
        if issue:
            return issue
    return ''


# A quote or a sticker name can contain its own punctuation.
_BOUNDARY = re.compile(_QUOTES.pattern + r'|\[[^]\n]{1,64}\]|[。！？!?\n]+')


def sentences(text):
    start = 0
    for m in _BOUNDARY.finditer(text):
        if m[1] is None and not m[0].startswith('['):
            yield text[start:m.end()]
            start = m.end()
    if start < len(text):
        yield text[start:]


def context_issue(text, analysis, *, question='', focused=False):
    # Rewriting just one sentence can leave an invented punchline or actor.
    issue = (_trade_issue(text,analysis,focused) or _speaker_issue(text,analysis,focused)
             or _actor_claims(text,analysis,focused))
    if issue:
        return issue
    section = _SECTION.search(question)
    for sentence in sentences(text):
        label = _SECTION.search(sentence)
        if label or re.search(r'另一段|换到|切到|下一个游戏',sentence):
            section = label
        if section and (_HINT.search(sentence) or re.search(r'\d',sentence)):
            issue = _section_issue(sentence,analysis,section,question,focused)
            if issue:
                return issue
    return ''


# Distinct visible changes. Frame numbers, colours, labels and model commentary
# don't establish motion, and isolated cut words don't qualify a clip either.
_CHANGE = re.compile(_ACTIONABLE.pattern + r'|躲开|绕过|避开|掠过|穿过|落下|掉下|'
                     r'打翻|飞出|转头|冲出|合上|撞上|散开|展开|收拢|聚拢|'
                     r'旋转|扩散|炸开|消失|变成|挡住|翻开|熄灭|点亮|弯腰|抬头|退后|'
                     r'奔跑|燃起|拉开|横扫|躲避|冲刺|跃起|扫过|滑动|滑向|升起|变为|'
                     r'回旋|汇成|散落|弹开|铺开|聚集|抬起|俯身|松开|攥紧|抱起|放下|'
                     r'推开|摊开|递到|伸出|跳下|亮起|闭上|转过|飘落|转动|张开|切成')
_UNRELIABLE = re.compile(r'角色识别|角色投票|高精度|置信度|参考图|候选|推测|不能确定|'
                         r'不清楚|难以|无法|不敢|好像|仿佛|像是|大概|不一定|也可能|请勿|禁止|不要|未确认')


def _observed_lines(source, analysis, *, changes_only=False):
    for line in re.split(r'(?<=[。！？])|\n+', source[:20000]):
        line = line.strip(' *-#\t')
        line = re.sub(r'^(?:第\s*\d+\s*帧|frame_\d+\.jpg|S\d+-\d+)\s*[:：]\s*', '', line, flags=re.I)
        if not line or re.match(r'^【(?:角色识别|角色投票|高精度角色复核)',line):
            continue
        if changes_only and not _change(line):
            continue
        if not visual_issue(line, analysis):
            yield line


def _change(line):
    if not (10 <= len(line) <= 220) or _NOT_FACT.search(line) or _UNRELIABLE.search(line):
        return ''
    match = _CHANGE.search(_QUOTES.sub('', line))
    if not match or match[0] in ('操作','转场') or re.search(r'未见|看不出|无明显|没看到|未发生|不动|没动|没有', line):
        return ''
    return match[0]


def visual_depth(analysis):
    """Count different actions, plus those also seen in the other sampling.

    A repeated verb alone is not corroboration. Require an overlapping fragment
    around the action. This only affects space, never licenses a new claim.
    """
    seen = []
    for source in (analysis.vision_text, analysis.premium_vision_text):
        actions = {}
        for line in _observed_lines(source, analysis, changes_only=True):
            verb = _change(line)
            start = line.index(verb)
            fragments = {line[i:i+4] for i in range(max(0, start-2), start+1)
                         if re.fullmatch(r'[\u4e00-\u9fff]{4}', line[i:i+4])}
            actions.setdefault(verb, set()).update(fragments)
        seen.append(actions)
    a, b = seen
    return max(len(a), len(b)), sum(bool(a[k] & b[k]) for k in a.keys() & b.keys())


def observations(source, analysis, limit):
    """Keep adjacent setup/payoff lines together. Do not manufacture a sequence."""
    lines = list(_observed_lines(source, analysis))
    if not lines:
        return ''
    if limit <= 0 or sum(map(len, lines))+len(lines) <= limit:
        return ' '.join(lines)
    # Never splice distant lines into what looks like one continuous event.
    def rank(i):
        line = lines[i]
        return (4 * bool(_CUT.search(line)) + 2 * bool(_ACTIONABLE.search(line))
                + int(i in (0, len(lines)-1)) - 2 * bool(_NOT_FACT.search(line)))
    chosen = set()
    remaining = limit
    # Keep varied actions before spending the remaining space on repeated
    # descriptions of the same motion. Output always follows source order.
    ranked = sorted(range(len(lines)), key=rank, reverse=True)
    changes = {}
    for i in ranked:
        change = _change(lines[i])
        if change:
            changes.setdefault(change, i)
    kept = set()
    for i in [*changes.values(), *ranked]:
        if i in chosen or lines[i] in kept:
            continue
        ids = ([i-1] if i and _CUT.search(lines[i]) else []) + [i]
        cost = sum(len(lines[j])+3 for j in ids if j not in chosen)
        if cost <= remaining:
            chosen.update(ids)
            kept.update(lines[j] for j in ids)
            remaining -= cost
    if not chosen:
        return lines[max(range(len(lines)),key=rank)][:limit]
    return ' '.join(('… ' if i and i-1 not in chosen else '') + lines[i] for i in sorted(chosen))[:limit]


def only_appearance(text, analysis):
    if not _PALETTE.search(text) or _ACTIONABLE.search(text) or _CUT.search(text) or _REACTION.search(text):
        return False
    # A static illustration may legitimately be about composition and color.
    material = analysis.vision_text + '\n' + analysis.premium_vision_text
    return bool(_CUT.search(material) and _ACTIONABLE.search(material))


def independent_after_cut(text, analysis):
    """Do not keep a punchline that relies on a vetoed setup."""
    if re.match(r'^(?:这股|这种|这下|那种|这么一|这也|它就|他就|她就|这样|所以|怪不得|这时|没想到这|.{0,10}停在这里)',text):
        return False
    phrases = re.findall(r'[\u4e00-\u9fff]{3,}|[A-Za-z]{4,}',text)
    proof = '\n'.join((analysis.vision_text,analysis.premium_vision_text,analysis.audio_text,analysis.subtitle_text))
    return any(s[i:i+3] in proof for s in phrases for i in range(len(s)-2))
