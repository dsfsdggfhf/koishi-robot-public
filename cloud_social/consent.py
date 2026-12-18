"""Explicit private-message controls. Quoted and conditional speech is not a command."""
import json
import re

_CHANGES = {
    'all_on': dict(no_proactive=False, no_morning=False, no_nightly=False, no_events=False),
    'all_off': dict(no_proactive=True), 'hard_off': dict(hard_blocked=True),
    'morning_off': dict(no_morning=True), 'night_off': dict(no_nightly=True),
    'events_off': dict(no_events=True), 'greetings_off': dict(no_morning=True, no_nightly=True),
}
_CONFIRM = {
    'all_on': '已取消拒收，早晚安和节日节气的开关都打开啦。',
    'all_off': '已经停掉主动消息啦。想再接收时，发“取消拒收”就好。',
    'morning_off': '早安停下啦，其他设置照旧。', 'night_off': '晚安停下啦，其他设置照旧。',
    'events_off': '节日和节气提醒都停下啦。', 'greetings_off': '早安和晚安都停下啦。',
}
_STOP = r'(?:请)?(?:拒收|不用|不要|别|关闭|取消|不想|停止|不需要|不再|别再|不准|停掉|停发|停)'
_OBJECT = r'(?:早安|晚安|早晚安|早上问候|晚上问候|节气|节日|私信|联系我|回复我|通知|群发|问候|消息|信息|打扰我)'
_DIRECT = re.compile(
    r'(?:(?>恋恋|机器人|麻烦你?|拜托你?|请你?|以后|今后|你|我|能不能|可以吗|可以|再也|先|只|每天|暂时|再|都|也|就|这些|这种|任何|的|和|跟|给我|向我|给|主动|'
    r'发(?:送|来)?|收(?:到)?|推送|提醒|说|了|啦|吧|啊|呀|哦|哈|好吗|行吗|谢谢|谢谢你|照常|继续|保留|还要|[、，,。~～！!]|'
    + _STOP + '|' + _OBJECT + r'))+'
)


def optout_command(text):
    text = re.sub(r'\s+', '', text).strip('。！!~～，,')
    if text in ('取消拒收','恢复接收','继续接收','接收通知','重新接收'):return 'all_on'
    if text in ('拒收','拒收通知','拒收群发','不想收到','不想再收到了','别发了','别再发了','不要再发','不要再发了'):return 'all_off'
    if len(text)>80:return None
    # A polite direct request can contain a salutation, trailing thanks or a single emote.
    plain=re.sub(r'^(?:恋恋|机器人)[,，]?', '', text)
    plain=re.sub(r'(?:[,，。]?(?:谢谢你?|麻烦了))?(?:\[(?:微笑|笑哭|抱拳|谢谢|比心|再见|生气)\]|[。！!~～])+$','',plain)
    plain=re.sub(r'[,，。]?(?:谢谢你?|麻烦了)$','',plain)
    if plain in ('拒收','请拒收','麻烦停止推送','麻烦取消推送','麻烦别再发了','请停止发送消息'):
        return 'all_off'
    if re.fullmatch(r'(?:请你?|麻烦你?)?(?:以后|今后|暂时)?(?:别|不要|不用|停止)(?:再)?(?:主动)?(?:给我)?'
                    r'(?:发|发送|推送)(?:这些|这种|任何)?(?:主动)?(?:消息|信息|通知|推送)(?:了|啦|吧)?',plain):
        return 'all_off'
    if re.fullmatch(r'(?:我)?(?:不想|不需要)(?:再)?(?:接收|收到)(?:你发的|你的|这些|这种|任何)?(?:主动)?'
                    r'(?:消息|信息|通知|推送)(?:了|啦)?',plain):
        return 'all_off'
    text=plain
    if re.search(r'不想(?:关闭|取消|停|拒收)|不(?:要|用|能)再?(?:拒收|停|取消|关闭)|别再?(?:停|关闭|取消|拒收)|别忘|不要忘',text):
        return None
    # One leading interjection is common in a bare imperative, but a negation,
    # attribution or condition must never be stripped into an instruction.
    if re.fullmatch(r'[\u4e00-\u9fff]别给我发消息[了啦啊吧哦呀]?',text) and text[0] not in '不没他她它说问想让叫若如假要别请劝':
        return 'all_off'
    if re.search('我说|你说|如果|假如|我叫|我让|不想你|我不想让|你别说',text):return None
    if not _DIRECT.fullmatch(text.rstrip('？?')) or not re.search(_STOP,text):return None
    if text.endswith(('？','?')) and not re.search('能不能|可以|好吗|行吗',text):return None
    if re.search('私信|联系我|回复我|打扰我',text):return 'hard_off'
    morning = bool(re.search('早安|早上问候|早晚安',text))
    night = bool(re.search('晚安|晚上问候',text))
    if morning and night:
        if re.search('晚安(?:照常|继续|还要)|保留晚安|继续发晚安',text):return 'morning_off'
        if re.search('早安(?:照常|继续|还要)|保留早安|继续发早安',text):return 'night_off'
        return 'greetings_off'
    if morning:return 'morning_off'
    if night:return 'night_off'
    if re.search('节气|节日',text):return 'events_off'
    if re.search('消息|信息|通知|群发|问候|别再?发了',text):return 'all_off'
    return None


def save(service, uid, command, seq):
    """Commit the switch and invalidate unsent work together, before confirming."""
    store=service.store
    key='consent_seq:'+uid
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        if store.get(key,-1)>=seq or store.user(uid)['flags'].get('hard_blocked'):
            return ''
        changes=_CHANGES[command]
        flags=store.user(uid)['flags']
        flags.update(changes)
        store.db.execute("INSERT INTO users VALUES (?,?,?) ON CONFLICT(uid) DO UPDATE SET flags=excluded.flags",
                         (uid,'',json.dumps(flags,ensure_ascii=False)))
        store.db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)',(key,json.dumps(seq)))
        rows=store.db.execute("SELECT id,kind,payload FROM jobs WHERE uid=? AND status IN ('queued','generating')",(uid,)).fetchall()
        for job in rows:
            payload=json.loads(job['payload'])
            if payload.get('consent') or not service.allowed(uid,job['kind']):
                for target in [job['id'],*payload.get('merged_ids',[])]:
                    store.db.execute("UPDATE jobs SET status='blocked' WHERE id=? AND uid=? AND status IN ('queued','generating','coalesced')",(target,uid))
    saved=store.user(uid)['flags']
    if any(saved.get(k)!=v for k,v in changes.items()):raise RuntimeError('consent_not_saved')
    return _CONFIRM.get(command,'')
