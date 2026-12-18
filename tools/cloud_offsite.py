"""PC backup pull and optional separately signed catalog sync. No server password."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time


def pull(cfg):
    import paramiko
    from cloud_social.backups import unpack
    folder=Path(cfg['backup_dir']);folder.mkdir(parents=True,exist_ok=True);folder=folder.resolve()
    client=paramiko.SSHClient();client.load_host_keys(cfg['known_hosts'])
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.connect(cfg['host'],username=cfg['user'],key_filename=cfg['ssh_key'],
        look_for_keys=False,allow_agent=False,timeout=15,auth_timeout=15)
    checked=0
    try:
        def request(payload):
            stdin,stdout,stderr=client.exec_command('backup-export',timeout=120)
            stdin.write(json.dumps(payload)+'\n');stdin.flush();stdin.channel.shutdown_write()
            data=stdout.read(256*1024*1024+1)
            if len(data)>256*1024*1024 or stdout.channel.recv_exit_status():raise RuntimeError('backup_export_failed')
            return data
        listing=json.loads(request({'action':'list'}))
        if not listing:raise RuntimeError('no_encrypted_backups_available')
        for row in listing:
            name=row['name']
            if Path(name).name!=name or not name.startswith('state_') or not name.endswith('.kbackup'):raise ValueError('bad_backup_name')
            target=folder/name
            cached=target.exists()
            blob=target.read_bytes() if cached else request({'action':'get','name':name})
            try:
                if len(blob)!=row['size']:raise ValueError('backup_size_mismatch')
                files=unpack(blob,cfg['restore_key'])
            except Exception:
                if not cached:raise
                # A damaged local cache must not prevent every later pull.
                # Preserve the old object until a fresh remote copy validates.
                blob=request({'action':'get','name':name})
                if len(blob)!=row['size']:raise ValueError('backup_size_mismatch')
                files=unpack(blob,cfg['restore_key'])
                cached=False
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                db=Path(temp)/'state.sqlite3';db.write_bytes(files['state.sqlite3'])
                with closing(sqlite3.connect(db)) as connection:
                    if connection.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('backup_database_invalid')
            if not cached:
                tmp=target.with_suffix('.tmp');tmp.write_bytes(blob);tmp.replace(target)
            checked+=1
        request({'action':'ack'})
        for old in sorted(folder.glob('state_*.kbackup'))[:-30]:old.unlink()
        result={'ok':True,'verified_objects':checked,'at':time.time()}
        if cfg.get('catalog_settings'):
            try:
                from cloud_social.catalog_sync import publish
                from tools.export_watched import catalog
                result['catalog']=publish(client,Path(cfg['catalog_settings']),catalog)
            except Exception as exc:
                result.update(catalog='retained',catalog_error=type(exc).__name__)
        return result
    finally:client.close()


def main():
    p=argparse.ArgumentParser();p.add_argument('--config',required=True)
    p.add_argument('--restore');p.add_argument('--out')
    args=p.parse_args();path=Path(args.config).resolve();cfg=json.loads(path.read_text(encoding='utf-8-sig'))
    sys.path.insert(0,str(path.parent/'deps'));sys.path.insert(0,cfg['source_root'])
    if args.restore:
        if not args.out:p.error('--restore requires --out (an empty directory)')
        from cloud_social.backups import restore
        restore(Path(args.restore).read_bytes(),cfg['restore_key'],args.out)
        print(json.dumps({'restored_to_empty_directory':True,'sending_enabled':False}));return 0
    settings=path.with_name('watched-sync.json')
    if settings.is_file():cfg['catalog_settings']=str(settings)
    try:result=pull(cfg)
    except Exception as exc:
        result={'ok':False,'at':time.time(),'type':type(exc).__name__}
        # Useful locally even when the server or Bilibili is unavailable. No secrets.
        previous={}
        status=path.parent/'status.json'
        if status.exists():previous=json.loads(status.read_text(encoding='utf-8-sig'))
        result['last_success_at']=previous.get('at',0) if previous.get('ok') else previous.get('last_success_at',0)
        result['consecutive_failures']=previous.get('consecutive_failures',0)+1
        result['alert_attempt_at']=previous.get('alert_attempt_at',0)
        smtpfile=path.parent/'smtp.json'
        if smtpfile.exists() and result['consecutive_failures']>=2 and result['at']-result['alert_attempt_at']>21600:
            from cloud_social.monitor import send_mail
            result['alert_attempt_at']=result['at']
            try:
                send_mail(json.loads(smtpfile.read_text(encoding='utf-8-sig')),
                    '恋恋机器人的异机备份连续两次未通过。可能是服务器、网络或备份通道异常。请检查云服务和本机备份状态；本邮件不包含私信正文或凭据。')
            except Exception as error:result['mail_error_type']=type(error).__name__
    (path.parent/'status.json').write_text(json.dumps(result),encoding='utf-8')
    print(json.dumps(result));return 0 if result['ok'] else 1


if __name__=='__main__':raise SystemExit(main())
