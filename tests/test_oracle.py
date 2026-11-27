import importlib.util
import tempfile
import unittest
from pathlib import Path

spec=importlib.util.spec_from_file_location('oracle_configure',Path(__file__).resolve().parents[1]/'deploy/oracle/configure.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


class OracleConfigurationTests(unittest.TestCase):
    def test_updates_routing_and_preserves_server_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'.env').write_text('GROQ_API_KEY=keep-this\nMAX_QUEUE=2\nAPI_DOMAIN=old.example.com\n',encoding='utf-8')
            module.configure(root,'api.example.com','https://shortlist-shorts.vercel.app/')
            data=(root/'.env').read_text()
            self.assertIn('GROQ_API_KEY=keep-this',data)
            self.assertIn('MAX_QUEUE=2',data)
            self.assertIn('API_DOMAIN=api.example.com',data)
            self.assertIn('ALLOWED_ORIGINS=https://shortlist-shorts.vercel.app\n',data)

    def test_rejects_bad_hostnames_and_origins_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            for hostname,origin in [('api.example.com;command','https://site.example.com'),('https://api.example.com','https://site.example.com'),
                                    ('api.example.com','http://site.example.com'),('api.example.com','https://user:secret@site.example.com')]:
                with self.assertRaises(ValueError):module.configure(tmp,hostname,origin)
            self.assertFalse((Path(tmp)/'.env').exists())


if __name__=='__main__':unittest.main()
