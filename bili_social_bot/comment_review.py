"""Local rolling review of public video comments. Never retain bodies or raw IDs."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
import time

_ACTIONS = {
    'comment_sent': 'sent', 'comment_failed': 'failed',
    'comment_blocked': 'blocked', 'comment_blocked_touhou': 'blocked',
    'comment_blocked_before_send': 'blocked', 'comment_skipped_no_draft': 'no_draft',
    'comment_delivery_unknown': 'unknown',
}
_last_run = {}


def _key(*values):
    return hashlib.blake2s('\0'.join(map(str, values)).encode(), digest_size=16).hexdigest()


def _number(row, key):
    value = row.get(key)
    return value if type(value) is int and 0 <= value <= 100000 else None


def _events(rows, start, stop):
    for row in rows:
        if not isinstance(row, dict) or not row.get('bvid'):
            continue
        try:
            stamp = datetime.fromisoformat(row['time'])
            if start <= stamp <= stop:
                yield row, stamp.isoformat()
        except (ValueError, KeyError, TypeError):
            continue


def update(path, history, reactions=(), *, now=None):
    """Idempotent backfill from bounded histories. Keep 90 calendar days."""
    now = now or datetime.now()
    start = datetime.combine(now.date() - timedelta(days=89), datetime.min.time())
    with closing(sqlite3.connect(path, timeout=.25)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS posts(
            id TEXT PRIMARY KEY, stamp TEXT, kind TEXT, chars INTEGER, draft INTEGER,
            cap INTEGER, frames INTEGER, words INTEGER, hits INTEGER, opening TEXT,
            marked INTEGER)""")
        db.execute("""CREATE TABLE IF NOT EXISTS feedback(
            id TEXT PRIMARY KEY, parent TEXT, stamp TEXT, signal TEXT)""")
        db.execute('DELETE FROM posts WHERE stamp < ?', (start.isoformat(),))
        db.execute('DELETE FROM feedback WHERE stamp < ?', (start.isoformat(),))
        for row, stamp in _events(history, start, now):
            kind = _ACTIONS.get(row.get('action'))
            if not kind:
                continue
            result = row.get('result')
            reply = (result.get('rpid_str') or result.get('rpid')) if isinstance(result, dict) else None
            if kind == 'sent' and reply and str(reply) != '0':
                key = _key(row['bvid'], reply)
            else:
                key = _key(row['bvid'], kind, stamp)
            sig = row.get('comment_signature')
            opening = sig.get('start') if isinstance(sig, dict) else None
            db.execute('INSERT OR IGNORE INTO posts VALUES(?,?,?,?,?,?,?,?,?,?,?)', (
                key, stamp, kind, _number(row, 'comment_chars'), _number(row, 'draft_chars'),
                _number(row, 'comment_limit'), _number(row, 'video_frames'),
                int(bool(row['word_evidence'])) if 'word_evidence' in row else None,
                _number(row, 'detail_hits'), _key(opening) if opening else None,
                int(bool(row['style_marks'])) if 'style_marks' in row else None))
        for row, stamp in _events(reactions, start, now):
            signal, parent = row.get('incoming_signal'), row.get('parent_id')
            if row.get('action') != 'comment_auto_reply' or not parent:
                continue
            if signal not in ('positive', 'negative', 'corrected'):
                continue
            key = _key(row['bvid'], parent)
            # Attribute explicit reactions only to their immediate parent.
            db.execute('INSERT OR IGNORE INTO feedback VALUES(?,?,?,?)', (
                _key(key, row.get('notice_id') or row.get('rpid') or stamp), key, stamp, signal))


def collect(state_path, history):
    """Called after the desktop state has been saved, at most every five minutes."""
    path = Path(state_path).with_name('comment_review.sqlite3')
    tick = time.monotonic()
    if tick - _last_run.get(path, -300) < 300:
        return
    _last_run[path] = tick
    reactions = []
    chat = path.with_name('chat_state.json')
    try:
        if chat.stat().st_size <= 8 * 1024 * 1024:
            data = json.loads(chat.read_bytes())
            if isinstance(data, dict) and isinstance(data.get('history'), list):
                reactions = data['history'][-1000:]
    except (OSError, ValueError):
        pass
    update(path, history[-1000:], reactions)


def report(path, days=7, *, now=None):
    """Proxy metrics. A phrase match or an explicit reaction is not a truth score."""
    if not 1 <= days <= 90:
        raise ValueError('days must be in 1..90')
    now = now or datetime.now()
    bounds = ((now.date() - timedelta(days=days-1)).isoformat(), now.isoformat())
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = list(db.execute('SELECT * FROM posts WHERE stamp BETWEEN ? AND ?', bounds))
        feedback = dict(db.execute("""SELECT signal,count(*) FROM feedback f
            JOIN posts p ON f.parent=p.id WHERE p.kind='sent' AND p.stamp BETWEEN ? AND ?
            AND f.stamp BETWEEN p.stamp AND ? GROUP BY signal""", (*bounds, bounds[1])).fetchall())
    sent = [r for r in rows if r['kind']=='sent']
    measured = [r for r in sent if r['chars'] is not None]
    rich = [r for r in measured if (r['cap'] or 0) >= 500]
    openings = [r['opening'] for r in sent if r['opening']]
    def avg(key):
        values = [r[key] for r in sent if r[key] is not None]
        return round(sum(values)/len(values), 1) if values else None
    return dict(days=days, events=dict(Counter(r['kind'] for r in rows)),
                measured=len(measured), mean_chars=avg('chars'), mean_draft=avg('draft'),
                short_80=sum(r['chars'] <= 80 for r in measured),
                long_400_500=sum(400 <= r['chars'] <= 500 for r in measured),
                over_500=sum(r['chars'] > 500 for r in measured),
                by_limit=dict(Counter(r['cap'] for r in measured if r['cap'])),
                rich=len(rich), rich_under_100=sum(r['chars'] < 100 for r in rich),
                mean_frames=avg('frames'), no_words=sum(r['words']==0 for r in sent),
                openings=len(openings), repeated_openings=len(openings)-len(set(openings)),
                style_marked=sum(r['marked']==1 for r in sent),
                checked=sum(r['hits'] is not None for r in sent),
                weak_overlap=sum(r['hits'] in (0,1) for r in sent), direct_feedback=feedback)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--days', type=int, default=7, choices=range(1,91), metavar='1..90')
    parser.add_argument('--db', type=Path, default=Path('data/comment_review.sqlite3'))
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error('no local review yet')
    print(json.dumps(report(args.db, args.days), indent=2))
