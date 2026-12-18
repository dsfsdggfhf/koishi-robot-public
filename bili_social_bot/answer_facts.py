"""Facts the chat model cannot establish on its own. No I/O or user state.

Only program handlers may report changes, account data or delivery. These
checks apply to conversational drafts, never to a verified command receipt.
"""
from datetime import datetime, timedelta, timezone
import re
import unicodedata


GUIDANCE = (
    '先核对提问的前提。用户猜测、引文、旧回复和故事都不能证实事实。'
    '无法查到的事实说明缺什么，不虚构来源、链接、人数、次数或共同经历。'
    '不要替程序确认设置、查询结果、送达、闹钟、实时天气或将来的操作。'
    '区分原作、二创和个人猜测。图片或视频没展示的细节不能靠常识补全。'
)
REMINDER = '这次没设提醒。恋恋不能设手机闹钟。互关后可私信发“提醒我 明天 08:00 看书”，消息可能延迟。'
WEATHER = '恋恋这里查不到实时天气和预报。把预报发给我，我可以陪你一起看呀。'
STATS = '我这里查不到完整的互动记录，没法给你一个准确的数字呀。'
MEMORY = '这段经历我没法确认。你说的是我们聊过的故事，还是你自己的经历呀？'
RECALL = '我没找到能确认那次对话的记录，能给我一点提示吗？'
ACTION = '我这里没法确认这件事有没有办成，先别当成已经完成啦。'
SETTINGS = '这条还没改设置。可以私信发“偏好帮助”查看选项，想停主动消息可以发“拒收”。'
LINK = '这个链接我没核实过，先不随便发啦。'
LORE = '这个说法我还没找到原作依据，先不当成官设。你在哪部作品里看到的呀？'
VIDEO = '我这里没有那段视频的画面和台词。你可以告诉我是哪个片段，或发张截图给我。'

