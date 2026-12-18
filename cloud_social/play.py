"""Text-only activities. The caller commits progress together with the inbound job."""
import json
import re
from datetime import timedelta


def put(store, key, value):
    # No nested context manager: the command and its confirmation share a transaction.
    store.db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)', (key, json.dumps(value, ensure_ascii=False)))


# Short, original clues based on the local character and work reference cards.
# Alternate names are accepted explicitly. No generated answers or fuzzy scoring.
BANK = {
    '角色': (
        ('住在地底的姐妹里，哪一位闭上了第三只眼？', '她操纵无意识。', '古明地恋|恋恋|恋|Koishi'),
        ('在雾之湖附近，把冷气变成冰的妖精是谁？', '《红魔乡》第二面 Boss。', '琪露诺|Cirno|⑨'),
        ('地灵殿的主人是谁？', '她可以读心，是恋的姐姐。', '古明地觉|觉姐姐|觉|Satori'),
        ('谁在地底的桥上守望，还能操纵嫉妒心？', '地灵殿第二面，姓水桥。', '水桥帕露西|帕露西|帕露希'),
        ('谁扛着相机，往来幻想乡各处找新闻？', '她是鸦天狗记者，姓射命丸。', '射命丸文|文文|文'),
        ('迷途竹林里，有位服下蓬莱之药的人类，《永夜抄》EX 关能遇见谁？', '她姓藤原。', '藤原妹红|妹红'),
    ),
    '作品': (
        ('正作编号 TH11 对应哪部作品？', '故事从异常的间歇泉开始。', '东方地灵殿|地灵殿|TH11'),
        ('红雾遮住夏天的天空，灵梦去解决异变。这是哪一作？', '整数编号 TH06。', '东方红魔乡|红魔乡|TH06'),
        ('春天迟迟没来，白玉楼还有一株西行妖。这是哪一作？', '整数编号 TH07。', '东方妖妖梦|妖妖梦|TH07'),
        ('有一作以假月和漫长的夜晚为线索，编号 TH08。它叫什么？', '名字最后一个字是“抄”。', '东方永夜抄|永夜抄|TH08'),
        ('黑白影绘之前，原曲《Bad Apple!!》最早出现在哪部作品？', '旧作 TH04，第三面道中。', '东方幻想乡|幻想乡|TH04'),
    ),
    '原曲': (
        ('《地灵殿》Extra 关，古明地恋登场时的主题曲叫什么？', '名字里有“妖怪少女”。', '哈德曼的妖怪少女|哈特曼的妖怪少女|ハルトマンの妖怪少女'),
        ('古明地恋出场之前，《地灵殿》Extra 道中响起的曲子叫什么？', '英文标题，首词是 Last。', 'Last Remote|ラストリモート'),
        ('《东方幻想乡》第三面道中，有首名字里带水果的曲子。是哪首？', '后来有了知名的黑白影绘。', 'Bad Apple!!|Bad Apple|坏苹果'),
        ('《红魔乡》Extra 关，芙兰朵露的主题曲以两个英文字母开头，叫什么？', '标题末尾是一个问句。', 'U.N.オーエンは彼女なのか？|U.N.OWEN就是她吗|U.N.欧文就是她吗|U.N. Owen Was Her?|U.N.欧文是她吗'),
    ),
    '符卡': (
        ('QED「495年的波纹」是哪位角色的符卡？', '在红魔馆能见到的妹妹。', '芙兰朵露·斯卡蕾特|芙兰朵露|芙兰|Flandre'),
        ('恋符「Master Spark」的使用者是谁？', '这位魔法使常戴黑白大帽子。', '雾雨魔理沙|魔理沙|Marisa'),
        ('灵符「梦想封印」是谁的符卡？', '住在神社的红白巫女。', '博丽灵梦|灵梦|Reimu'),
        ('禁忌「四重存在」是哪位角色的符卡？', '《红魔乡》Extra 关，名字里有“芙兰”。', '芙兰朵露·斯卡蕾特|芙兰朵露|芙兰|Flandre'),
    ),
}


def _answer(s):
    return re.sub(r'[\s·.。!！?？《》「」]', '', s).casefold()


