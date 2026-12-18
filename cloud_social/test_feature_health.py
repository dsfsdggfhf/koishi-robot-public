"""Functional health uses actual call evidence and never invokes a model or sender."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from . import __main__ as cli
from .health import feature_health
from .monitor import issues, tick
from .store import Store


def configuration():
    right={'id':'rightapi','model':'gpt-6.1-sol','base_url':'https://rightcode.invalid/v1','key_name':'PRIVATE_KEY_NAME'}
    tianji={'id':'tianji','model':'gpt-6.1-sol','base_url':'https://relay.invalid/v1','key_name':'ANOTHER_KEY_NAME'}
    return {'providers':[right,tianji],
        'emergency_text_provider':{'id':'emergency','model':'MiniMaxAI/MiniMax-M3','base_url':'https://emergency.invalid/v1','key_name':'EMERGENCY_KEY'},
        'vision_provider':dict(right,id='rightapi_vision'),
        'vision_fallback_providers':[dict(tianji,id='tianji_vision')],
        'alerts':{'enabled':False}}


class FeatureHealthTests(unittest.TestCase):
    def setUp(self):
        self.cfg=configuration();self.values={};self.now=time.time()

    def health(self,**kwargs):
        return feature_health(self.cfg,self.values.get,self.now,**kwargs)

    def test_direct_routes_start_unverified_and_do_not_need_pc_bridge(self):
        status=self.health()
        self.assertEqual(status['bridge'],{'state':'not_required','routes':[]})
        self.assertEqual(status['text']['state'],'unverified')
        self.assertEqual(status['vision']['state'],'unverified')
        self.assertEqual(status['vision']['preferred_route'],'rightapi_vision')
        self.assertIsNone(status['text']['preferred_route'])
        self.assertEqual(status['text']['routing'],'conversation_affinity')
        self.assertEqual(status['vision']['routes'][1]['host'],'relay.invalid')

    def test_visual_cooldown_selects_backup_without_hiding_text_health(self):
        self.values['ai_pause:rightapi_vision']=self.now+500
        self.values['last_ai:tianji_vision']={'at':self.now-5,'model':'gpt-6.1-sol'}
        self.values['last_ai:rightapi']={'at':self.now-4,'model':'gpt-6.1-sol'}
        status=self.health()
        self.assertEqual(status['vision']['state'],'degraded')
        self.assertEqual(status['vision']['preferred_route'],'tianji_vision')
        self.assertEqual(status['text']['state'],'observed_success')
        self.values['ai_pause:tianji_vision']=self.now+400
        self.assertEqual(self.health()['vision']['state'],'unavailable')
        self.assertEqual(self.health()['text']['state'],'observed_success')

    def test_success_error_and_retry_evidence_are_distinct(self):
        self.values['last_ai:rightapi_vision']={'at':self.now-20,'model':'gpt-6.1-sol'}
        self.values['last_ai_error:rightapi_vision']={'at':self.now-10,'type':'RuntimeError','reason':'relay_http_502'}
        status=self.health()['vision']['routes'][0]
        self.assertEqual(status['state'],'last_call_failed')
        self.assertTrue(status['can_attempt'])
        self.assertEqual(status['last_error'],'relay_http_502')
        self.values['ai_pause:rightapi_vision']=self.now+100
        self.assertEqual(self.health()['vision']['routes'][0]['state'],'cooling_down')
        self.values['ai_pause:rightapi_vision']=0
        self.values['last_ai:rightapi_vision']={'at':self.now-1,'model':'gpt-6.1-sol'}
        self.assertEqual(self.health()['vision']['routes'][0]['state'],'last_call_succeeded')

    def test_changed_model_is_not_validated_by_old_model_success(self):
        self.values['last_ai:rightapi_vision']={'at':self.now-1,'model':'different-old-model'}
        status=self.health()['vision']
        self.assertEqual(status['state'],'unverified')
        self.assertEqual(status['routes'][0]['last_success_model'],'different-old-model')

    def test_redirect_cooldown_is_visible_for_the_affected_endpoint(self):
        self.values['ai_redirect_until:https://rightcode.invalid/v1']=self.now+300
        status=self.health()
        self.assertFalse(status['vision']['routes'][0]['can_attempt'])
        self.assertFalse(status['text']['routes'][0]['can_attempt'])
        self.assertTrue(status['vision']['routes'][1]['can_attempt'])

    def test_bridge_observations_are_deduplicated_and_expire(self):
        for provider in (self.cfg['providers'][1],self.cfg['vision_fallback_providers'][0]):
            provider['base_url']='http://127.0.0.1:31415/v1'
        observations=[{'host':'127.0.0.1','port':31415,'connected':False,'checked_at':self.now}]
        status=self.health(bridge_observations=observations)
        self.assertEqual(len(status['bridge']['routes']),1)
        self.assertEqual(status['bridge']['state'],'offline')
        self.assertFalse(status['vision']['routes'][1]['can_attempt'])
        observations[0]['connected']=True
        status=self.health(bridge_observations=observations)
        self.assertEqual(status['bridge']['state'],'connected')
        self.assertEqual(status['vision']['routes'][1]['state'],'unverified')
        observations[0]['checked_at']=self.now-601
        self.assertEqual(self.health(bridge_observations=observations)['bridge']['state'],'unverified')

    def test_status_whitelists_fields_and_redacts_unexpected_errors(self):
        self.cfg['vision_provider'].update(api_key='sk-'+'test-key-never-print',extra='private-config-value')
        self.values['last_ai:rightapi_vision']={'at':self.now-10,'model':'gpt-6.1-sol','body':'private answer'}
        self.values['last_ai_error:rightapi_vision']={'at':self.now-1,'type':'RuntimeError','reason':'private error with sk-'+'test-key-never-print'}
        text=json.dumps(self.health())
        for forbidden in ('sk-'+'test-key-never-print','PRIVATE_KEY_NAME','private-config-value','private answer','private error'):
            self.assertNotIn(forbidden,text)
        self.assertIn('response_unusable',text)

    def test_single_old_vision_configuration_remains_supported(self):
        self.cfg.pop('vision_fallback_providers')
        self.assertEqual(len(self.health()['vision']['routes']),1)
        self.cfg.pop('vision_provider')
        self.assertEqual(self.health()['vision']['state'],'not_configured')


class FunctionalMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.cfg=configuration();self.path=self.root/'config.json'
        self.store=Store(self.root/'state.sqlite3');self.now=time.time()
        self.store.set('heartbeat',self.now)
        self.write_config()
        (self.root/'secrets.json').write_text('{}')

    def tearDown(self):
        self.store.db.close();self.temp.cleanup()

    def write_config(self):self.path.write_text(json.dumps(self.cfg),encoding='utf-8')

    def pause_vision(self):
        for identity in ('rightapi_vision','tianji_vision'):self.store.set('ai_pause:'+identity,self.now+500)

    def test_vision_outage_alert_is_independent_of_successful_text(self):
        self.pause_vision()
        self.store.set('last_ai:rightapi',{'at':self.now-5,'model':'gpt-6.1-sol'})
        result=issues(self.store,self.root,self.now)
        self.assertIn('vision',result);self.assertNotIn('ai',result)
        with patch('cloud_social.monitor.socket.create_connection',side_effect=AssertionError('Direct routes have no bridge')):
            status=tick(self.path,self.now)
        self.assertEqual(status['features']['vision']['state'],'unavailable')
        self.assertEqual(status['features']['bridge']['state'],'not_required')

    def test_monitor_deduplicates_bridge_checks_and_reports_offline(self):
        for provider in (self.cfg['providers'][1],self.cfg['vision_fallback_providers'][0]):
            provider['base_url']='http://127.0.0.1:31415/v1'
        self.write_config()
        with patch('cloud_social.monitor.socket.create_connection',side_effect=ConnectionRefusedError) as connect:
            status=tick(self.path,self.now)
        connect.assert_called_once_with(('127.0.0.1',31415),timeout=2)
        self.assertIn('bridge',status['issues'])
        self.assertEqual(status['features']['bridge']['state'],'offline')

    def test_vision_alert_email_uses_existing_deduplication_and_safe_labels(self):
        self.pause_vision();self.cfg['alerts']['enabled']=True;self.write_config()
        (self.root/'secrets.json').write_text(json.dumps({'smtp':{'host':'smtp.example.test','password':'private-mail-password'}}))
        with patch('cloud_social.monitor.send_mail') as mail:
            first=tick(self.path,self.now);tick(self.path,self.now+60)
        mail.assert_called_once()
        self.assertIn('看图',mail.call_args.args[1])
        self.assertNotIn('private-mail-password',mail.call_args.args[1])
        self.assertEqual(first['alert_delivery'],'sent')

    def test_disabled_and_unconfigured_mail_are_reported_accurately(self):
        self.pause_vision()
        with patch('cloud_social.monitor.send_mail') as mail:
            status=tick(self.path,self.now);mail.assert_not_called()
        self.assertEqual(status['alert_delivery'],'disabled')
        self.cfg['alerts']['enabled']=True;self.write_config()
        with patch('cloud_social.monitor.smtplib.SMTP_SSL',side_effect=AssertionError('No credentials')):
            status=tick(self.path,self.now+60)
        self.assertFalse(status['smtp_configured'])
        self.assertEqual(status['alert_delivery'],'unconfigured')

    def test_cli_status_is_read_only_and_does_not_construct_service(self):
        self.store.enqueue('live-dispatch','101','dm','d',body='private draft text')
        self.store.update_job('live-dispatch',status='dispatching')
        self.store.enqueue('live-generation','102','dm','d')
        self.store.update_job('live-generation',status='generating')
        self.store.set('last_ai_error:rightapi',{'at':self.now-10,'type':'RuntimeError','reason':'private-error-secret'})
        self.store.set('monitor_status',{'smtp_configured':False,'alerts_enabled':False,'alert_delivery':'disabled'})
        self.cfg['alerts']['enabled']=True;self.write_config()
        before=list(self.store.db.execute('SELECT key,value FROM kv ORDER BY key'))
        output=io.StringIO()
        with (patch('sys.argv',['cloud_social','--config',str(self.path),'status']),
              patch('cloud_social.service.Service',side_effect=AssertionError('Status cannot construct service')),
              patch('socket.create_connection',side_effect=AssertionError('Status cannot probe')),contextlib.redirect_stdout(output)):
            cli.main()
        result=json.loads(output.getvalue())
        self.assertEqual(result['jobs']['generating'],1)
        self.assertEqual(result['features']['bridge']['state'],'not_required')
        self.assertEqual(result['alerts']['delivery'],'unconfigured')
        self.assertEqual(self.store.job('live-dispatch')['status'],'dispatching')
        self.assertEqual(self.store.job('live-generation')['status'],'generating')
        self.assertEqual(before,list(self.store.db.execute('SELECT key,value FROM kv ORDER BY key')))
        for forbidden in ('private draft text','private-error-secret','PRIVATE_KEY_NAME'):
            self.assertNotIn(forbidden,output.getvalue())


if __name__=='__main__':unittest.main()