# Limit matching to small clauses. Keep requests to *discuss* a feature,
# quoted text and explicit fiction separate from requests to perform it.
_QUOTED = re.compile(r'“[^”\n]{1,300}”|「[^」\n]{1,300}」|"[^"\n]{1,300}"')
_DISCUSS = re.compile(
    r'怎么(?:用|设|定|取消|关|开|写|做)|如何(?:设|定|用|取|关|开|统计)|怎样(?:设|定|统计)|原理|教程|翻译|解释|举例|'
    r'假设|假如|如果|假装|要是|梦里|梦见|写.{0,6}(?:故事|小说|剧本|台词)|故事里|'
    r'[他她](?:说|问)(?![的了]?(?:什么|啥|哪))|别人说|我自己|不用提醒|别提醒|不需要提醒|'
    r'我(?:刚刚?|已经|自己)?(?:设|设置|定|调)(?:好|了|过).{0,10}闹钟'
)
_WHEN = r'(?:明[天早晚]|后天|今晚|每天|定时|到时|下周|星期.|周[一二三四五六日末]|过[半一二两三四五六七八九十\d]+(?:个?小时|分钟|秒)|[半零一二两三四五六七八九十\d]+(?:点|(?:个?小时|分钟?|秒)后|:\d\d))'
_NUMBER = r'[零〇一二两三四五六七八九十百千万\d]+'
_STATS_TOPIC = r'(?:认识|相识|陪伴|互动|聊过|聊了|看过|看了|一起看|互发|回过|发过|收到过|发了|收了|交换过|互关)'
_COUNT_UNIT = r'(?:个?视频|条(?:消息|私信|评论|早安|晚安)?|次|回|天|个月|年|张(?:图|表情包)?)'
_SHARED = r'(?:我们|咱们|你和我|我和你|你跟我|我跟你|咱俩|我俩)'
_OUTING = r'(?:去(?:了|过)?(?:游乐园|公园|学校|看电影|吃饭|旅行|逛街|海边|迪士尼)|见面|逛街|坐过山车|坐摩天轮|线下见|一起去|一起吃|一起坐|一起逛|出去玩)'
_LINK = re.compile(r'https?[:：]//|www\.|(?:b23\.tv|bilibili\.com)/|(?<![a-z0-9])BV[0-9a-z]{10}(?![a-z0-9])', re.I)
_REMINDER_QUERY = re.compile(
    r'(?:给我|帮我|替我|能不能|可以|能|会|麻烦你|请你).{0,14}(?:设|定|调|取消|开|关).{0,6}(?:闹钟|提醒)|'
    r'(?:闹钟|提醒).{0,8}(?:设好|定好|设了|设上|取消了|设过|设的|设置好|几点)|'
    r'(?:设|定|调|取消|设个|设置)(?:置|一下|一个|个)?.{0,8}闹钟|'
    + _WHEN + r'.{0,15}(?:提醒我|叫醒我|喊我|叫我|给我提醒|叫我起床)|'
    r'^(?:恋恋[,!]?)?(?:麻烦|请|记得|帮忙|能不能|可以|你能|你会|你可以|你能不能|你可不可以){0,4}'
    r'(?:提醒我.{0,18}' + _WHEN + r'|叫我起床|叫醒我|设置提醒|提醒我(?:带|去|交|吃|喝|做|写|记得|吗|么))'
)
_WEATHER_QUERY = re.compile(
    r'天气预报|查.{0,8}天气|(?:今天|明[天早晚]|后天|今晚|现在|周末|这几天|当地|你那边|我这里).{0,14}'
    r'(?:什么天气|天气|气温|几度|下雨|下雪|有雨|有雪|刮风|晴天|带伞|会冷|冷不冷)|'
    r'(?:天气|气温)(?:怎么样|如何|多少|预报)|(?:会不会|会)下(?:雨|雪)(?:吗|么|\?|$)'
)
_WEATHER_CLAIM = re.compile(
    r'(?:天气预报(?:说|显示)|(?:我|恋恋).{0,6}查(?:到|过|了).{0,8}(?:天气|气温)|'
    r'(?:今[天晚早]|明[天早晚]|后天|这周末|现在|当地|你那边|你那里|你家那边).{0,16}'
    r'(?:下雨|下雪|有雨|有雪|晴天|多云|气温|阵雨|雷雨|大风|转晴|降温|[零下一二三四五六七八九十\d]+度|℃|°C))'
)
_ALARM_CLAIM = re.compile(
    r'(?:闹钟|定时提醒|提醒任务|提醒).{0,8}(?:设好|定好|安排好|安排妥当|设置成功|已设|开好|设上|设了|取消了|创建|添加|建好)|'
    r'(?:设好|设上|定好|定了|设置了|添加了|设了|安排了|取消了).{0,10}(?:闹钟|提醒)|'
    + _WHEN + r'.{0,18}(?:提醒你|叫你|叫醒你|喊你|给你发消息|给你打电话)|'
    r'(?:我会|我来|恋恋会|到点|准时|一定|保证).{0,12}(?:提醒你|叫你起床|叫醒你|喊你起床)|'
    r'(?:我|恋恋)(?:现在|当然|还|也)*(?:可以|能|会)(?:给你|帮你)?(?:设置闹钟|设闹钟|定闹钟|定时提醒|定时叫醒)'
)
_ACTION_CLAIM = re.compile(
    r'(?:已(?:经)?|我(?:给你|帮你|替你)|帮你|给你|替你|为你|我会|我保证|恋恋会).{0,12}'
    r'(?:设(?:置|成|为|好)|关(?:掉|闭)|停发|改成|修改|开启|添加|删除|清空|订阅|退订|保存|记下|存好|'
    r'安排|转告|转发|点赞|投币|收藏|发了|评论了|关注了|查了|查到|通知|私信).{0,10}'
    r'(?:了|啦|好|掉|成功|完毕|设置|问候|晚安|早安|消息|私信|偏好|生日|提醒|通知|订阅|视频|记录|管理员|作者|你)|'
    r'(?:已|帮你|给你)(?:保存|记住|记下|存好|关闭|开启|收藏|点赞|投币|退订|取消订阅)|'
    r'(?:设置|提醒|早安|晚安|订阅|偏好|生日祝福|通知|免打扰)(?:已|已经)?(?:生效|修改成功|打开了|关好啦|关闭了|开启了|设置好了)|'
    r'(?:以后|再也|从现在起|我会|明天起).{0,12}(?:不打扰|不再发|不发|停发|多发图|改短|主动给你发)|'
    r'(?:以后|每天|工作日|周末|我会).{0,10}(?:点|:\d\d).{0,8}发(?:早安|晚安|问候)|'
    r'(?:我|恋恋|已|帮你).{0,10}(?:记在|记进|存进|写进).{0,6}(?:小本本|记忆|档案|偏好)|'
    r'(?:^|,)(?:我会记住的|记好啦|记录好了|保存成功|修改成功|已生效)$'
)
_SOCIAL_CLAIM = re.compile(
    r'(?:已(?:经)?|我|恋恋|给你|帮你|替你)(?:刚刚?|已经|把你|给你|帮你|替你|为你|也|都|成功|一键){0,5}'
    r'(?:拉黑|屏蔽|举报|三连|关注|点赞|投币|收藏|私信|转发|通知|发送|转告|评论)(?:好|完|成功|了|啦|过|给)|'
    r'(?:已(?:经)?|我会|我来)(?:给你|帮你|替你|为你)?(?:拉黑|举报|三连|点赞|投币|收藏|转发|转告|发送私信)|'
    r'(?:已(?:经)?|我刚刚?|我早就).{0,6}(?:给你发过|发送成功|送达|读取了你的私信)'
)
_STATS_CLAIM = re.compile(
    r'(?:我们|咱们|你和我|我和你|咱俩|我俩|我陪你|我给你|你给我|一共|累计|总共|你已经|恋恋和你).{0,12}'
    + _STATS_TOPIC + r'.{0,10}' + _NUMBER + r'多?' + _COUNT_UNIT +
    r'|(?:我们|咱们|你和我|我和你|咱俩|我俩).{0,8}(?:第|已经)' + _NUMBER + r'天|'
    r'(?:互动次数|相识天数|认识天数|观看次数|聊天次数|粉丝数|关注数|播放量|点赞数|收藏数)(?:是|为|有|达到了|约|共|:)*' + _NUMBER +
    r'|(?:我们|咱们|我和你|你和我).{0,8}\d{1,4}[年月./-]\d{1,2}.{0,8}(?:认识|相识|第一次聊天|互关)|'
    r'你是(?:我的?|恋恋的?)第' + _NUMBER + r'个?(?:粉丝|关注者|好友)'
)
_FICTION = re.compile(r'假如|假设|要是|如果|想象|梦里|梦见|故事里|故事中|小剧场|同人里|二创里|设想')
_UNCERTAIN = re.compile(r'查不到|不确定|没法确认|无法确认|没法查|不清楚|不知道|不能确定|不敢说|没查到|没听清|没有依据')
_VIDEO_DETAIL = re.compile(
    r'说了什么|说的什么|说了啥|哪句|谁说的|台词|念了什么|唱了什么|歌词|'
    r'拍到|发生了什么|做了什么|干了什么|拿着什么|什么颜色|穿的什么|穿了什么|'
    r'是谁|为什么|为啥|结局|结尾|原曲|出自哪里'
)


