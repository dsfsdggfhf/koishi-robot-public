"""End-to-end local simulation. No network or real backup material."""
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization as enc
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from . import catalog_sync as sync, watched


class CatalogTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.path = self.dir/'watched.json'
        self.settings = self.dir/'watched-sync.json'
        self.source = self.dir/'at_video_tasks.json'
        self.bv = 'BV1TEST00011'
        self.owner = 'b'*64
        self.data = dict(videos={self.bv:dict(title='花盆',tags=['动画'])},
            shared={self.owner:{self.bv:'2026-12-12'}},seed='a'*32,as_of='2026-12-15')
        key = Ed25519PrivateKey.generate()
        self.key = key.private_bytes(enc.Encoding.Raw,enc.PrivateFormat.Raw,enc.NoEncryption())
        (self.dir/'catalog-verify.pub').write_bytes(key.public_key().public_bytes(enc.Encoding.Raw,enc.PublicFormat.Raw))
        private = self.dir/'catalog-sign.key'
        private.write_bytes(self.key)
        private.chmod(0o600)

    def accept(self,data=None,body=None):
        wire = StringIO(body or sync.signed(data or self.data,self.key))
        return sync.accept(self.dir,json.loads(wire.readline()),wire)

    def test_valid_and_unchanged(self):
        self.assertEqual(self.accept(),'updated')
        first = self.path.stat().st_mtime_ns
        self.assertEqual(self.accept(),'unchanged')
        self.assertEqual(self.path.stat().st_mtime_ns,first)
        self.assertEqual(sync.read(self.path),self.data)

    def test_verify_before_replace(self):
        self.accept()
        old = self.path.read_bytes()
        with self.assertRaises(InvalidSignature):
            self.accept(body=sync.signed(self.data,self.key).replace(self.bv,'BV1TEST00012'))
        with patch.object(sync.time,'time',return_value=time.time()-700):
            expired = sync.signed(self.data,self.key)
        with self.assertRaises(ValueError):self.accept(body=expired)
        for change in (dict(shared={}),dict(seed='c'*32),dict(as_of='2026-12-14')):
            with self.assertRaises(ValueError):self.accept(dict(self.data,**change))
        self.assertEqual(self.path.read_bytes(),old)

    def test_reject_unexpected_fields_links_and_identifiers(self):
        for bad in (dict(message='内容'),dict(shared={'123':{}}),dict(videos={}),
                    dict(shared={self.owner:{'BV1TEST00012':'2026-12-12'}}),
                    dict(videos={self.bv:dict(title='标题',tags=['https://example.invalid'])})):
            with self.assertRaises(ValueError):sync.validate(dict(self.data,**bad))

    def test_refresh_only_for_valid_changes(self):
        service = SimpleNamespace(private=self.dir,watched={},log=Mock())
        self.accept()
        watched.refresh(service)
        watched.refresh(service)
        service.log.assert_called_once_with('catalog_loaded',count=1)
        self.path.write_text('{}')
        watched.refresh(service)
        self.assertEqual(service.watched,self.data)
        changed = deepcopy(self.data)
        changed['videos']['BV1TEST00012'] = dict(title='另一盆花',tags=[])
        sync._replace(self.path,json.dumps(changed).encode())
        watched.refresh(service)
        self.assertEqual(service.watched,changed)

    def test_check_receipt_before_recording_and_avoid_reupload(self):
        self.settings.write_text(json.dumps(dict(seed=self.data['seed'],source=str(self.source))))
        self.source.write_text('{"jobs":{}}')
        client = Mock()
        channel = Mock()
        out = Mock()
        out.channel.recv_exit_status.return_value = 1
        out.read.return_value = b'failure'
        client.exec_command.return_value = (channel,out,None)
        build = Mock(return_value=self.data)
        with self.assertRaises(RuntimeError):sync.publish(client,self.settings,build)
        self.assertFalse((self.dir/'watched-sync-state.json').exists())
        out.channel.recv_exit_status.return_value = 0
        out.read.return_value = b'updated'
        self.assertEqual(sync.publish(client,self.settings,build),'updated')
        self.assertEqual(self.accept(body=channel.write.call_args.args[0]),'updated')
        self.assertEqual(sync.publish(client,self.settings,build),'unchanged')
        self.assertEqual(build.call_count,2)
        self.source.write_text('{"jobs":{}, "extra":true}')
        self.assertEqual(sync.publish(client,self.settings,build),'unchanged')
        self.assertEqual(build.call_count,3)
        self.assertEqual(client.exec_command.call_count,2)
        client.exec_command.assert_called_with('backup-export',timeout=25)
