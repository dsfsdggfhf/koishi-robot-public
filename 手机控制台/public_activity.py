"""Read only verifiable public posts. Never return log tails or private conversations."""
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import re

_HEADER = re.compile(r"(?m)^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\] \[([A-Z]+)\] ")
_PICTURE = r"(?:（附表情包 [^\r\n]{1,160}?）)?："
_COMMENT = re.compile(r"已评论 (BV[A-Za-z0-9]{10})《([^\r\n]{1,300}?)》" + _PICTURE)
_REPLY = re.compile(r"(已回复评论|已回复动态评论|已@回复) aid=(\d+) root=(\d+) parent=(\d+)" + _PICTURE)
_DYNAMIC = re.compile(r"已回复动态评论 rpid=(\d+)" + _PICTURE)
_AT = re.compile(r"已回复@视频内容 (BV[A-Za-z0-9]{10}) uid=(\d+)\s*$")
_TYPES = {"已回复评论": "reply", "已回复动态评论": "dynamic", "已@回复": "mention"}
_REDACT = re.compile(
    r"(?i)https?://\S+|(?:sessdata|cookie|bili_jct|authorization|token|password|api[_-]?key|密码|密钥|授权码)\s*[:=：]\s*.+"
    r"|(?:sk-|user_|ghp_|bearer\s+)[a-z0-9_.+/=-]{6,}|[\w.+-]+@[\w.-]+\.\w+|@[\w.-]+"
    r"|\d{7,}|[a-z0-9_=-]{32,}"
)


def _safe(value, limit):
    if not isinstance(value, str) or "[文本已脱敏" in value:
        return ""
    value = re.sub(r"[\x00-\x09\x0b-\x1f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "", value)
    value = _REDACT.sub("〔已隐藏〕", value.strip())
    return value[:limit] + ("…" if len(value) > limit else "")


def _read(path, limit=6 << 20):
    try:
        if path.stat().st_size <= limit:
            obj = json.loads(path.read_text("utf-8-sig"))
            if isinstance(obj, dict):
                return obj
    except (OSError, ValueError):
        pass
    return {}


def _id(value):
    return str(value or 0)


def _index(root):
    table = defaultdict(list)
    for name in ("state", "chat_state"):
        rows = _read(root / "data" / (name + ".json")).get("history")
        if not isinstance(rows, list):
            continue
        for row in rows[-1000:]:
            if not isinstance(row, dict) or row.get("dry_run"):
                continue
            try:
                when = datetime.fromisoformat(row["time"])
            except (ValueError, TypeError, KeyError):
                continue
            if when.tzinfo is not None:
                continue
            action = row.get("action")
            keys = []
            if action == "comment_sent":
                keys.append(("comment", row.get("bvid")))
            elif action in ("comment_auto_reply", "at_reply", "dynamic_comment_reply"):
                kind = {"comment_auto_reply": "reply", "at_reply": "mention",
                        "dynamic_comment_reply": "dynamic"}[action]
                keys.append((kind, _id(row.get("aid") or row.get("oid")),
                             _id(row.get("root_id")), _id(row.get("parent_id"))))
                if kind == "dynamic":
                    keys.append((kind, _id(row.get("rpid"))))
                if kind == "mention" and row.get("video_summary_reply"):
                    keys.append(("video", row.get("bvid"), _id(row.get("uid"))))
            for key in keys:
                if all(isinstance(k, str) for k in key):
                    table[key].append((when, row))
    return table


def _tail(path):
    try:
        with path.open("rb") as stream:
            stream.seek(0, 2)
            pos = max(0, stream.tell() - (2 << 20))
            stream.seek(pos)
            raw = stream.read(2 << 20)
    except OSError:
        return
    text = (raw.partition(b"\n")[2] if pos else raw).decode("utf-8", "replace")
    headers = list(_HEADER.finditer(text))
    for i in reversed(range(len(headers))):
        header = headers[i]
        if header[2] != "SUCCESS":
            continue
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        block = text[header.end():min(end, header.end() + 4096)].replace("\r\n", "\n")
        title = ""
        if match := _COMMENT.match(block):
            key, title = ("comment", match[1]), match[2]
        elif match := _REPLY.match(block):
            key = (_TYPES[match[1]], match[2], match[3], match[4])
        elif match := _DYNAMIC.match(block):
            key = ("dynamic", match[1])
        elif match := _AT.match(block):
            key = ("video", match[1], match[2])
        else:
            continue
        try:
            stamp = datetime.fromisoformat(header[1])
        except ValueError:
            continue
        yield stamp, key, title, block[match.end():].rstrip("\n")


def _excerpts(root):
    jobs = _read(root / "data" / "at_video_tasks.json", 32 << 20).get("jobs")
    if isinstance(jobs, dict):
        for job in jobs.values():
            if (isinstance(job, dict) and job.get("phase") in ("reply_sent", "root_sending")
                    and job.get("reply_excerpt")):
                key = tuple(_id(job.get(k)) for k in ("bvid", "uid", "aid", "root", "parent"))
                yield key, (job.get("reply_excerpt"), job.get("incoming"), (job.get("video") or {}).get("title"))


def public_activity(root: Path):
    table = _index(root)
    logs = root / "logs"
    events = [item for name in ("supervised_run.log", "supervised_chat-run.log")
              for item in _tail(logs / name)]
    items, seen, counts, budget = [], set(), Counter(), 76000
    excerpts = None
    for when, key, title, body in sorted(events, key=lambda x: x[0], reverse=True):
        kind = key[0]
        group = "mention" if kind == "video" else kind
        if counts[group] >= (12 if group in ("comment", "reply") else 5):
            continue
        matches = [row for stamp, row in table.get(key, ()) if abs((stamp - when).total_seconds()) <= 15]
        if len(matches) != 1 or id(matches[0]) in seen:
            continue
        row = matches[0]
        original = row.get("source_comment")
        if kind == "video":
            if excerpts is None:
                excerpts = dict(_excerpts(root))
            ident = tuple(_id(row.get(k)) for k in ("bvid", "uid", "aid", "root_id", "parent_id"))
            if ident not in excerpts:
                continue
            body, original, title = excerpts[ident]
        else:
            field = "comment" if kind == "comment" else "reply"
            size = row.get(field + "_chars")
            if size is None:
                masked = re.fullmatch(r"\[文本已脱敏 chars=(\d+) bytes=\d+\]", str(row.get("reply")))
                if masked:
                    size = int(masked[1])
            if not body or size != len(body):
                continue
            sig = row.get(field + "_signature")
            if sig:
                if field == "comment":
                    from bili_social_bot.video_quality import body_signature as signature
                else:
                    from bili_social_bot.reply_style import fingerprint as signature
                if signature(body) != sig:
                    continue
        output = _safe(body, 620)
        if not output:
            continue
        item = dict(time=when.isoformat(), kind=group, title=_safe(title or row.get("video_title"), 100),
                    original=_safe(original, 200) if kind != "comment" else "",
                    text=output, excerpt=kind == "video")
        cost = len(json.dumps(item)) + 2
        if cost > budget:
            continue
        budget -= cost
        counts[group] += 1
        seen.add(id(row))
        items.append(item)
    return {"items": items}