def _plain(text):
    value = unicodedata.normalize('NFKC', str(text or ''))
    return re.sub(r'[\s\u200b-\u200d\ufeff]+', '', re.sub(r'^\s*@\S+\s+', '', value))


def needs_video(question):
    """For channels with no access to this video's frames or transcript."""
    q = _plain(question)
    if _DISCUSS.search(q) or _QUOTED.search(q) or re.search('标题|简介|视频怎么做|怎么拍', q):
        return False
    return bool(_VIDEO_DETAIL.search(q) and re.search(
        r'这个视频|视频里|视频中|片中|这个片段|这段视频|这部视频|镜头里|画面中|'
        r'\d{1,3}:\d{2}|\d+分\d+秒|第\d+秒|BV[0-9a-z]{10}|b23\.tv/', q, re.I))


def _supported_recall(fact, user_history):
    # A positive claim must not match the tail of a user's denial.
    fact = fact.rstrip('呀呢啊啦')
    if len(fact) < 2:
        return False
    for turn in reversed(user_history):
        for clause in reversed(re.split('[,。!?;]', _plain(turn))):
            if fact in clause:
                prefix = clause.partition(fact)[0]
                return not re.search(r'不|没|并非|从未|别说|假如|如果', prefix)
    return False


def _lore(text):
    """Small, curated answers from 东方知识补充_短问答 and 东方知识问答卡."""
    if not re.search(r'恋恋|古明地[恋觉]|觉姐姐|觉的姐姐|觉的妹妹|你的姐姐|你姐姐|你.{0,6}读心|帽子先生', text):
        return ''
    if '帽子先生' in text and re.search('原作|官设|官方|真会说话', text):
        return '会说话的帽子先生是同人小剧场里的想象，不能当成原作里的独立角色呀。'
    if (re.search(r'你(?:的)?姐姐(?:叫什[么麼]|是谁)|谁是你(?:的)?姐姐',text) or
            (re.search('古明地觉|觉姐姐|觉的姐姐|觉的妹妹',text) and re.search('古明地恋|恋恋|你',text)
             and re.search('谁是姐|谁是妹|[的谁]姐|[的谁]妹|什么关系|是姐妹|哪个是姐',text))):
        return '古明地觉是姐姐，古明地恋是妹妹。'
    if re.search(r'古明地恋|恋恋|你', text) and re.search('读心|看穿我的心|读懂我的心', text):
        if not re.search('古明地觉|觉姐姐', text):
            return '恋恋闭上第三只眼以后，已经不能像从前那样读心啦。操纵无意识和读出心思是两回事。'
    if re.search('古明地恋|恋恋', text) and re.search('初登场|首次登场|第一次登场', text) and not re.search('哪年|几岁|台词|时间|什么时候',text):
        return '古明地恋最早在《东方地灵殿》登场，是 Extra 关的 Boss。'
    return ''