def quiz(store, uid, text):
    key = 'quiz:' + uid
    current = store.get(key, {})
    match = re.fullmatch(r'(?:开始|来玩|来一题)?(?:东方猜谜(?:小游戏)?|猜谜)(?:[ ：:]*(角色|符卡|原曲|作品))?', text)
    if match or (current and text in ('下一题','换一题','再来一题','跳过')):
        topic = (match[1] if match else current['topic']) or '角色'
        index = current.get('rounds', {}).get(topic, 0) % len(BANK[topic])
        current.update(topic=topic, index=index, active=True)
        current.setdefault('rounds', {})[topic] = index + 1
        put(store, key, current)
        return f'【猜{topic}】{BANK[topic][index][0]}\n直接回答或发“我猜 答案”。可发“提示”“下一题”“揭晓答案”“退出猜谜”。'
    if not current:
        return None
    if text in ('退出猜谜','结束猜谜','不玩了'):
        put(store, key, {})
        return '先玩到这里啦，这次一共猜对了%d题。' % current.get('score', 0)
    if not current.get('active'):
        return None
    question, hint, choices = BANK[current['topic']][current['index']]
    answers = choices.split('|')
    if text in ('猜谜提示','提示','来个提示','提示一下'):
        return '给你一条线索～' + hint
    guess = re.fullmatch(r'(?:我猜|答案是|猜谜答案)[ ：:]*(.{1,45})', text)
    value = _answer(guess[1] if guess else text)
    correct = value in {_answer(a) for a in answers}
    if correct or text in ('答案','揭晓答案','公布答案','猜不出来'):
        current['active'] = False
        current['score'] = current.get('score', 0) + int(correct)
        put(store, key, current)
        return (('猜对啦！' if correct else '揭晓啦～') + '答案是' + answers[0] +
                f'。累计答对{current["score"]}题。想再玩就发“下一题”。')
    if guess or any(value in {_answer(a) for a in row[2].split('|')} for rows in BANK.values() for row in rows):
        return '还差一点，试试这条线索～' + hint
    return None  # a game must never consume unrelated conversation


# Each node is a complete scene. Child keys are the previous path plus A or B.
STORY = {
    '': '湖边的小邮局只在月亮升起时开门。今晚，恋恋收到一封没有地址的信。信封很轻，贴着耳朵却能听见雨声。门外，一只纸船停在水洼里，一串湿脚印绕过了后院。\nA 坐上纸船　B 跟着脚印',
    'A': '纸船竟能装下两个人。它从水洼驶进星光里，经过一座灯塔。守灯人伸出手，掌心放着一颗没落下来的雨滴。“有人借走了夏天，”他说，“你们来还吗？”\nA 把信递给他　B 问问他想念哪一天',
    'B': '脚印在梨树下消失了。一只刺猬正把落叶钉成日历，六月那页却空了一大块。它闻闻信封，眼睛亮了起来。“这是我等了好久的那场雨！”\nA 一起拆信　B 先替它找把伞',
    'AA': '守灯人把信纸卷成小喇叭，向湖面轻轻一吹。远处一座淹没的村庄亮起了窗灯。每扇窗都传来一句“在呢”。原来这封信在点名呀。\nA 回一声“在呢”　B 把灯也点亮',
    'AB': '“有一天，我和妹妹在雨里跑丢了一只红鞋。”守灯人说。纸船晃了晃，船底慢慢浮出一只小鞋，里面睡着两颗还没醒的种子。\nA 把种子种下　B 让鞋子回家',
    'BA': '信封里落出三滴雨，一滴落在草上，一滴落在刺猬鼻尖，最后一滴悬在你手边。那滴雨里，有一张小小的、正在笑的脸。\nA 喊它出来玩　B 把它放在六月那页',
    'BB': '找来的小伞有点漏。刺猬却说，最喜欢雨点从破洞钻进来的声音。我们听了半天，原来那是六月忘在树下的一首歌。\nA 把歌记下来　B 和它一起唱',
    'AAA': '你的声音荡过湖面，连水底最小的窗户也亮了。守灯人在信封背后郑重地打了个勾。雨终于落了下来，船上的我们却一点儿也没淋湿。',
    'AAB': '灯芯亮起的一瞬，湖底的窗子变成一群萤火虫。它们一路把纸船送回邮局，在门口留下一枚会发光的邮票。',
    'ABA': '第二天，灯塔边开了两朵红花。风一吹，它们就像两个小孩，穿着一双崭新的红鞋，争先恐后地往前跑。',
    'ABB': '小红鞋沿着水流漂过桥洞。对岸，一位白发奶奶伸手接住了它。“哥哥，”她朝灯塔喊，“另一只我也一直留着呢。”',
    'BAA': '雨滴里钻出一个小小的六月，抱着半块西瓜。我们坐在梨树下，直到最后一颗瓜子也被小心地种进土里。',
    'BAB': '空白的六月重新长出了日期。刺猬把今天圈了两遍，一遍留给久等的雨，一遍留给陪它等雨的朋友。',
    'BBA': '你在信纸上画满了雨点。以后每逢有人睡不着，邮局就把那张纸铺在窗台上。轻轻一碰，整条街都能听见六月。',
    'BBB': '唱到最后一段，树上的梨子也跟着摇摇摆摆。刺猬笑着收起伞。原来六月一直没走，它只是想多听一遍副歌。',
}


