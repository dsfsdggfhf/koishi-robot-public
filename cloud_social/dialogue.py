"""Conversation-local decisions. No file access, model calls or implicit profile."""
import re

from bili_social_bot.reply_style import followup_signal, intent, tone

_LITERAL=re.compile(r'原样|原话|原句|逐字|复述|照抄|模仿|歌词|翻译|引用|诗|文案|标点|结尾|后缀|语气词|波浪|[~～呀]|代码')
_PRIVATE=re.compile(r'^(?:记住|更正记忆|更正偏好|删除记忆|删除偏好)\s*[:：]|^(?:清空|查看)(?:记忆|偏好)$')
_SCENERY=re.compile(r'天空|草地|云|月亮|树叶|星星|小花|阳光|月光|晚霞|花瓣|落叶|晨光')
_HEAVY=re.compile(r'去世|离世|住院|失恋|过世|葬礼|难熬|崩溃|不想活|丧事|出事了|受伤|别发图')


def private_turn(message):
    text=message.get('content','')
    if not isinstance(text,str):
        return False
    if message.get('role')=='assistant':
        return text.startswith(('你让我记住的偏好','你让我记下的','恋恋的小本本里','记好啦，已更新'))
    return bool(_PRIVATE.search(text.strip()))


def select_greeting(pool,style,index,short):
    """Restrict selection to vetted templates, never interpolate memory into a greeting."""
    if style=='安静':
        quiet=[row['msg'] for row in pool if not re.search(r'[?？!！]',row['msg'])]
        choices=quiet if len(quiet)>=5 else short
    elif style=='自然风景':
        choices=[row['msg'] for row in pool if _SCENERY.search(row['msg'])]
    else:
        choices=[]
    return choices[index%len(choices)] if choices else pool[index%len(pool)]['msg']


def sensitive_context(text):
    return bool(_HEAVY.search(text))


def reaction(text,seq,library):
    """Mood is from the sender's words. Never infer the contents of an unseen image."""
    mood=tone(text)
    if _HEAVY.search(text) or mood in ('upset','serious') or intent(text) in ('correction','close'):
        return '图我收到了。' if seq%2 else '嗯，我在。',''
    if mood=='sad':
        return ('我在这儿。','嗯，我陪你待一会儿。')[seq%2],''
    if mood=='joke' and library.get('开心'):
        return '哈哈，收到。','开心'
    # An unclassified image must not trigger a random angry, mocking or romantic sticker.
    for name in ('送花','可爱'):
        if library.get(name):
            return ('看到你发的图了。','收到图啦～','图收到了。')[seq%3],name
    return ('图收到了。','收到图啦～','嗯，图我收到啦。')[seq%3],''


def advice(messages,question):
    """Select only constant guidance from this user's recent explicit feedback."""
    recent=messages[:-1][-8:]
    answers=[m['content'] for m in recent if m.get('role')=='assistant' and isinstance(m.get('content'),str)]
    signals=[followup_signal(b['content']) for a,b in zip(recent,recent[1:])
             if a.get('role')=='assistant' and b.get('role')=='user' and isinstance(b.get('content'),str)]
    rules=[]
    if not _LITERAL.search(question) and any(re.search(r'[～~呀]',m) for m in answers[-2:]):
        rules.append('前文用过语气词，直接说具体内容，这次省去“呀”和波浪号。')
    if len(answers)>=2 and answers[-1][:2]==answers[-2][:2]:
        rules.append('从对方这次说的具体事物起笔，换掉前两次相同的开场。')
    if signals and signals[-1] in ('negative','corrected'):
        rules.append('上轮被指出问题，只补有依据的部分，不用别的猜测补空缺。')
    elif signals and signals[-1]=='positive':
        rules.append('对方确认上次解释有用。若仍在追问，可延续那次的详略，别重复已经解决的内容。')
    if followup_signal(question)=='positive' and intent(question)!='correction':
        rules.append('对方说问题已经解决，用一句话结束，不追问。')
    if _HEAVY.search(question):
        rules.append('认真回应对方说的处境，不开玩笑、不加表情。')
    return '\n'.join(rules)


def smooth(text,previous,question):
    if not isinstance(question,str) or _LITERAL.search(question) or re.search(r'["“”「」『』\x60《》\n]|https?://',text):
        return text
    if '呀' in previous and len(text)>3:
        text=re.sub(r'(?<=[一-鿿])呀(?=[。！？!?～~，,]|$)','',text)
    if re.match(r'^(?:好呀|嗯嗯|哇|咦|原来如此|好啦|诶)[，,！!]',previous):
        text=re.sub(r'^(?:好呀?|嗯嗯|哇|咦|原来如此|好啦|诶)[，,！!]\s*(?=.{3})','',text)
    if ('～' in previous or '~' in previous) and len(text)>3:
        text=re.sub(r'(?<=[一-鿿])[～~]+(?=[一-鿿])','，',text)
    if intent(question)=='close' or followup_signal(question)=='positive':
        text=re.sub(r'(?<=[。！!])[^。！？!?]*[？?]$','',text)
    return text.strip()
