"""Allowlisted mobile overrides. They can only narrow existing delivery permissions."""
import json

LABELS={
    'interactive_chat.private_messages':'日常私信回复',
    'interactive_chat.role_recognition_dm':'看图问答与角色识别',
    'morning_greeting':'早安',
    'nightly_greeting':'晚安',
    'birthday_reminder':'生日祝福总开关',
    'birthday_story_greeting':'生日故事',
    'birthday_card':'生日贺卡',
    'cloud.stickers':'私信表情包',
    'cloud.events':'节日与节气祝福',
    'cloud.reminders':'个人提醒',
}
KINDS={'morning':'morning_greeting','nightly':'nightly_greeting','birthday':'birthday_reminder',
       'birthday_card':'birthday_card','sticker':'cloud.stickers','event':'cloud.events',
       'reminder':'cloud.reminders'}
DM='interactive_chat.private_messages'
VISION='interactive_chat.role_recognition_dm'
KEY='mobile_disabled'


def disabled(store,path):
    return path in (store.get(KEY,[]) or ())


def permits(store,kind):
    if kind not in KINDS:
        return True
    flags=store.get(KEY,[]) or ()
    return KINDS[kind] not in flags and not (kind=='birthday_card' and 'birthday_reminder' in flags)


def controls(db,path=None,enabled=None):
    """One flag set in a transaction. No config or personal records are returned."""
    if path is not None and (path not in LABELS or type(enabled) is not bool):
        raise ValueError('invalid switch')
    with db:
        if path is not None:
            db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT value FROM kv WHERE key=?',(KEY,)).fetchone()
        flags=json.loads(row[0]) if row else []
        if not isinstance(flags,list) or not all(isinstance(k,str) for k in flags):
            raise ValueError('invalid override state')
        flags=set(flags)
        if path is not None:
            before=set(flags)
            if enabled:
                flags.discard(path)
            else:
                flags.add(path)
            if before!=flags:
                db.execute('INSERT OR REPLACE INTO kv(key,value) VALUES (?,?)',(KEY,json.dumps(sorted(flags))))
            return dict(changed=before!=flags,message='云端开关已核对。后续任务仍遵守接收设置和发送时段。',restart_required=False)
        return [dict(path=k,label=v,enabled=k not in flags,side='cloud') for k,v in LABELS.items()]
