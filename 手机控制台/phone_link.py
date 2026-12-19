"""Desktop leg for the native phone panel. No inbound listener or arbitrary commands."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import threading

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT))
from runtime_identity import process_matches
from control_core import ControlCore
from cloud_social import panel
from phone_relay import unpack


def delivery_busy(data,now):
    if not isinstance(data,dict):
        return True
    for key in ('commenting_videos','shared_pending','fan_thanks_pending'):
        for v in data.get(key,{}).values():
            if isinstance(v,dict):
                v=v.get('time') or v.get('at')
            try:
                stamp=datetime.fromisoformat(v).timestamp() if isinstance(v,str) else float(v)
            except (ValueError,TypeError,OverflowError):
                return True
            if now-stamp<3600:
                return True
    for status in data.get('interactive_replied',{}).values():
        if isinstance(status,str) and status.startswith('sending:'):
            try:
                if now-float(status.split(':',1)[1])<900:
                    return True
            except ValueError:
                return True
    return False


def snapshot(core):
    processes=core.processes()
    active=0
    for mode,entry in processes.items():
        if entry['running']:
            if process_matches(entry['pid'],core.root,mode) is not True:
                return dict(state='unknown',active=active,total=len(processes),controllable=False)
            active+=1
    busy=False
    if active:
        try:
            for name in ('state.json','chat_state.json'):
                source=core.root/'data'/name
                if name=='chat_state.json' and not source.exists():
                    continue
                if delivery_busy(json.loads(source.read_text('utf-8-sig')),time.time()):
                    busy=True
                    break
        except (OSError,ValueError,AttributeError,TypeError):
            busy=True
    state='stopped' if not active else 'running' if active==len(processes) else 'partial'
    return dict(state=state,active=active,total=len(processes),busy=busy,controllable=not busy)


def dispatch(core,op):
    if op not in ('status','pc_stop','pc_start'):
        raise ValueError('invalid command')
    result=snapshot(core)
    if op=='status':
        return dict(result,result='ok')
    if not result['controllable']:
        return dict(result,result='busy')
    if op=='pc_start' and result['state']!='stopped' or op=='pc_stop' and result['state']=='stopped':
        return dict(result,result='ok')
    try:
        core.operate('start' if op=='pc_start' else 'stop')
    except Exception:
        return dict(snapshot(core),result='unknown')
    return dict(snapshot(core),result='accepted')


def controls(core,op):
    path,body=unpack(op)
    if path=='comments':
        from public_activity import public_activity
        return public_activity(ROOT)
    if path=='snapshot':
        features=[dict(row,side='pc') for row in core.features() if row['path'] not in panel.LABELS]
        status=core.status()
        return {'status':status,'features':features,'settings':core.settings()}
    if path=='feature':
        if body['path'] in panel.LABELS or not any(x['path']==body['path'] for x in core.features()):
            raise ValueError('unknown or cloud-owned switch')
        return core.set_feature(body['path'],body['enabled'])
    if path=='setting':
        return core.set_setting(body['key'],body['value'])
    if path=='robot':
        if not snapshot(core)['controllable']:
            return {'error':'电脑有在途任务或状态未核实，请稍后刷新。'}
        return core.operate(body['action'])
    if path in ('health','supervisor'):
        # Only emit known timestamp, component and event categories, never raw logs.
        events=[]
        labels=(('启动','启动'),('停止','停止'),('退出','退出'),('失败','失败'),('重启','重启'),
                ('正常','检查正常'),('完成','完成'),('WARN','警告'),('ERROR','错误'),('心跳','心跳'))
        for line in core.log_tail(path):
            stamp=re.match(r'^\[?([\d\-T: ]{16,19})',line)
            label=next((v for key,v in labels if key in line),'检查记录')
            events.append((stamp[1] if stamp else '')+'  '+label)
        return dict(lines=events)
    raise ValueError('unknown request')


def connect(folder,core):
    config=json.loads((folder/'endpoint.json').read_text('utf8'))
    if not re.fullmatch(r'[a-z_][a-z0-9_-]*@[a-zA-Z0-9.-]+',config['target']):
        raise ValueError('invalid address')
    ssh=Path(os.environ['SystemRoot'])/'System32/OpenSSH/ssh.exe'
    args=[str(ssh),'-T','-F','none','-o','BatchMode=yes','-o','IdentitiesOnly=yes',
          '-o','ClearAllForwardings=yes','-o','StrictHostKeyChecking=yes',
          '-o','UserKnownHostsFile="'+(folder/'known_hosts').as_posix()+'"',
          '-o','ConnectTimeout=9','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=2',
          '-i',str(folder/'link_key'),'-p',str(int(config['port'])),config['target']]
    with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        try:
            while line:=proc.stdout.readline(2049):
                if line==b'ping\n':
                    reply=b'pong\n'
                elif line.startswith(b'panel:') and line.endswith(b'\n'):
                    try:
                        answer=controls(core,line.decode('ascii').strip())
                    except Exception:
                        answer={'error':'电脑未确认此项操作，请刷新状态检查。'}
                    reply=(json.dumps(answer,ensure_ascii=False)+'\n').encode('utf8')
                elif line in (b'status\n',b'pc_stop\n',b'pc_start\n'):
                    reply=(json.dumps(dispatch(core,line.decode('ascii').strip()))+'\n').encode('ascii')
                else:
                    break
                proc.stdin.write(reply)
                proc.stdin.flush()
        finally:
            if proc.poll() is None:
                proc.terminate()


class MobileMetrics:
    """Keep scanning media out of the synchronous phone request."""
    def __init__(self):
        self.inventory=None
        self.worker=None
        self.at=0
        self.path=None

    def scan(self,path):
        from bili_social_bot.operations import media_cleanup
        try:
            data=media_cleanup(path)
            if not data.get('errors') and path.is_dir():
                data.update(complete=True,scanned_at=datetime.now().isoformat(timespec='seconds'))
                self.inventory=(path,data,time.monotonic())
        except OSError:
            return

    def __call__(self,config):
        from bili_social_bot.game_guard import detected
        from bili_social_bot.operations import status_snapshot,operational_alerts
        path=(ROOT/((config.get('media_understanding') or {}).get('cache_dir') or 'data/media')).resolve()
        now=time.monotonic()
        summary=dict(complete=False,cache_bytes=0,files=0,bytes=0)
        previous=self.inventory
        if previous and previous[0]==path:
            summary=dict(previous[1],cached=True,cache_age_seconds=int(now-previous[2]))
        if (path!=self.path or now-self.at>600) and not (self.worker and self.worker.is_alive()) and not detected():
            self.path=path
            self.at=now
            self.worker=threading.Thread(target=self.scan,args=(path,),daemon=True)
            self.worker.start()
        result=status_snapshot(config,media_summary=summary)
        result['alerts']=operational_alerts(result)
        return result


def run():
    import msvcrt
    folder=Path(os.environ['LOCALAPPDATA'])/'KoishiPhoneLink'
    core=ControlCore(snapshot_fn=MobileMetrics())
    with (folder/'connection.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            return
        delay=2
        while (folder/'endpoint.json').is_file():
            start=time.monotonic()
            try:
                connect(folder,core)
            except (OSError,ValueError,KeyError):
                pass
            delay=2 if time.monotonic()-start>40 else min(delay*2,45)
            time.sleep(delay)


if __name__=='__main__' and sys.argv[1:]==['--connect'] and os.name=='nt':
    os.chdir(ROOT)
    run()
