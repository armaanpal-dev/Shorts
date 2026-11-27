import os
import tempfile
import time
import unittest
from unittest.mock import patch

from service.store import Store


class WorkspaceProjectsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {'DATABASE_URL': '', 'DATABASE_URL_FILE': '', 'MAX_QUEUE': '10'})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(temp.name)
        self.job, self.token = self.store.submit({'url': 'https://youtu.be/abcdefghijk'}, 'test')

    def test_import_requires_existing_access_and_is_private(self):
        self.store.attach_workspace_projects('alice', [{'id': self.job, 'token': 'wrong'}])
        self.assertEqual(self.store.list_workspace_projects('alice'), [])
        self.store.attach_workspace_projects('alice', [{'id': self.job, 'token': self.token}])
        entries = self.store.list_workspace_projects('alice')
        self.assertEqual([p['id'] for p in entries], [self.job])
        self.assertEqual(self.store.list_workspace_projects('bob'), [])
        self.assertIsNotNone(self.store.authorized(self.job, entries[0]['token']))
        self.assertIsNotNone(self.store.authorized(self.job, self.token))

    def test_restore_issues_independent_expiring_grants_without_plaintext_storage(self):
        self.store.attach_workspace_projects('alice', [{'id': self.job, 'token': self.token}])
        first = self.store.list_workspace_projects('alice')[0]['token']
        second = self.store.list_workspace_projects('alice')[0]['token']
        self.assertNotEqual(first, second)
        self.assertIsNotNone(self.store.authorized(self.job, first))
        with self.store.connect() as db:
            rows = db.execute('SELECT token_hash FROM workspace_project_access').fetchall()
            self.assertTrue(all(row[0] not in (first, second, self.token) for row in rows))
            db.execute('UPDATE workspace_project_access SET expires=?', (time.time()-1,))
        self.assertIsNone(self.store.authorized(self.job, first))
        self.assertIsNotNone(self.store.authorized(self.job, self.token))

    def test_repeated_import_does_not_duplicate_projects(self):
        for _ in range(2):
            self.store.attach_workspace_projects('alice', [{'id': self.job, 'token': self.token}])
        self.assertEqual(len(self.store.list_workspace_projects('alice')), 1)


if __name__ == '__main__':
    unittest.main()
