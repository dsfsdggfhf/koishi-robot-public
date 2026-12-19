"""Forced-command endpoint for one phone and one desktop. No TCP listener."""
import base64
import json
import re
import os
from pathlib import Path
import socket
import sqlite3
import stat
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
PRIVATE = HERE.parent
SOCK = HERE/'computer.sock'
UNIT = 'koishi-cloud.service'
ACTIONS = frozenset(('status', 'pc_start', 'pc_stop', 'cloud_start', 'cloud_stop'))


def receive(stream):
    data = stream.readline(98305)
    if len(data)>98304 or not data.endswith(b'\n'):
        raise ValueError('incomplete response')
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError('invalid response')
    return value


def encode(data):
    return (json.dumps(data, separators=(',', ':'))+'\n').encode('ascii')


def serve_computer():
    """The PC key only maintains a private user socket for bounded RPC."""
    import fcntl
    os.umask(0o077)
    with (HERE/'pc.lock').open('a+b') as lock, socket.socket(socket.AF_UNIX) as server:
        fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
        if SOCK.is_symlink() or (SOCK.exists() and not stat.S_ISSOCK(SOCK.lstat().st_mode)):
            raise ValueError('occupied')
        SOCK.unlink(missing_ok=True)
        server.bind(str(SOCK))
        server.listen(2)
        server.settimeout(20)
        try:
            while True:
                try:
                    peer, _=server.accept()
                except socket.timeout:
                    # Also detect a closed SSH stdin while the phone is idle.
                    sys.stdout.buffer.write(b'ping\n')
                    sys.stdout.buffer.flush()
                    if sys.stdin.buffer.readline(8)!=b'pong\n':
                        return
                    continue
                with peer:
                    peer.settimeout(16)
                    with peer.makefile('rb') as incoming:
                        raw=incoming.readline(2049)
                    if not raw.endswith(b'\n') or len(raw)>2048:
                        continue
                    op=raw[:-1]
                    if op not in (b'status',b'pc_start',b'pc_stop') and not re.fullmatch(rb'panel:[A-Za-z0-9_-]{1,1500}',op):
                        continue
                    sys.stdout.buffer.write(op+b'\n')
                    sys.stdout.buffer.flush()
                    response=receive(sys.stdin.buffer)
                    try:
                        peer.sendall(encode(response))
                    except OSError:
                        pass
        finally:
            SOCK.unlink(missing_ok=True)


def computer(op):
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(18)
        conn.connect(str(SOCK))
        conn.sendall(op.encode('ascii')+b'\n')
        with conn.makefile('rb') as stream:
            return receive(stream)


def unpack(op):
    if not re.fullmatch(r'panel:[A-Za-z0-9_-]{1,1500}',op):
        raise ValueError('unrecognized panel request')
    data=json.loads(base64.urlsafe_b64decode(op[6:]+'==='))
    if not isinstance(data,dict) or set(data)!={'path','body'}:
        raise ValueError('invalid fields')
    path,body=data['path'],data['body']
    if path in ('snapshot','supervisor','health','comments') and body is None:
        return path,body
    if isinstance(body,dict):
        if path=='feature' and set(body)=={'path','enabled'} and type(body['enabled']) is bool:
            if isinstance(body['path'],str) and re.fullmatch(r'[a-z_][a-z0-9_.]{0,100}',body['path']):
                return path,body
        if path=='setting' and set(body)=={'key','value'} and type(body['value']) in (int,bool):
            if body['key'] in ('dry_run','daily_comment_limit','daily_share_limit','poll_interval_seconds',
                                'global_min_action_gap_seconds'):
                return path,body
        if path=='robot' and set(body)=={'action'} and body['action'] in ('start','stop','restart'):
            return path,body
    raise ValueError('unrecognized panel action')


