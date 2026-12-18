"""Keep mutual greeting membership current and explain it before the first greeting."""
import time
from datetime import datetime, timedelta, timezone

NOTICE = '谢谢互关呀～之后恋恋会给你送上早安、晚安。若不想收到这些主动问候，请回复「拒收」。'


def greeting_ready(store, flags):
    if not flags.get('greeting_notice_required'):
        return True
    job = store.job(flags.get('greeting_notice_id', ''))
    return bool(job and job['status'] == 'sent')


def request_notice_retry(store, uid):
    flags = store.user(uid)['flags']
    job = store.job(flags.get('greeting_notice_id', ''))
    if flags.get('greeting_notice_required') and job and job['status'] in ('blocked', 'failed'):
        store.update_user(uid, greeting_notice_retry=True)


async def sync(service, now=None):
    now = time.time() if now is None else now
    if (not service.cfg.get('greeting_audience_sync_enabled', True) or service.send_held()
            or service.store.get('pause_until', 0) > now):
        return None
    interval = max(60, int(service.cfg.get('greeting_audience_sync_seconds', 3600)))
    last_attempt = service.store.get('audience_sync_attempt_at', 0)
    if last_attempt and now - last_attempt < interval:
        return None
    service.store.set('audience_sync_attempt_at', now)
    try:
        # Imported after Service is loaded because announcements reuse its validators.
        from .announcement import mutual_followings
        from .service import validate_text
        from bili_social_bot.safety import validate_message
        ok, _, _ = validate_message(NOTICE, service.cfg.get('forbidden_words', []), marker='', require_marker=False)
        if not ok or not validate_text(NOTICE):
            raise ValueError('greeting_notice_validation_failed')
        mutual = await mutual_followings(service)
        if service.send_held() or service.store.get('pause_until', 0) > time.time():
            return None
        day = datetime.fromtimestamp(now, timezone(timedelta(hours=8))).date().isoformat()
        result = service.store.sync_greeting_audience(mutual, now=now, day=day, notice=NOTICE)
        service.log('greeting_audience_synced', **result)
        return result
    except Exception as exc:
        previous = service.store.get('audience_sync_status', {})
        service.store.set('audience_sync_status', dict(previous, error={'at': now, 'type': type(exc).__name__}))
        service.log('greeting_audience_sync_failed', category=type(exc).__name__)
        return None
