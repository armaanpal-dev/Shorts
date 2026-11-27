import hashlib
import io
import json
import os
import tempfile
import subprocess
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from service.api import API
from service.local import health, load_config, public_url, tunnel_url


class LocalSetupTests(unittest.TestCase):
    def test_new_tunnel_dns_failure_can_use_verified_https_with_public_dns(self):
        response = subprocess.CompletedProcess([], 0, b'{"worker_online":true}', b'')
        with patch('service.local.urllib.request.urlopen', side_effect=urllib.error.URLError('DNS unavailable')), \
             patch('service.local.shutil.which', return_value='curl.exe'), \
             patch('service.local.subprocess.run', return_value=response) as run:
            self.assertTrue(health('https://new-studio.trycloudflare.com')['worker_online'])
        args = run.call_args.args[0]
        self.assertIn('--doh-url', args)
        self.assertNotIn('--insecure', args)
        self.assertEqual(args[-1], 'https://new-studio.trycloudflare.com/api/health')

    def test_other_failed_origins_do_not_trigger_tunnel_dns_fallback(self):
        with patch('service.local.urllib.request.urlopen', side_effect=urllib.error.URLError('DNS unavailable')), \
             patch('service.local.subprocess.run') as run:
            with self.assertRaises(OSError):
                health('https://example.com')
        run.assert_not_called()

    def test_config_loads_values_without_executing_or_interpolating_them(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=False):
            config=Path(tmp)/'settings.env'
            config.write_text('WHISPER_MODEL=base\nGROQ_API_KEY="literal-$value"\nPORT=8181\n',encoding='utf-8')
            self.assertEqual(load_config(config),8181)
            self.assertEqual(os.environ['GROQ_API_KEY'],'literal-$value')
            config.write_text('HOME=unrelated\n',encoding='utf-8')
            with self.assertRaises(ValueError):load_config(config)

    def test_public_url_validation_and_tunnel_log_parsing(self):
        self.assertEqual(public_url('https://shortlist.example/'),'https://shortlist.example')
        for url in ['http://example.com','https://user:password@example.com','https://example.com/api','https://example.com?token=secret']:
            with self.assertRaises(ValueError):public_url(url)
        self.assertEqual(tunnel_url('INF Your tunnel: https://green-video-studio.trycloudflare.com |'),'https://green-video-studio.trycloudflare.com')
        self.assertIsNone(tunnel_url('Starting tunnel…'))

    def test_cloudflare_client_ip_is_trusted_only_from_loopback(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'TRUST_CLOUDFLARE':'true','TRUST_PROXY':'false','PER_IP_DAILY_LIMIT':'1'}):
            app=API(tmp);app.store.beat('worker')
            data=json.dumps({'url':'https://youtu.be/abcdefghijk'}).encode()
            def submit(peer,client):
                result={}
                env={'REQUEST_METHOD':'POST','PATH_INFO':'/api/jobs','REMOTE_ADDR':peer,
                     'HTTP_CF_CONNECTING_IP':client,'CONTENT_LENGTH':str(len(data)),
                     'CONTENT_TYPE':'application/json','wsgi.input':io.BytesIO(data)}
                def start(code,headers):result['status']=int(code[:3])
                b''.join(app(env,start))
                return result['status']
            self.assertEqual(submit('127.0.0.1','198.51.100.1'),202)
            self.assertEqual(submit('127.0.0.1','198.51.100.2'),202)
            self.assertEqual(submit('127.0.0.1','198.51.100.1'),429)
            self.assertEqual(submit('203.0.113.5','198.51.100.3'),202)
            self.assertEqual(submit('203.0.113.5','198.51.100.4'),429)


if __name__=='__main__':unittest.main()
