import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

from service.store import Store


class AnalysisRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {'DATA_DIR':temp.name, 'DATABASE_URL':'', 'DATABASE_URL_FILE':'', 'MAX_QUEUE':'10'})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(temp.name)
        options = {'url':'https://youtu.be/7MObCvQKjd8','mode':'recommend'}
        self.job, _ = self.store.submit(options, 'recovery-test')
        self.store.claim('stopped-worker')

    def recover(self, video='7MObCvQKjd8'):
        with patch('service.local.load_config', return_value=8080), patch('sys.argv', ['retry-analysis.py', self.job, video]):
            runpy.run_path(str(Path(__file__).resolve().parents[1]/'scripts'/'retry-analysis.py'), run_name='__main__')

    def row(self, job):
        with self.store.connect() as db:
            return dict(db.execute('SELECT * FROM jobs WHERE id=?', (job,)).fetchone())

    def test_requeues_only_the_verified_interrupted_analysis(self):
        other, _ = self.store.submit({'url':'https://youtu.be/abcdefghijk','mode':'recommend'}, 'other')
        self.store.claim('other-worker')
        self.recover()
        selected, untouched = self.row(self.job), self.row(other)
        self.assertEqual(selected['status'], 'queued')
        self.assertEqual(selected['attempts'], 0)
        self.assertIsNone(selected['owner'])
        self.assertEqual(untouched['status'], 'processing')
        self.assertEqual(untouched['owner'], 'other-worker')

    def test_rejects_a_different_video_without_changing_the_job(self):
        with self.assertRaises(SystemExit):
            self.recover('abcdefghijk')
        self.assertEqual(self.row(self.job)['owner'], 'stopped-worker')

    def test_does_not_restart_a_completed_analysis(self):
        self.store.finish(self.job, 'stopped-worker', result={'kind':'recommendations','clips':[]})
        self.recover()
        self.assertEqual(self.row(self.job)['status'], 'complete')

    def test_does_not_override_a_user_cancellation(self):
        self.store.cancel(self.job)
        self.store.finish(self.job, 'stopped-worker', error='Stopped at your request.')
        self.recover()
        self.assertEqual(self.row(self.job)['status'], 'cancelled')
