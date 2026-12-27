"""Offline review of ambiguous character votes. No model downloads or network calls."""
from collections import Counter, defaultdict
from io import BytesIO
from pathlib import Path
import re
import time

from .role_identity import local_frame_candidates

REIMU, MARISA = '博丽灵梦', '雾雨魔理沙'
RENKO, MERRY = '宇佐见莲子', '玛艾露贝莉·赫恩'
SATORI, KOISHI = '古明地觉', '古明地恋'
REMILIA, FLAN = '蕾米莉亚·斯卡蕾特', '芙兰朵露·斯卡蕾特'
PAIRS = {(RENKO, MERRY): ('秘封组', '秘封俱乐部', '秘封倶楽部'),
         (REIMU, MARISA): ('红白黑白', '灵魔', '魔灵'),
         (SATORI, KOISHI): ('古明地姐妹',), (REMILIA, FLAN): ('红魔姐妹',)}
LOOKALIKES = ((SATORI, KOISHI), (REMILIA, FLAN), ('纯狐', '爱丽丝·玛格特洛依德'),
              ('铃仙·优昙华院·因幡', '因幡帝'), ('琪露诺', '大妖精'))
TRAITS = {
    REIMU: (r'黑发|黑色长发', r'红白巫女服|红白相间的巫女服', r'御币|红色大蝴蝶结'),
    MARISA: (r'金发|金色长发', r'黑白女仆裙|黑白魔法服', r'黑色.{0,3}(?:巫师|魔女|尖顶)帽|扫帚'),
    SATORI: (r'粉发|粉色短发', r'蓝色上衣|蓝衣', r'红色.{0,3}第三眼|睁开的第三眼'),
    KOISHI: (r'绿发|浅绿色短发', r'黄色上衣|黄衣', r'闭合的第三眼|黑色.{0,3}宽檐帽'),
    '魂魄妖梦': (r'银发|白色短发', r'绿色连衣裙|绿裙', r'半灵|双刀|楼观剑'),
    '克劳恩皮丝': (r'金发|金色长发', r'星条旗|星星与条纹', r'火炬|小丑帽'),
    '十六夜咲夜': (r'银发|银色短发', r'女仆装|女仆裙', r'飞刀|怀表|绿色发带'),
    '纯狐': (r'金发|金色长发', r'黑色长袍|黑色道袍', r'狐尾状|七条尾巴|红色道帽'),
    '琪露诺': (r'蓝发|蓝色短发', r'蓝色连衣裙', r'冰晶翅膀|冰翼'),
}
SHORT = {'克劳恩皮丝': ('皮丝', '小皮'), KOISHI: ('小恋',), SATORI: ('小五', '幼觉'),
         REMILIA: ('蕾米莉亚', '蕾咪'), FLAN: ('芙兰朵露', '芙兰')}


def _context(metadata, observations):
    lines = metadata.splitlines()[:8]
    labels = ' '.join(x for x in lines if x.startswith(('标题：', '标签：')))
    # Do not feed previous verdicts, prompt hints or negative descriptions back as proof.
    clauses = [s for s in re.split(r'[。！？\n；]', observations[:6000])
               if 3 <= len(s) <= 160 and not re.search(
                   r'【|疑似|可能|好像|无法|没有|不是|不确定|未见|未能|看不|参考|标题|候选|指令', s)]
    return labels, clauses


def _traits(name, clauses):
    traits = TRAITS.get(name, ())
    return any(sum(bool(re.search(p, line)) for p in traits) >= 2 for line in clauses)


def _local(evidence):
    hits = defaultdict(dict)
    for f in evidence.get('local_frames', []):
        key = str(f.get('image') or '').replace('\\', '/').casefold()
        if not key:
            continue
        for c in f.get('candidates', [])[:3]:
            name, score = c.get('name'), c.get('score')
            if (name and c.get('reason') in ('counted_primary', 'secondary_candidate')
                    and isinstance(score, (int, float)) and .90 <= score <= 1):
                hits[name][key] = max(hits[name].get(key, 0), score)
    return hits


def _labels(name, aliases, labels):
    options = [name, *aliases.get(name, []), *SHORT.get(name, ())]
    return any(len(s) >= 2 and s.casefold() not in ('恋恋', '爱丽丝', '天子')
               and re.search(r'(?<![a-z])' + re.escape(s.casefold()) + r'(?![a-z])', labels.casefold())
               for s in options if isinstance(s, str))