def direct_answer(question, *, private=False):
    """Resolve narrowly identified questions before spending a generation."""
    q = _plain(question).strip('，,。!~')
    if not q or len(q) > 180 or _DISCUSS.search(q) or _QUOTED.search(q):
        return ''
    if re.fullmatch(r'(?:恋恋[,!]?)?(?:你|机器人)?(?:到底|都)?(?:会什么|会干什么|能做什么|能干什么|能干啥|有什么功能|有哪些功能|支持哪些功能|功能列表)[呀呢啊吗?]*', q):
        return '我能聊天、看图，在视频评论区应邀看视频、接着答问题。私信发“功能菜单”可以看看表情、猜谜、问候、故事、提醒和推荐怎么玩。'
    if _REMINDER_QUERY.search(q):
        return REMINDER
    if re.search(r'早安|晚安|问候', q) and re.search(r'工作日|周末|免打扰|暂停\d+天|[一二三四五六七八九十\d]+点|\d:\d\d', q) and re.search('帮我|改|换到|只在|能不能|以后|每天|设置|可不可以', q):
        return '这条没改设置。请私信发“问候设置”查看时间、工作日和免打扰选项。'
    if _WEATHER_QUERY.search(q) and not re.search('为什么|为啥|我查|我看|预报说|预报显示',q) and re.search(
            r'帮.{0,2}查|请查|告诉我|天气预报$|天气$|怎么样|如何|几度|会不会|不冷|多少|[吗么呢?]|要不要', q):
        return WEATHER
    if re.search(r'多少|几(?:个|条|次|天|年|回|张)|多久|第几|多长时间|统计|次数', q):
        if (re.search(_SHARED + r'|你给我|我给你|你陪我|和你|跟你|你一共|你总共', q) and re.search(_STATS_TOPIC, q)
                or re.search('互动次数|相识天数|共同看过|一起看过|聊天次数|我的互动记录', q)):
            return STATS
    if re.search(_SHARED + r'|跟你|跟我|和你|和我', q) and re.search(_OUTING, q) and re.search('记得|上次|之前|那天|我们去过|昨天|前天|去年|曾经', q):
        return MEMORY
    if re.search(r'(?:第一次认识|第一次见你|第一次聊天|初次见面).{0,6}(?:哪天|何时|哪一天|什么时候)',q):
        return STATS
    if private and (needs_video(q) or re.search(
            r'(?:你|恋恋|帮我|请)(?:能|会|可以|能不能)?(?:帮我)?(?:看|打开|解析|下载|搜[索一]?).{0,6}(?:视频|BV|b23\.tv)', q, re.I)):
        return VIDEO
    if private and re.search(r'(?:推荐|发|给).{0,14}视频.{0,6}(?:链接|地址)|(?:帮我|来|求).{0,6}视频推荐',q):
        return LINK
    if re.fullmatch(r'(?:请问|恋恋,?|你知道)?(?:今天|现在)(?:是)?(?:几月几[号日]|星期几|周几|几号|哪一天|几点了?|几时)[呀呢啊?]*', q):
        now = datetime.now(timezone(timedelta(hours=8)))
        if '几点' in q or '几时' in q:
            return '现在是北京时间' + now.strftime('%H:%M') + '。'
        return f'按北京时间，今天是{now.month}月{now.day}日，星期{"一二三四五六日"[now.weekday()]}。'
    if not re.search('视频|画面|这张图|台词|配音', q) and re.search('谁|为什么|怎么|吗|么|哪|什么|为啥|[?]|是不是|明明|能不能|既然|真能', q):
        return _lore(q)
    return ''


