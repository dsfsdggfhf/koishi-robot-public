"""One account and one durable outbox for chat and scheduled greetings."""
import asyncio
from datetime import datetime,timedelta
import hashlib
import json
import logging
import mimetypes
from pathlib import Path
import random
import re
import time
import httpx
from zoneinfo import ZoneInfo

from bilibili_api import Credential,request_settings,session,user
from bilibili_api.utils.picture import Picture
from bili_social_bot.image_intent_helper import asks_about_previous_image, immediate_previous_user_image, immediate_previous_user_text
from bili_social_bot.reply_style import intent, clock_context, tone
from bili_social_bot.safety import validate_message
from .ai import RelayAI
from .calendar import Calendar
from .store import Store
from . import audience,birthdays,preferences,consent
from . import dialogue, features, panel, personal, play, watched
from .consent import optout_command
from .conversation import SHORT, auto_notice, expired_greeting
from .dm_images import image_data_url, message_url
from .role_gallery import IDENTIFY, RoleGallery
from .desktop_roles import DesktopRoles

LOG=logging.getLogger('koishi.cloud')
TZ=ZoneInfo('Asia/Shanghai')
IMAGE_FALLBACK='这张图我暂时没看清，方便的话可以再发一张，或者告诉我你想问哪里呀～'
PROACTIVE_KINDS={'morning','nightly','event','birthday','birthday_card','announcement','greeting_notice','reminder'}
ANNOUNCEMENT_LINK=re.compile(r'https://b23\.tv/[a-zA-Z0-9]{1,32}')


def _image_question(text):
    # Upload and question may arrive in either order. Keep the same adjacency checks.
    return asks_about_previous_image(text) or bool(IDENTIFY.fullmatch(str(text or '').strip()))


def validate_text(text):
    if not isinstance(text,str) or not text.strip():return False
    return len(text.encode('utf-8'))<=900 and len(json.dumps({'content':text}).encode('utf-8'))<=1900


def validate_announcement_text(body,link,forbidden_words):
    # Only an exact Bilibili short link from the operator's manifest is exempt.
    if (not isinstance(link,str) or not ANNOUNCEMENT_LINK.fullmatch(link)
            or not validate_text(body) or re.findall(r'(?i)https?://[^\s]+',body)!=[link]
            or body.count(link)!=1):return False
    ok,_,_=validate_message(body.replace(link,''),forbidden_words,marker='',require_marker=False)
    return ok


def risk_error(exc):
    code=str(getattr(exc,'code',''))
    text=str(exc).lower()
    return code in {'403','412','429','-101','-111','-509','-352','21026','21016'} or bool(re.search(r'(?<!\d)(?:HTTP\s*)?(?:403|412|429|-101|-111|-509|-352|21026|21016)(?!\d)',text,re.I)) or any(x in text for x in (
        'captcha','risk control','rate limit','too many requests','验证码','风控','过于频繁','操作频繁'))


def stamp(day,hour):
    return datetime.combine(day,datetime.min.time(),tzinfo=TZ).timestamp()+hour*3600


def poll_delay(config, last_inbound, now, failures=0, paused_until=0):
    # The session list is cheap. History reads stay serialized and marker-driven.
    base=max(90,int(config.get('poll_seconds',90)))
    if failures:
        wait=max(base,min(600,90*2**min(3,failures-1)))
    elif base>90 or config.get('adaptive_polling',True) is False:
        wait=base
    else:
        age=now-last_inbound if last_inbound else float('inf')
        wait=30 if 0<=age<300 else 45 if 0<=age<900 else 60
    return max(wait,paused_until-now)