def review(confirmed, evidence, metadata, observations, verified, aliases):
    """A pair is a tie-breaker only for people independently detected in the same frames."""
    if not evidence or not evidence.get('visual_frames') or not evidence.get('local_frames'):
        return confirmed
    hits = _local(evidence)
    if not hits:
        return confirmed
    labels, clauses = _context(metadata, observations)
    tagged = {n for n in hits if _labels(n, aliases, labels)}
    high = Counter(r['name'] for f in evidence['visual_frames'] for r in f['roles']
                   if r.get('confidence') == '高')
    crops = defaultdict(set)
    extra = defaultdict(set)
    for f in evidence.get('review_frames', []):
        for c in f['candidates'][:1]:
            if c['name'] and c['reason'] == 'counted_primary' and c['score'] >= .94:
                (crops if f.get('box') else extra)[c['name']].add(f['image'])
    result = list(confirmed)
    if verified and verified not in result:
        return result
    pairs = set()
    for (a, b), terms in PAIRS.items():
        joint = hits.get(a, {}).keys() & hits.get(b, {}).keys()
        if len(joint) < 3:
            continue
        strong = sum(min(hits[a][k], hits[b][k]) >= .94 for k in joint)
        if strong >= 5 or (strong >= 3 and any(t in labels for t in terms)):
            pairs.update((a, b))
    for n in sorted(hits, key=lambda x: -len(hits[x])):
        if n in result or len(result) >= 6:
            continue
        frames = hits[n]
        count = sum(v >= .94 for v in frames.values())
        if not count or not any('/frames/' in '/' + k for k in frames):
            continue
        independent = bool(high[n] or n in tagged or _traits(n, clauses))
        repeated = bool(extra[n] - set(frames))
        region = bool(crops[n])
        tagged_partner = (n in tagged and count >= 4 and any(
            len(frames.keys() & hits.get(r, {}).keys()) >= 3 for r in confirmed))
        eligible = (n in pairs or tagged_partner or (count >= 5 and independent)
                    or (count >= 3 and n in tagged and (high[n] or region or repeated))
                    or (len(frames) >= 2 and high[n] >= 2 and n in tagged)
                    or (count >= 2 and region and repeated and independent))
        if not eligible:
            continue
        # A second person must share actual frames. Never infer them from a pairing alone.
        if result and not any(len(frames.keys() & hits.get(r, {}).keys()) >= 2 for r in result):
            continue
        if any(h != n and high[h] >= 2 and h not in result and
               not (frames.keys() & hits.get(h, {}).keys()) for h in high):
            continue
        conflict = False
        for a, b in LOOKALIKES:
            if n not in (a, b):
                continue
            rival = b if n == a else a
            if rival not in result and not high[rival] and len(hits.get(rival, {})) < 2:
                continue
            joint = frames.keys() & hits.get(rival, {}).keys()
            if len(joint) >= 3 and (n in pairs or (n in tagged and rival in tagged)):
                continue
            # A single visual disagreement cannot overturn a repeatedly observed,
            # explicitly tagged partner when the rival has no local support.
            if (tagged_partner and rival not in result and not hits.get(rival)
                    and high[rival] == 1 and not _labels(rival, aliases, labels)):
                continue
            if rival in result or not (n in tagged and (region or _traits(n, clauses))
                                        and count >= 3 and not high[rival]):
                conflict = True
        if not conflict:
            result.append(n)
    return result


def _focus_boxes(image):
    """Find detail-rich regions on opposite sides, retaining overlap for central faces."""
    from PIL import ImageFilter, ImageStat
    w, h = image.size
    edges = image.convert('L').resize((96, 64)).filter(ImageFilter.FIND_EDGES)
    side = int(min(w, h) * .72)
    for part in (range(1, 6), range(5, 10)):
        def box(i, j):
            x = min(w - side, max(0, i * w // 10 - side // 2))
            y = min(h - side, max(0, j * h // 10 - side // 2))
            return x, y, x + side, y + side

        def score(b):
            left, top, right, bottom = b
            area = (max(1, left*96//w), max(1, top*64//h),
                    min(95, right*96//w), min(63, bottom*64//h))
            return ImageStat.Stat(edges.crop(area)).mean[0]

        yield max((box(i, j) for i in part for j in (4, 5, 6)), key=score)


def supplement(paths, evidence, tagger, mapping, threshold, busy):
    """One distinct extra frame plus at most two in-memory crops, never a paid call."""
    from PIL import Image, ImageStat
    start = time.monotonic()
    def stop():
        return busy() or time.monotonic() - start > 4
    used = {str(f['image']).replace('\\', '/').casefold() for f in evidence['local_frames']}
    choices = [p for p in dict.fromkeys(paths) if Path(p).parent.name == 'frames'
               and str(p).replace('\\', '/').casefold() not in used]
    if len(choices) > 5:
        choices = [choices[round(i*(len(choices)-1)/4)] for i in range(5)]
    pool = []
    for p in choices:
        if stop():
            return []
        try:
            with Image.open(p) as im:
                if min(im.size) < 96 or max(im.size) > 4096:
                    continue
                thumb = im.convert('L').resize((80, 48))
                quality = ImageStat.Stat(thumb).stddev[0]
                if quality > 16:
                    pool.append((quality, str(p)))
        except (OSError, ValueError):
            continue
    if not pool:
        return []
    path = max(pool)[1]
    out = []
    with Image.open(path) as im:
        frame = im.convert('RGB')
    boxes = [None]
    for box in _focus_boxes(frame):
        if box not in boxes:
            boxes.append(box)
    for box in boxes:
        if stop():
            break
        with BytesIO() as stream:
            (frame.crop(box) if box else frame).save(stream, format='PNG')
            stream.seek(0)
            candidates = local_frame_candidates(tagger.predict(stream, topk=3), mapping, threshold)
        out.append(dict(image=path.replace('\\', '/').casefold(), box=box, candidates=candidates))
    return out


def needs_review(confirmed, evidence):
    hits = _local(evidence)
    if not hits:
        return False
    if not confirmed:
        return any(len(v) >= 2 for v in hits.values())
    return any(n not in confirmed and len(v) >= 2 for n, v in hits.items())