def panel_request(op):
    # The HTTPS dashboard and all general-purpose endpoints remain inaccessible.
    sys.path.insert(0,str(PRIVATE.parent/'app'))
    from cloud_social import panel
    path,body=unpack(op)
    if path=='snapshot' or (path=='feature' and body['path'] in panel.LABELS):
        db=sqlite3.connect((PRIVATE/'state.sqlite3').as_uri()+'?mode=rw',uri=True,timeout=2)
        try:
            if path=='feature':
                return panel.controls(db,body['path'],body['enabled'])
            switches=panel.controls(db)
        finally:
            db.close()
        try:
            result=computer(op)
        except (OSError,ValueError):
            result={'offline':True,'features':[]}
        result['features']=switches+result.get('features',[])
        result['cloud']=cloud_state()
        return result
    try:
        return computer(op)
    except (OSError,ValueError):
        return {'error':'电脑端未返回结果，请检查连接并刷新后再操作。'}


def pc_state(op):
    failure='unknown' if op!='status' else 'ok'
    try:
        row=computer(op)
        status=row.get('state')
        if status not in ('running','stopped','partial','unknown'):
            raise ValueError('state')
        result=row.get('result')
        return dict(state=status,active=int(row['active']),total=int(row['total']),
                    busy=bool(row.get('busy')),controllable=row.get('controllable') is True),(
                    result if result in ('ok','accepted','busy','unknown') else failure)
    except (OSError,ValueError,KeyError,TypeError):
        return dict(state='offline',controllable=False),failure


def cloud_state():
    active=subprocess.run(['/usr/bin/systemctl','is-active',UNIT],
                          capture_output=True,text=True,timeout=4).stdout.strip()
    if active=='inactive':
        return dict(state='stopped',controllable=True)
    if active not in ('active','failed'):
        return dict(state='unknown',controllable=False)
    if active=='failed':
        return dict(state='stopped',controllable=True)
    try:
        db=sqlite3.connect((PRIVATE/'state.sqlite3').as_uri()+'?mode=ro',uri=True,timeout=1)
        try:
            now=time.time()
            marks={key:json.loads(value) for key,value in db.execute(
                "SELECT key,value FROM kv WHERE key IN ('heartbeat','pause_until')")}
            busy=bool(db.execute("SELECT 1 FROM jobs WHERE status IN ('dispatching','generating') LIMIT 1").fetchone())
            age=int(now-marks['heartbeat'])
            return dict(state='running' if 0<=age<100 else 'partial',age=age,busy=busy,
                        paused=marks.get('pause_until',0)>now,controllable=not busy)
        finally:
            db.close()
    except (sqlite3.Error,ValueError,TypeError,KeyError):
        return dict(state='partial',controllable=False)


def mobile(op):
    if op not in ACTIONS:
        raise ValueError('unauthorized action')
    state=cloud_state()
    result='ok'
    if op in ('cloud_start','cloud_stop'):
        action='start' if op=='cloud_start' else 'stop'
        if not state.get('controllable'):
            result='busy'
        elif (state['state']=='stopped')==(action=='start'):
            # Never accept a unit name or shell from the device.
            r=subprocess.run(['/usr/bin/sudo','-n','/usr/bin/systemctl',action,UNIT],
                             capture_output=True,timeout=14)
            result='accepted' if r.returncode==0 else 'unknown'
            state=cloud_state()
    pc,rc=pc_state(op if op.startswith('pc_') else 'status')
    return dict(version=1,cloud=state,pc=pc,result=rc if op.startswith('pc_') else result)


def main():
    import fcntl
    if sys.argv[1:]==['computer'] and not os.environ.get('SSH_ORIGINAL_COMMAND'):
        serve_computer()
    elif sys.argv[1:]==['mobile']:
        op=os.environ.get('SSH_ORIGINAL_COMMAND','')
        if op not in ACTIONS and not op.startswith('panel:'):
            return 2
        with (HERE/'op.lock').open('a+b') as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                row=(dict(version=1,data=panel_request(op)) if op.startswith('panel:') else mobile(op))
            except BlockingIOError:
                row=dict(version=1,result='busy')
            sys.stdout.buffer.write(encode(row))
    else:
        return 2
    return 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception:
        sys.exit(1)