class Service:
    def __init__(self,config_path):
        self.config_path=Path(config_path).resolve()
        self.cfg=json.loads(self.config_path.read_text(encoding='utf-8-sig'))
        if float(self.cfg.get('listen_since',0))<=0:raise ValueError('explicit_chat_cutover_time_required')
        datetime.fromisoformat(self.cfg['scheduled_start_date'])
        if len(self.cfg.get('providers',[]))!=2:raise ValueError('exactly_two_chat_providers_required')
        self.private=self.config_path.parent
        self.secrets=json.loads((self.private/'secrets.json').read_text(encoding='utf-8-sig'))
        self.store=Store(self.private/'state.sqlite3')
        self.store.import_seed(json.loads((self.private/'seed.json').read_text(encoding='utf-8-sig')))
        self.assets=Path(self.cfg['assets_dir'])
        self.sticker_library=features.library(self.cfg['stickers_dir'],self.private)
        self.watched={}
        watched.refresh(self)
        def pool(name):return json.loads((self.assets/name).read_text(encoding='utf-8-sig'))
        self.pools={'morning':pool('_morning_full_pool.json')['items'],'nightly':pool('_night_final_pool_93.json')['items']}
        self.calendar=Calendar(pool('holiday_manifest.json'),pool('_holiday_pool.json'),pool('_solar_term_pool.json'))
        self.birthday_stories=[]
        if self.cfg.get('birthdays',{}).get('enabled'):
            self.birthday_stories=birthdays.stories_from_markdown(Path(self.cfg['birthdays']['stories_file']).read_text(encoding='utf-8-sig'))
            if not self.birthday_stories:raise ValueError('birthday_stories_missing')
        self.ai=RelayAI(self.cfg,self.secrets,self.store)
        self.ai.role_gallery=RoleGallery.load(self.private/"role_gallery.json")
        self.ai.desktop_roles=DesktopRoles.load(self.private)
        cookies=self.secrets['bilibili_cookies']
        self.me=str(cookies.get('DedeUserID') or cookies.get('dedeuserid'))
        self.credential=Credential(sessdata=cookies.get('SESSDATA') or cookies.get('sessdata'),
            bili_jct=cookies.get('bili_jct'),dedeuserid=self.me,buvid3=cookies.get('buvid3'),buvid4=cookies.get('buvid4'))
        request_settings.set_wbi_retry_times(1)
        self.api_lock=asyncio.Lock();self.last_read=0
        self._draft_tasks={}

    def log(self,event,**counts):
        # No raw messages, recipients, URLs, API bodies, or credentials in journalctl.
        LOG.info('%s %s',event,json.dumps(counts,ensure_ascii=False))

    def pause(self,rejected_job=None):
        now=time.time();prior=self.store.get('risk_state',{})
        strikes=min(5,prior.get('strikes',0)+1) if now-prior.get('at',0)<86400 else 1
        until=max(now+min(7200,600*2**(strikes-1)),self.store.get('pause_until',0))
        self.store.set('pause_until',until)
        self.store.set('risk_state',{'at':now,'strikes':strikes})
        if rejected_job is not None:
            self.store.update_job(rejected_job,status='queued',available=until)
        self.store.defer_dm_expiry(now,until)
        self.log('platform_pause',seconds=int(until-now))

    async def read_api(self,fn):
        async with self.api_lock:
            await asyncio.sleep(max(0,1.5-(time.monotonic()-self.last_read)))
            if self.store.get('pause_until',0)>time.time():
                raise RuntimeError('platform_cooldown_active')
            try:return await asyncio.wait_for(fn(),35)
            except Exception as exc:
                self.store.set('platform_last_error',{'at':time.time(),'type':type(exc).__name__,
                    'code':getattr(exc,'code',None),'http':getattr(getattr(exc,'response',None),'status_code',None)})
                if risk_error(exc):self.pause()
                raise
            finally:self.last_read=time.monotonic()

    async def upload_picture(self,path):
        # Preserve the existing bot's raw multipart workaround; SDK 17.4.2 has
        # a known BiliAPIFile.read incompatibility in Picture.upload.
        if self.send_held():raise RuntimeError('outbound_send_hold_active')
        path=Path(path)
        if path.stat().st_size>4*1024*1024:raise ValueError('sticker_file_too_large')
        cookies=self.secrets['bilibili_cookies']
        async with httpx.AsyncClient(timeout=45,trust_env=False,
                headers={'User-Agent':'Mozilla/5.0','Referer':'https://www.bilibili.com/'}) as client:
            response=await client.post('https://api.bilibili.com/x/dynamic/feed/draw/upload_bfs',
                data={'biz':'draw','category':'daily','csrf':cookies['bili_jct']},
                files={'file_up':(path.name,path.read_bytes(),mimetypes.guess_type(path.name)[0] or 'image/jpeg')},cookies=cookies)
        response.raise_for_status()
        result=response.json()
        if int(result.get('code') or 0):
            error=RuntimeError('sticker_upload_rejected');error.code=result['code'];raise error
        data=result.get('data') or {};url=data.get('image_url') or data.get('url')
        if not url:raise ValueError('sticker_upload_missing_url')
        return Picture(url=url,width=int(data.get('image_width') or 0),height=int(data.get('image_height') or 0),
            size=float(data.get('img_size') or data.get('size') or 0),imageType=path.suffix.lstrip('.'))

    def allowed(self,uid,kind):
        if not panel.permits(self.store,kind):return False
        flags=self.store.user(uid)['flags']
        if flags.get('hard_blocked'):return False
        if kind in PROACTIVE_KINDS and flags.get('no_proactive'):return False
        if kind=='sticker' and flags.get('no_stickers'):return False
        if kind=='reminder' and not flags.get('greeting_member'):return False
        if kind in ('birthday','birthday_card'):
            if flags.get('no_birthday'):return False
            row=self.store.db.execute('SELECT enabled FROM birthdays WHERE uid=?',(str(uid),)).fetchone()
            if not row or not row[0]:return False
        if kind in ('morning','nightly','event'):
            if not flags.get('greeting_member'):return False
            if not audience.greeting_ready(self.store,flags):return False
            if kind=='morning' and flags.get('no_morning'):return False
            if kind=='nightly' and flags.get('no_nightly'):return False
            if kind=='event' and flags.get('no_events'):return False
        if kind=='greeting_notice':
            if not flags.get('greeting_member'):return False
            if flags.get('no_morning') and flags.get('no_nightly'):return False
        return True

    def inbox_fresh(self,now,uid=None):
        authenticated=self.store.get('authentication_verified_at',0)
        if not authenticated:return True  # Unit-test instances do not authenticate.
        polled=self.store.get('last_poll_ok',0)
        if uid is not None:polled=min(polled,self.store.get('last_poll_uid:'+str(uid),0))
        return polled>=max(authenticated,self.store.get('pause_until',0)) and now-polled<=max(120,self.cfg.get('poll_seconds',45)*3)

    def send_held(self,kind=None):
        return (self.store.get('restore_send_hold',False) or self.store.get('emergency_send_hold',False)
                or (kind in PROACTIVE_KINDS and self.store.get('scheduled_paused',False)))

    def ready_for_dispatch(self,job,now):
        current=self.store.job(job['id'])
        if not current or current['status']!='queued':return False
        if current['expires']<=now:
            self.store.update_job(job['id'],status='expired');return False
        if job['kind']=='dm':
            payload=json.loads(current['payload'])
            if (not payload.get('consent') and (panel.disabled(self.store,panel.DM)
                    or (payload.get('image_url') and panel.disabled(self.store,panel.VISION)))):
                self.store.update_job(job['id'],status='blocked');return False
            if expired_greeting(payload,now,self.store.latest_inbound_seq(job['uid'])):
                payload['stale_greeting']=True
                self.store.update_job(job['id'],status='expired',payload=json.dumps(payload,ensure_ascii=False))
                return False
        if not self.allowed(job['uid'],job['kind']):
            self.store.update_job(job['id'],status='blocked');return False
        if (job['kind']=='birthday' and ':part' in job['id']
                and panel.disabled(self.store,'birthday_story_greeting')):
            self.store.update_job(job['id'],status='blocked');return False
        if job['kind'] in PROACTIVE_KINDS:
            target=personal.due(self.store,job['uid'],job['kind'],datetime.fromtimestamp(now,TZ))
            if target is None:
                if job['kind']=='greeting_notice':
                    until=self.store.get('hours:'+str(job['uid']),{}).get('mute',now)
                    self.store.update_job(job['id'],available=until,expires=max(current['expires'],until+7*86400))
                    return False
                self.store.update_job(job['id'],status='blocked');return False
            if target>now or current['available']>now:
                self.store.update_job(job['id'],available=max(target,current['available']));return False
        if (self.send_held(job['kind']) or self.store.get('pause_until',0)>now
                or not self.inbox_fresh(now,job['uid'])):
            self.store.update_job(job['id'],available=max(current['available'],now+15));return False
        return True

    def maintain_private_data(self,now=None):
        now=time.time() if now is None else now
        day=datetime.fromtimestamp(now,TZ).date().isoformat()
        if self.store.get('last_backup_day')!=day and not self.cfg.get('encrypted_backup',{}).get('enabled'):
            self.store.backup(self.private/'backups'/('state_'+day+'.sqlite3'))
            self.store.set('last_backup_day',day)
        retention=float(self.cfg.get('message_body_retention_days',0) or 0)
        if retention>0 and self.store.get('last_body_retention_day')!=day:
            self.store.expire_message_bodies(now-retention*86400)
            self.store.set('last_body_retention_day',day)

    def greeting_template(self,kind,uid,day):
        pool=self.pools[kind]
        # Deterministic daily choice survives crashes without changing the payload.
        ordinal=datetime.fromisoformat(day).toordinal()
        offset=int(hashlib.sha256(str(uid).encode()).hexdigest()[:8],16)
        pref=preferences.context(self.store,uid)
        if kind in SHORT and pref.get('问候篇幅')=='简短':
            return SHORT[kind][(ordinal+offset)%len(SHORT[kind])]
        return dialogue.select_greeting(pool,pref.get('问候风格'),ordinal+offset,SHORT.get(kind,()))

    def greeting(self,kind,uid,day):
        return self.greeting_template(kind,uid,day).format(nickname=self.nickname(uid))

    def nickname(self,uid):
        preferred=preferences.context(self.store,uid).get('称呼','')
        if not 0<len(preferred)<=16 or any(ord(c)<32 for c in preferred):preferred=''
        name=preferred or self.store.user(uid)['name'] or '朋友'
        return re.sub(r'[\r\n\x00-\x1f]','',name)[:24]

    def refresh_nickname(self,job):
        """Only re-render canonical queued templates whose existing text matches."""
        if job['status']!='queued':return job['body']
        kind,uid,day=job['kind'],job['uid'],job['day']
        payload=json.loads(job['payload']);template=None
        if kind in ('morning','nightly') and job['id']==f'{kind}:{day}:{uid}':
            try:template=payload.get('nickname_template') or self.greeting_template(kind,uid,day)
            except ValueError:return job['body']
        elif kind=='event' and job['id']==f'event:{day}:{uid}':
            template=payload.get('nickname_template') or self.calendar.template(payload.get('event_id'))
        elif kind=='birthday' and job['id']==f"birthday:{payload.get('birthday_year')}:{uid}:opener":
            template=payload.get('nickname_template') or birthdays.OPENER
        if not isinstance(template,str):return job['body']
        try:
            pattern=re.escape(template.format(nickname='\x00'))
            pattern=pattern.replace(re.escape('\x00'),r'(?P<nickname>[^\r\n\x00-\x1f]{0,24})',1)
            pattern=pattern.replace(re.escape('\x00'),r'(?P=nickname)')
            if not re.fullmatch(pattern,job['body']):return job['body']
            if kind in SHORT and getattr(self,'pools',{}).get(kind):
                default=self.greeting_template(kind,uid,day)
                # Respect an already queued canonical template across pool edits.
                if (template in SHORT[kind] or default in SHORT[kind]
                        or payload.get('greeting_style')!=preferences.context(self.store,uid).get('问候风格')):
                    payload['greeting_style']=preferences.context(self.store,uid).get('问候风格')
                    template=default
            if kind=='birthday' and template==birthdays.OPENER and (
                    panel.disabled(self.store,'birthday_story_greeting') or panel.disabled(self.store,'birthday_card')):
                template='{nickname}，生日快乐！愿新的一岁里，有好多值得你期待的小事。'
            body=template.format(nickname=self.nickname(uid))
        except (KeyError,ValueError,IndexError):return job['body']
        if body!=job['body'] or payload.get('greeting_style')!=json.loads(job['payload']).get('greeting_style'):
            payload['nickname_template']=template
            self.store.update_job(job['id'],body=body,payload=json.dumps(payload,ensure_ascii=False))
        return body

    def schedule(self,now=None):
        now=now or datetime.now(TZ)
        day=now.date();key=day.isoformat();ts=now.timestamp()
        if key<self.cfg['scheduled_start_date'] or self.store.get('scheduled_paused',False) or self.send_held():return
        birthdays.schedule(self,now)
        for kind in ('morning','nightly'):
            options=self.cfg[kind]
            if not options['start_hour']<=now.hour<options['end_hour']:continue
            if not self.store.campaign(kind,key):
                entries=[]
                for row in self.store.db.execute('SELECT uid FROM users ORDER BY uid'):
                    uid=row[0]
                    if not self.allowed(uid,kind):continue
                    available=personal.due(self.store,uid,kind,now)
                    if available is None:continue
                    template=self.greeting_template(kind,uid,key)
                    body=template.format(nickname=self.nickname(uid))
                    if not validate_text(body):continue
                    entries.append(dict(key=f'{kind}:{key}:{uid}',uid=uid,kind=kind,day=key,
                        body=body,payload={'nickname_template':template,
                            'greeting_style':preferences.context(self.store,uid).get('问候风格')},priority=8,
                        available=max(ts,available),expires=stamp(day,options['end_hour'])))
                self.store.create_campaign(kind,key,entries)
                self.log('campaign_created',kind=kind,count=len(entries))
            self.store.finish_campaign(kind,key,ts)
        morning=self.store.campaign('morning',key)
        if not morning or morning['done_at'] is None:return
        if ts<morning['done_at']+180 or now.hour>=self.cfg.get('event_end_hour',14):return
        if self.store.campaign('event',key):return
        entries=[]
        for uid in self.store.sent_users('morning',key):
            if not self.allowed(uid,'event'):continue
            selection=self.calendar.choose(day,self.store.user(uid)['flags'])
            if not selection:continue
            event_id,template=selection
            body=template.format(nickname=self.nickname(uid))
            if not validate_text(body):continue
            entries.append(dict(key=f'event:{key}:{uid}',uid=uid,kind='event',day=key,
                payload={'event_id':event_id,'nickname_template':template},body=body,priority=9,available=morning['done_at']+180,
                expires=stamp(day,self.cfg.get('event_end_hour',14))))
        self.store.create_campaign('event',key,entries)
        self.log('event_campaign_created',count=len(entries),delay_seconds=180)

    async def poll(self):
        if self.store.get('pause_until',0)>time.time():return
        sessions=await self.read_api(lambda:session.get_sessions(self.credential,session_type=1))
        rows=list(sessions.get('session_list') or [])
        # Always inspect recent sessions and rotate the rest, including quiet old contacts.
        cursor=int(self.store.get('session_cursor',0))
        tail=rows[4:];rotating=[tail[(cursor+i)%len(tail)] for i in range(min(4,len(tail)))] if tail else []
        lo,hi=self.cfg.get('send_gap_seconds',[10,20])
        mean_gap=(max(10,lo)+max(20,hi))/2
        prefetch=min(12,max(4,int(max(90,self.cfg.get('poll_seconds',90))/mean_gap)+2))
        pending=self.store.pending_recipients(time.time(),limit=prefetch)
        by_uid={str(row.get('talker_id')):row for row in rows if str(row.get('session_type',1))=='1'}
        # Use the four recent slots for actual new incoming sessions first.
        # Our own greetings otherwise push the most recent question off screen.
        fresh=[]
        for uid,row in by_uid.items():
            last=row.get('last_msg') or {}
            marker=str(last.get('msg_key') or last.get('msg_seqno') or row.get('session_ts') or '')
            if (str(last.get('sender_uid'))==uid and marker and self.allowed(uid,'dm')
                    and marker!=self.store.get('session_mark:'+uid)):
                fresh.append(row)
        recent=(fresh+[r for r in rows[:4] if r not in fresh])[:4]
        rows=recent+[by_uid.get(uid,{'talker_id':uid}) for uid in pending]+rotating
        if rotating and time.time()-self.store.get('last_rotation',0)<90:
            rows=rows[:-len(rotating)]
        elif rotating:
            self.store.set('session_cursor',cursor+4)
            self.store.set('last_rotation',time.time())
        seen=set()
        for row in rows:
            uid=str(row.get('talker_id') or '')
            if uid in seen:continue
            seen.add(uid)
            if not uid.isdigit() or int(uid)<=0 or str(row.get('session_type',1))!='1' or uid in {self.me,'844424930131966'} or not self.allowed(uid,'dm'):continue
            last=row.get('last_msg') or {}
            mark=str(last.get('msg_key') or last.get('msg_seqno') or row.get('session_ts') or '')
            if mark and self.store.get('session_mark:'+uid)==mark:
                self.store.set('last_poll_uid:'+uid,time.time());continue
            result=await self.read_api(lambda:session.fetch_session_msgs(int(uid),self.credential,begin_seqno=0))
            messages=sorted(result.get('messages') or [],key=lambda m:int(m.get('msg_seqno') or 0))
            # Record current history locally; only post-cutover inbound messages become jobs.
            for message in messages:
                # Platform/system/withdrawal events are not user conversation turns.
                if str(message.get('msg_type')) not in {'1','2'}:continue
                if str(message.get('sender_uid')) not in {uid,self.me}:continue
                if auto_notice(message) or not self.allowed(uid,'dm'):continue
                text=self.store.add_message(uid,message)
                if str(message.get('sender_uid'))!=uid:continue
                received=float(message.get('timestamp') or 0)
                if received<self.cfg['listen_since']:continue
                new_image_flow=received>=self.cfg.get('dm_images_since',0)
                if not new_image_flow and str(message.get('msg_type'))=='2':continue
                identity=str(message.get('msg_key') or message.get('msg_seqno'))
                key=f'dm:{uid}:{identity}'
                if self.store.job(key):continue
                now=time.time()
                if 0<=now-received<=300:
                    self.store.set('recent_inbound',max(received,self.store.get('recent_inbound',0)))
                if re.fullmatch(r'(?:这条|这次)?(?:不必|不用|不要|别)回(?:复)?(?:这条|了)?[啦哦哈。！!～~]*',text.strip()):
                    # One-turn request for silence, distinct from permanent opt-out.
                    self.store.enqueue(key,uid,'dm',datetime.now(TZ).date().isoformat(),expires=time.time())
                    self.store.update_job(key,status='blocked')
                    continue
                command=optout_command(text) if str(message.get('msg_type'))=='1' else None
                if not command and panel.disabled(self.store,panel.DM):
                    # Keep polling for opt-outs and never replay messages sent while paused.
                    self.store.enqueue(key,uid,'dm',datetime.now(TZ).date().isoformat(),expires=time.time())
                    self.store.update_job(key,status='blocked')
                    continue
                body=''
                if command:
                    body=consent.save(self,uid,command,int(message.get('msg_seqno') or received))
                    if not body:
                        self.store.enqueue(key,uid,'dm',datetime.now(TZ).date().isoformat())
                        self.store.update_job(key,status='blocked')
                        continue
                    if command=='all_on':audience.request_notice_retry(self.store,uid)
                elif str(message.get('msg_type'))=='1':
                    body=preferences.command(text,self.store,uid) or birthdays.command(text,self.store,uid) or ''
                    if not body and features.handle(self,uid,text,key,int(message.get('msg_seqno') or 0),
                                                    received,time.time()):
                        continue
                managed=bool(body) and not command
                payload={'seq':int(message.get('msg_seqno') or 0),'incoming':text,'received':received,
                         'consent':command,'no_sticker':managed or bool(command)}
                if not command and not body:
                    if new_image_flow and str(message.get('msg_type'))=='2' and not text.strip():
                        previous=immediate_previous_user_text(messages,message,uid)
                        if _image_question(previous):
                            preceding=next((r for r in reversed(messages)
                                if int(r.get('msg_seqno') or 0)<payload['seq'] and str(r.get('sender_uid'))==uid),None)
                            prior=self.store.job('dm:'+uid+':'+str(preceding.get('msg_key') or preceding.get('msg_seqno'))) if preceding else None
                            if (prior and prior['status']=='queued' and not prior['attempts'] and not prior['body']
                                    and not json.loads(prior['payload']).get('image_url')
                                    and not json.loads(prior['payload']).get('merged_ids')):
                                text=previous
                                payload.update(incoming=text)
                                payload['merged_ids']=[prior['id']]
                    if new_image_flow and _image_question(text):
                        image=message if str(message.get('msg_type'))=='2' else immediate_previous_user_image(messages,message,uid)
                        url=message_url(image)
                        if url:
                            payload.update(image_url=url,no_sticker=True)
                            if image is not message:
                                prior=self.store.job('dm:'+uid+':'+str(image.get('msg_key') or image.get('msg_seqno')))
                                if prior and prior['status']=='queued' and json.loads(prior['payload']).get('reaction'):
                                    payload['merged_ids']=[prior['id']]
                        elif image:
                            body=IMAGE_FALLBACK
                            payload['no_sticker']=True
                    if not body and not payload.get('image_url') and str(message.get('msg_type'))=='2':
                        context=text.strip() or self.store.reaction_context(uid,payload['seq'],received)
                        body,mood=dialogue.reaction(context,payload['seq'],getattr(self,'sticker_library',{}))
                        payload.update(reaction=True,no_sticker=True,sticker_mood=mood,reply_kind='reaction')
                    elif not body and not text.strip():
                        body='我收到啦～这条消息暂时读不了，可以用文字告诉恋恋想聊什么呀。'
                payload['mergeable']=bool(str(message.get('msg_type'))=='1' and text.strip()
                    and len(text)<=400 and not body and not command and not payload.get('image_url'))
                now=time.time()
                expires=min(now,received)+7200
                if expired_greeting(payload,now):
                    expires=now
                    payload['stale_greeting']=True
                self.store.enqueue_turn(key,uid,datetime.now(TZ).date().isoformat(),payload,body,expires,now)
            if self.store.confirm_echoes(uid,self.me,time.time()):
                self.log('outbound_confirmed_by_echo',kind='dm')
            if mark:self.store.set('session_mark:'+uid,mark)
            self.store.set('last_poll_uid:'+uid,time.time())
        self.store.set('last_poll_ok',time.time())

    async def _generate_dm(self,job):
        uid=job['uid'];payload=json.loads(job['payload'])
        current=self.store.job(job['id'])
        if not current or current['status']!='generating':return
        if panel.disabled(self.store,panel.DM) or (payload.get('image_url') and panel.disabled(self.store,panel.VISION)):
            self.store.update_job(job['id'],status='blocked');return
        if current['expires']<=time.time():
            self.store.update_job(job['id'],status='expired');return
        if not self.allowed(uid,'dm'):
            self.store.update_job(job['id'],status='blocked');return
        if self.send_held() or self.store.get('pause_until',0)>time.time() or not self.inbox_fresh(time.time(),uid):
            self.store.update_job(job['id'],status='queued',available=time.time()+15);return
        try:
            history=[m for m in self.store.context(uid,payload['seq'],self.me)
                     if not features.private_receipt(m) and not dialogue.private_turn(m)]
            revision=self.store.get('preference_revision:'+uid,0)
            inbound_seq=self.store.latest_inbound_seq(uid)
            flags=dict(self.store.user(uid)['flags'],saved_preferences=preferences.context(self.store,uid))
            flags['clock_context']=clock_context(payload.get('received'))
            if payload.get('merged_texts') and not payload.get('image_url'):
                # Keep message order and boundaries. Classify the full turn, not just a trailing sticker.
                flags['turn_text']=payload['incoming']
            history=history or [{'role':'user','content':payload['incoming']}]
            if payload.get('image_url'):
                body,provider=IMAGE_FALLBACK,None
                if self.cfg.get('vision_provider') and not job['attempts']:
                    # Keep the claim across a cancellation or restart before the paid call.
                    self.store.update_job(job['id'],attempts=1)
                    try:
                        image=await asyncio.wait_for(image_data_url(payload['image_url']),15)
                        if (self.allowed(uid,'dm') and not self.send_held()
                                and not panel.disabled(self.store,panel.VISION) and not panel.disabled(self.store,panel.DM)
                                and self.store.get('pause_until',0)<=time.time()):
                            history[-1]={'role':'user','content':[
                                {'type':'text','text':payload['incoming'][:400]},
                                {'type':'image_url','image_url':{'url':image}}]}
                            body,provider=await self.ai.reply(uid,history,flags,vision=True)
                    except Exception as exc:
                        self.log('dm_vision_unavailable',category=type(exc).__name__)
            else:
                body,provider=await self.ai.reply(uid,history,flags)
            current=self.store.job(job['id'])
            if not current or current['status']!='generating':return
            if current['expires']<=time.time():
                self.store.update_job(job['id'],status='expired');return
            if not self.allowed(uid,'dm'):
                self.store.update_job(job['id'],status='blocked');return
            if (self.store.get('preference_revision:'+uid,0)!=revision
                    or self.store.latest_inbound_seq(uid)>inbound_seq):
                self.store.update_job(job['id'],status='queued',body='',provider=None);return
            incoming=payload.get('incoming','')
            if (intent(incoming)!='normal' or tone(incoming) in ('upset','sad','serious')
                    or dialogue.sensitive_context(incoming)):
                payload['no_sticker']=True
            payload['reply_kind']=('vision' if payload.get('image_url') else intent(incoming))
            payload['draft_inbox_seq']=inbound_seq
            payload['draft_preference_revision']=revision
            self.store.update_job(job['id'],body=body,provider=provider,status='queued',payload=json.dumps(payload,ensure_ascii=False))
        except Exception:
            current=self.store.job(job['id'])
            if not current or current['status']!='generating':return
            attempts=current['attempts']+1
            self.store.update_job(job['id'],status='failed' if attempts>=3 else 'queued',attempts=attempts,available=time.time()+180)
            self.log('chat_generation_unavailable',attempt=attempts)

    async def _generate_background(self,job):
        try:
            await self._generate_dm(job)
        except Exception as exc:
            self.log('draft_worker_error',category=type(exc).__name__)
        finally:
            self._draft_tasks.pop(job['uid'],None)

    async def send_one(self,*,background_generation=False):
        now=time.time()
        if self.send_held():return
        if self.store.get('pause_until',0)>now:return
        if self.store.get('outbound_after',0)>now:return
        day=datetime.fromtimestamp(now,TZ).date().isoformat()
        cap=max(1,int(self.cfg.get('daily_outbound_attempt_limit',1800)))
        usage=self.store.get('outbound_day_attempts',{})
        if usage.get('day')==day and int(usage.get('count',0))>=cap:return
        if not self.inbox_fresh(now):return
        tasks={uid:task for uid,task in getattr(self,'_draft_tasks',{}).items() if not task.done()}
        self._draft_tasks=tasks
        job=self.store.next_job(now,generation_slots=not background_generation or len(tasks)<2,
                                generating_uids=tuple(tasks))
        if not job:return
        uid=job['uid'];kind=job['kind'];payload=json.loads(job['payload'])
        if self.send_held(kind):
            self.store.update_job(job['id'],available=now+15);return
        if not self.allowed(uid,kind):
            self.store.update_job(job['id'],status='blocked');return
        parent_id=payload.get('parent')
        if parent_id and kind in ('birthday','birthday_card'):
            parent=self.store.job(parent_id)
            if not parent or parent['status'] in ('blocked','unknown','failed','expired'):
                self.store.update_job(job['id'],status='blocked');return
            if parent['status']!='sent':
                self.store.update_job(job['id'],available=now+20);return
        if kind in PROACTIVE_KINDS:
            # Do not spend a relation read before this recipient's inbox is fresh.
            if not self.ready_for_dispatch(job,now):return
            try:
                relation=await self.read_api(lambda:user.User(int(uid),credential=self.credential).get_relation())
                rel=(relation.get('relation') or {}).get('attribute',0)
                back=(relation.get('be_relation') or {}).get('attribute',0)
                if not (int(rel)&2 and int(back)&4):
                    self.store.update_job(job['id'],status='blocked');return
            except Exception:
                self.store.update_job(job['id'],available=time.time()+300);return
        if not self.ready_for_dispatch(job,time.time()):return
        job=self.store.coalesce_dm(job,time.time(),window=float(self.cfg.get('dm_merge_seconds',45)),
            max_items=max(1,int(self.cfg.get('dm_merge_max_messages',6))))
        payload=json.loads(job['payload'])
        body=self.refresh_nickname(job)
        chosen=''
        if kind=='dm' and payload.get('feature') and 'recommend' in payload:
            permitted,next_at=self.store.claim_user_request(uid,time.time(),
                limit=self.cfg.get('user_request_limit',10),period=self.cfg.get('user_request_window_seconds',600))
            if not permitted:
                self.store.update_job(job['id'],available=next_at);return
            body,chosen=await watched.choose(self,uid,payload['recommend'])
            if not self.ready_for_dispatch(job,time.time()):return
            self.store.update_job(job['id'],body=body)
        if (kind=='dm' and body and job['provider'] and 'draft_inbox_seq' not in payload
                and self.store.latest_inbound_seq(uid)>payload.get('seq',0)):
            body=''
            self.store.update_job(job['id'],body='',provider=None)
        if kind=='dm' and not body:
            if uid in tasks:return
            allowed,next_at=self.store.claim_user_request(uid,time.time(),
                limit=self.cfg.get('user_request_limit',10),period=self.cfg.get('user_request_window_seconds',600))
            if not allowed:
                self.store.update_job(job['id'],available=next_at);return
            self.store.update_job(job['id'],status='generating')
            if background_generation:
                self._draft_tasks=tasks
                tasks[uid]=asyncio.create_task(self._generate_background(job))
                return
            await self._generate_dm(job)
            job=self.store.job(job['id'])
            if not job or job['status']!='queued' or not job['body']:return
            payload=json.loads(job['payload']);body=job['body']
        if chosen:
            if not watched.approved(body,chosen,self.watched,self.cfg.get('forbidden_words',[])) or not validate_text(body):
                self.store.update_job(job['id'],status='blocked');return
        elif kind=='announcement':
            if not validate_announcement_text(body,payload.get('approved_link'),self.cfg.get('forbidden_words',[])):
                self.store.update_job(job['id'],status='blocked');self.log('message_safety_or_length_blocked');return
        elif kind not in ('sticker','birthday_card'):
            ok,_,safe=validate_message(body,self.cfg.get('forbidden_words',[]),marker='',require_marker=False)
            if not ok or not validate_text(safe):
                self.store.update_job(job['id'],status='blocked');self.log('message_safety_or_length_blocked');return
            body=safe
            self.store.update_job(job['id'],body=body)
        if not self.allowed(uid,kind):
            self.store.update_job(job['id'],status='blocked');return
        if not self.ready_for_dispatch(job,time.time()):return
        picture=None;card_nickname=None
        if kind=='dm' and payload.get('sticker_mood') and self.allowed(uid,'sticker'):
            pictures=getattr(self,'sticker_library',{}).get(payload['sticker_mood'],[])
            if pictures:
                path=random.choice(pictures)
                if path.is_file() and not path.is_symlink():
                    try:picture=await self.upload_picture(path)
                    except Exception as exc:
                        if risk_error(exc):self.pause();return
        if kind=='birthday_card':
            try:
                card_nickname=self.nickname(uid)
                path=await self.prepare_birthday_card(job)
                if not self.ready_for_dispatch(job,time.time()):return
                if self.nickname(uid)!=card_nickname:return
                picture=await self.upload_picture(path)
            except Exception as exc:
                if risk_error(exc):self.pause()
                attempts=job['attempts']+1
                self.store.update_job(job['id'],status='failed' if attempts>=3 else 'queued',attempts=attempts,available=time.time()+300)
                self.log('birthday_card_prepare_failed',category=type(exc).__name__);return
        if kind=='sticker':
            parent=self.store.job(payload['parent'])
            if not parent or parent['status']!='sent':
                self.store.update_job(job['id'],status='blocked');return
            try:picture=await self.upload_picture(payload['file'])
            except Exception as exc:
                if risk_error(exc):self.pause()
                self.store.update_job(job['id'],status='failed');return
        # Recheck pause/opt-out after long model generation or picture upload.
        if kind=='dm' and picture and not self.allowed(uid,'sticker'):picture=None
        if not self.allowed(uid,kind):
            self.store.update_job(job['id'],status='blocked');return
        if card_nickname is not None and self.nickname(uid)!=card_nickname:return
        if (payload.get('draft_inbox_seq') is not None
                and (self.store.latest_inbound_seq(uid)>payload['draft_inbox_seq']
                     or self.store.get('preference_revision:'+uid,0)!=payload.get('draft_preference_revision',0))):
            self.store.update_job(job['id'],body='',provider=None);return
        current=self.store.job(job['id'])
        if not current or current['body']!=body:return
        if not self.ready_for_dispatch(job,time.time()):return
        reading=play.nightly_story(self.store,job)
        if reading:
            ok,_,safe=validate_message(reading[1],self.cfg.get('forbidden_words',[]),marker='',require_marker=False)
            if ok and validate_text(safe):
                body=safe
            else:
                reading=None
        # The sender loop has one worker. Write the attempt and dispatch state
        # before yielding so crashes or timeouts cannot reset the daily cap.
        day=datetime.now(TZ).date().isoformat()
        usage=self.store.get('outbound_day_attempts',{})
        attempts=int(usage.get('count',0)) if usage.get('day')==day else 0
        if attempts>=cap:return
        if reading:play.mark_attempt(self.store,job,reading)
        self.store.set('outbound_day_attempts',{'day':day,'count':attempts+1})
        if kind=='dm':
            payload['dispatch_at']=time.time()
            payload['dispatch_type']='picture' if picture else 'text'
            self.store.update_job(job['id'],status='dispatching',payload=json.dumps(payload,ensure_ascii=False))
        else:
            self.store.update_job(job['id'],status='dispatching')
        try:
            await asyncio.wait_for(session.send_msg(self.credential,int(uid),
                session.EventType.PICTURE if picture else session.EventType.TEXT,picture or body),60)
        except BaseException as exc:
            code=str(getattr(exc,'code',''))
            if risk_error(exc):
                # A definite rejection is safe to retry later; network ambiguity is not.
                self.pause(rejected_job=job['id'] if code else None)
                if not code:self.store.update_job(job['id'],status='unknown')
            elif code in {'21047','21007','12002','-400'}:
                self.store.update_job(job['id'],status='blocked')
                if code=='21047':self.store.update_user(uid,no_proactive=True)
            else:self.store.update_job(job['id'],status='unknown')
            self.log('outbound_not_confirmed',category=type(exc).__name__,code=code)
            if isinstance(exc,asyncio.CancelledError):raise
        else:
            if reading:
                play.finish_story(self.store,job,reading,time.time())
            else:
                self.store.update_job(job['id'],status='sent',sent_at=time.time())
            if chosen:
                self.store.set('recommended:'+uid,([chosen]+[bv for bv in self.store.get('recommended:'+uid,[]) if bv!=chosen])[:12])
            self.log('outbound_confirmed',kind=kind)
            if kind=='dm' and payload.get('incoming') and not payload.get('no_sticker'):
                pictures=list(Path(self.cfg['stickers_dir']).glob('*'))
                chance=self.cfg.get('sticker_probability',0.15)
                if chance>0 and preferences.context(self.store,uid).get('聊天配图')=='多一些':
                    chance=max(chance,0.35)
                if pictures and self.allowed(uid,'sticker') and ('表情包' in payload['incoming'] or random.random()<chance):
                    self.store.enqueue(job['id']+':sticker',uid,'sticker',job['day'],
                        payload={'parent':job['id'],'file':str(random.choice(pictures))},priority=3,expires=time.time()+1200)
        finally:
            lo,hi=self.cfg.get('send_gap_seconds',[10,20])
            self.store.set('outbound_after',time.time()+random.uniform(max(10,lo),max(20,hi)))

    async def prepare_birthday_card(self,job):
        from bili_social_bot.birthday_card import render_card,DEFAULT_WISHES
        cfg=self.cfg['birthdays'];folder=self.private/'birthday_cards'
        folder.mkdir(exist_ok=True)
        nickname=self.nickname(job['uid'])
        name_key=hashlib.sha256(nickname.encode('utf-8')).hexdigest()[:12]
        out=folder/(job['day']+'_'+job['uid']+'_'+name_key+'.jpg')
        if out.exists():return out
        avatar=None
        try:
            info=await self.read_api(lambda:user.User(int(job['uid']),credential=self.credential).get_user_info())
            url=info.get('face','').replace('http://','https://',1)
            from urllib.parse import urlsplit
            host=urlsplit(url).hostname or ''
            if url.startswith('https://') and host.endswith('.hdslb.com'):
                async with httpx.AsyncClient(timeout=15,trust_env=False) as client:
                    async with client.stream('GET',url) as response:
                        response.raise_for_status();data=bytearray()
                        async for block in response.aiter_bytes():
                            data.extend(block)
                            if len(data)>4*1024*1024:raise ValueError('avatar_too_large')
                avatar=folder/('avatar_'+job['uid']+'.jpg');avatar.write_bytes(data)
        except Exception as exc:
            if risk_error(exc):raise
        index=int(hashlib.sha256((job['uid']+job['day']).encode()).hexdigest()[:8],16)
        await asyncio.to_thread(render_card,nickname=nickname,wish=DEFAULT_WISHES[index%len(DEFAULT_WISHES)],
            variant='abcde'[index%5],avatar_path=avatar,datestr=job['day'],art=cfg['art_file'],sticker=cfg['art_file'],out=out)
        return out

    async def run(self):
        self.store.recover()
        # A restart must not turn an account's cooldown into fresh API requests.
        while self.store.get('pause_until',0)>time.time():
            self.store.set('heartbeat',time.time())
            await asyncio.sleep(min(30,self.store.get('pause_until')-time.time()))
        info=await self.read_api(lambda:user.get_self_info(self.credential))
        if str(info.get('mid'))!=self.me:raise RuntimeError('cloud_account_mismatch')
        self.store.set('authentication_verified_at',time.time())
        self.log('service_started',recipients=self.store.db.execute('SELECT COUNT(*) FROM users').fetchone()[0])
        async def schedule_loop():
            while True:
                watched.refresh(self)
                self.schedule()
                self.maintain_private_data()
                self.store.set('heartbeat',time.time())
                await asyncio.sleep(15)
        async def poll_loop():
            failures=0
            while True:
                if self.store.get('pause_until',0)<=time.time():
                    try:
                        await self.poll()
                        failures=0
                    except Exception as exc:
                        failures+=1
                        self.store.set('last_poll_error',{'at':time.time(),'type':type(exc).__name__})
                        self.log('private_poll_failed',category=type(exc).__name__)
                wait=poll_delay(self.cfg,self.store.get('recent_inbound',0),time.time(),failures,
                                self.store.get('pause_until',0))
                self.store.set('poll_wait_seconds',wait)
                await asyncio.sleep(min(wait,600))
        async def send_loop():
            while True:
                try:await self.send_one(background_generation=True)
                except Exception as exc:self.log('worker_error',category=type(exc).__name__)
                await asyncio.sleep(2)
        async def audience_loop():
            while True:
                await audience.sync(self)
                await asyncio.sleep(30)
        try:
            await asyncio.gather(schedule_loop(),poll_loop(),send_loop(),audience_loop())
        finally:
            tasks=list(self._draft_tasks.values())
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
