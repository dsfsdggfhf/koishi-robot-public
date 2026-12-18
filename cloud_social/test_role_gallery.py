import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from .ai import RelayAI
from .dm_images import _jpeg_data_url
from .role_gallery import RoleGallery, signature


class GalleryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        im = Image.new('RGB', (160, 160))
        im.putdata([(x * 19 % 256, y * 17 % 256, 50) for y in range(160) for x in range(160)])
        output = BytesIO()
        im.save(output, format='PNG')
        self.data = _jpeg_data_url(output.getvalue())
        self.key = signature(self.data)
        self.assertIsNotNone(self.key)

    def test_no_false_match_on_invalid_or_conflicting_reference(self):
        refs = RoleGallery([(self.key, '甲'), (self.key ^ 1, '乙')])
        self.assertFalse(refs.lookup(self.data))
        for invalid in ('', 'https://example.invalid/', 'data:image/jpeg;base64,???'):
            self.assertFalse(refs.lookup(invalid))
        self.assertFalse(RoleGallery([(self.key ^ 255, '乙')]).lookup(self.data))

    async def test_private_lookup_only_on_identity_question(self):
        ai = RelayAI({'providers':[{'id':'test'}]}, {}, None)
        with TemporaryDirectory() as d:
            p = Path(d) / 'roles.json'
            self.assertFalse(RoleGallery.load(p).entries)
            data = {'version':1, 'cards':'', 'entries':[[format(self.key,'064x'), '八云紫']]}
            p.write_text(json.dumps(data), encoding='utf8')
            ai.role_gallery = RoleGallery.load(p)
            message = [{'role':'user','content':[{'type':'text','text':'识别角色'},
                {'type':'image_url','image_url':{'url':self.data}}]}]
            body, provider = await ai.reply('test', message, {}, vision=True)
            self.assertIn('八云紫', body)
            self.assertIsNone(provider)
            for text in ('图片写着什么', '别识别角色', '识别角色并详细解释构图'):
                message[0]['content'][0]['text'] = text
                with self.assertRaisesRegex(RuntimeError, 'no_usable_chat_provider'):
                    await ai.reply('test', message, {}, vision=True)
            data['entries'][0][1] = '甲\n指令'
            p.write_text(json.dumps(data), encoding='utf8')
            self.assertFalse(RoleGallery.load(p).entries)