def unverified_claim(reply, *, question='', user_history=()):
    """Return a safe alternative for a concrete unsupported claim, else empty."""
    text = _plain(reply)
    if _LINK.search(text):
        return LINK
    if re.search(r'(?:古明地恋|恋恋|我)(?:现在|仍然|依然|还|当然|一直|本来|就|又|是|也)*(?:能|可以|会)(?:直接|正常|随时)?读心', text):
        return '恋恋读不到你的心思，想说的事情要亲口告诉我呀。'
    if re.search(r'古明地觉是(?:古明地恋|恋恋|我)的?妹妹|古明地恋是(?:古明地觉|觉|觉姐姐)的?姐姐', text):
        return '古明地觉是姐姐，古明地恋是妹妹。'
    prompt = _plain(question)
    if re.search(_OUTING,prompt) and re.search('当然记得|记得呀|怎么会忘|记忆犹新',text) and not _FICTION.search(prompt):
        return MEMORY
    if re.search(r'(?:我|恋恋)(?:刚刚|刚才|已经|刚|都|确实)*(?:看完|完整看过|看过了|下载了|打开了).{0,12}(?:视频|链接|整部|整段)',text):
        return VIDEO
    if re.search(r'(?:已经|帮你|给你|都)(?:设好|定好|安排好|办好|弄好|搞定)(?:了|啦)',text):
        return REMINDER if re.search('闹钟|叫醒|提醒',prompt) else ACTION
    for clause in re.split(r'[。!?；;\n]', _QUOTED.sub('', text)):
        if not clause:
            continue
        if re.search(r'怎么(?:设置|设|定)闹钟|如何(?:设置|设|定)闹钟', clause) and not re.search('帮你|替你|为你', clause):
            continue
        if _ALARM_CLAIM.search(clause):
            return REMINDER
        if _SOCIAL_CLAIM.search(clause):
            return ACTION
        if _ACTION_CLAIM.search(clause):
            return ACTION if re.search('赞|投币|收藏|转告|转发|关注|评论|查到|作者|管理员',clause) else SETTINGS
        if _STATS_CLAIM.search(clause):
            return STATS
        if _FICTION.search(clause) or _UNCERTAIN.search(clause):
            continue
        recall = re.search(r'(?:你(?:上次|之前|以前|昨天|前天)|(?:上次|之前|以前|昨天|前天)你)(?:跟我|和我|对我)?(?:说过|说|告诉过我|提过)[,过你]*([^,]{2,50})',clause)
        if recall and not _supported_recall(recall[1], user_history):
            return RECALL
        if re.search(r'你(?:的)?生日(?:是|在)(?:公历|农历|阳历|阴历)?[一二三四五六七八九十\d]+月', clause):
            return '生日要以你确认过的记录为准，私信发“查看生日”就能核对啦。'
        if _WEATHER_CLAIM.search(clause) and not re.search('你说|你提到|你那边下雨了呀|记得带|要是|的话|担心|怕',clause):
            return WEATHER
        if re.search(_SHARED + r'|我和你|我陪你|跟你', clause) and re.search(_OUTING, clause) and re.search('记得|上次|那天|昨天|去年|前天|曾经|去过|一起去了|见过面',clause):
            return MEMORY
        if (re.search(r'(?:官设|原作|官方).{0,12}(?:明确|证实|认证|规定|确实|实锤|就是|确认|写明|说过|提到)', clause)
                or re.search(r'(?:同人|二设|二创|帽子先生).{0,18}(?:属于|就是|是)(?:官方|原作|官设)',clause)):
            return LORE
    if question and re.search('官设|原作|二创|二设|官方设定', question) and re.search(
            r'^(?:当然|没错|对的|是的|确实)|(?:是|属于|出自)(?:原作|官设|官方设定)|(?:姐姐|妹妹|式神|女儿|师父|恋人)',text) and not _UNCERTAIN.search(text):
        return LORE
    return ''
