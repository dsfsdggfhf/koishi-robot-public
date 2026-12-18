"""Read-only functional health from real calls and cached bridge observations."""
import re
from urllib.parse import urlsplit

LOOPBACK={'127.0.0.1','::1','localhost'}


def public_error(error):
    reason=str(error.get('reason') or '')
    if reason and not re.fullmatch(r'relay_(?:http_\d{3}|transport_\d{1,3}|response_size_limit|endpoint_redirect_\d{3})',reason):
        reason='response_unusable'
    category=str(error.get('type') or '')
    if category and not re.fullmatch(r'(?:[A-Za-z_][A-Za-z0-9_]{0,60})?(?:Error|Exception)',category):category='Error'
    return {'at':float(error.get('at') or 0),'type':category,'reason':reason}


def provider_groups(config):
    text=list(config.get('providers') or [])
    if config.get('emergency_text_provider'):text.append(config['emergency_text_provider'])
    vision=([config['vision_provider']] if config.get('vision_provider') else [])
    vision+=list(config.get('vision_fallback_providers') or [])
    return {'text':text,'vision':vision}


def address(provider):
    try:
        url=urlsplit(provider.get('base_url',''))
        if url.username or url.password:return '',0
        if url.scheme!='https' and (url.scheme!='http' or url.hostname not in LOOPBACK):return '',0
        return url.hostname or '',url.port or (443 if url.scheme=='https' else 80)
    except ValueError:return '',0


def bridge_targets(config):
    targets=[]
    for providers in provider_groups(config).values():
        for provider in providers:
            host,port=address(provider)
            if host in LOOPBACK and (host,port) not in targets:targets.append((host,port))
    return targets


def feature_health(config,get,now,*,bridge_observations=None):
    if bridge_observations is None:
        bridge_observations=get('monitor_status',{}).get('features',{}).get('bridge',{}).get('routes',[])
    observed={(row.get('host'),row.get('port')):row for row in bridge_observations}
    bridges=[]
    for host,port in bridge_targets(config):
        prior=observed.get((host,port),{})
        checked=float(prior.get('checked_at') or 0)
        connected=prior.get('connected') if 0<=now-checked<=600 else None
        bridges.append({'host':host,'port':port,'connected':connected,'checked_at':checked})
    connections={(row['host'],row['port']):row['connected'] for row in bridges}
    features={}
    for kind,providers in provider_groups(config).items():
        routes=[]
        for provider in providers:
            identity=provider.get('id','');host,port=address(provider)
            configured=bool(identity and provider.get('model') and host)
            base=provider.get('base_url','').rstrip('/')
            cooldown=max(float(get('ai_pause:'+identity,0) or 0),float(get('ai_redirect_until:'+base,0) or 0))
            success=get('last_ai:'+identity,{}) or {}
            error=public_error(get('last_ai_error:'+identity,{}) or {})
            success_at=float(success.get('at') or 0);error_at=float(error.get('at') or 0)
            connection=connections.get((host,port))
            can_attempt=configured and cooldown<=now and connection is not False
            state=('not_configured' if not configured else 'cooling_down' if cooldown>now
                   else 'bridge_offline' if connection is False else 'last_call_failed' if error_at>success_at
                   else 'last_call_succeeded' if success_at and success.get('model')==provider.get('model') else 'unverified')
            routes.append({'id':identity,'model':provider.get('model',''),'host':host,
                'state':state,'can_attempt':can_attempt,'cooldown_until':cooldown,
                'last_success_at':success_at,'last_success_model':success.get('model',''),
                'last_error_at':error_at,'last_error':error['reason']})
        candidates=[route['id'] for route in routes if route['can_attempt']]
        configured=[route for route in routes if route['state']!='not_configured']
        state=('not_configured' if not configured else 'unavailable' if not candidates
               else 'degraded' if any(route['state'] in ('cooling_down','bridge_offline','last_call_failed','not_configured') for route in routes)
               else 'observed_success' if any(route['state']=='last_call_succeeded' for route in routes) else 'unverified')
        features[kind]={'state':state,'routing':'conversation_affinity' if kind=='text' else 'ordered_fallback',
            'routes':routes,'available_routes':candidates,
            'preferred_route':candidates[0] if candidates and (kind=='vision' or len(candidates)==1) else None}
    features['bridge']={'state':('not_required' if not bridges else 'offline' if any(row['connected'] is False for row in bridges)
        else 'connected' if all(row['connected'] is True for row in bridges) else 'unverified'),'routes':bridges}
    return features