def chapter(node):
    end = '故事讲完啦，晚安，愿你做个好梦。' if len(node) == 3 else '发“故事选A”或“故事选B”决定下一晚的走向。'
    return '《雨声邮局》\n' + STORY[node] + '\n' + end


def story(store, uid, text, day, can_receive):
    key = 'story:' + uid
    state = store.get(key)
    if text in ('关闭晚安故事','停止晚安故事','退出故事','取消晚安故事'):
        put(store, key, {})
        return '晚安故事已关闭，原来的晚安设置保持不变。'
    if text in ('开启晚安故事','开始晚安故事','互动式晚安故事','晚安故事','查看晚安故事','继续故事','继续晚安故事'):
        if not state:
            if text in ('晚安故事','查看晚安故事','继续故事','继续晚安故事'):
                return '私信发“开启晚安故事”读第一章。选好分支后，下一个符合设置的晚安会接着讲。'
            if not can_receive:
                return '你的晚安当前不可用。请先确认互关、接收设置和问候通知。'
            state = {'node': ''}
            put(store, key, state)
        if _uncertain(store,state):
            return '上次故事发出后没拿到回执，先不重发。想继续可以再发一次“故事选A”或“故事选B”。'
        if state.get('pending'):
            return '已经选好下一章啦，最早在' + state['day'] + '的晚安时继续。可发“关闭晚安故事”。'
        return chapter(state['node'])
    choice = re.fullmatch(r'(?:故事选|故事选择|选择|选|故事)[ ：:]*([AaBbＡＢａｂ])', text)
    if not choice and state and not store.get('quiz:'+uid,{}).get('active'):
        choice = re.fullmatch(r'([aAbB])', text)
    if not choice:
        return None
    if not state:
        return '先发“开启晚安故事”看看开头吧。' if text.startswith('故事') else None
    if not can_receive:
        return '晚安当前不可用，没安排续篇。'
    pick = 'A' if choice[1] in 'AaＡａ' else 'B'
    state.pop('attempt',None)
    state.update(pending=state['node']+pick, day=(day+timedelta(days=1)).isoformat())
    put(store, key, state)
    return f'记下选项{pick}啦。最早从{state["day"]}起，下一次可接收的晚安会接着讲。'


def _uncertain(store, state):
    return state.get('attempt') and (store.job(state['attempt']) or {}).get('status') in ('dispatching','unknown')


def nightly_story(store, job):
    if job['kind'] != 'nightly' or job['id'] != f"nightly:{job['day']}:{job['uid']}":
        return None
    state = store.get('story:' + job['uid']) or {}
    if not state.get('pending') or job['day'] < state['day'] or _uncertain(store,state):
        return None
    return state, '晚安呀～\n' + chapter(state['pending'])


def mark_attempt(store, job, reading):
    reading[0]['attempt']=job['id']
    store.set('story:'+job['uid'],reading[0])


def finish_story(store, job, reading, sent_at):
    """Only a confirmed nightly receipt may advance the chapter."""
    state, body = reading
    key = 'story:' + job['uid']
    with store.db:
        changed = store.db.execute(
            "UPDATE jobs SET status='sent', sent_at=?, body=? WHERE id=? AND status='dispatching'",
            (sent_at,body,job['id'])).rowcount
        if changed and store.get(key) == state:
            node = state['pending']
            put(store,key,{'node':node} if len(node)<3 else {})
