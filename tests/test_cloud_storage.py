import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from service import cloud_storage
from service.worker import cleanup
from tests import test_service


class CloudStorageTests(unittest.TestCase):
    setUp=test_service.HostedTests.setUp
    request=test_service.HostedTests.request
    submit=test_service.HostedTests.submit
    complete=test_service.HostedTests.complete

    def saved_project(self):
        project=self.submit()
        self.complete(project)
        entry={'object':f"projects/{project['id']}/short-1/short.mp4",'size':10,'sha256':hashlib.sha256(b'0123456789').hexdigest()}
        with self.store.connect() as db:
            db.execute('INSERT INTO project_storage VALUES(?,?,?,?)',(project['id'],json.dumps({'short-1/short.mp4':entry}),time.time()-100000,0))
        return project

    @patch('service.cloud_storage.Storage')
    def test_cloud_download_is_private_and_legacy_download_does_not_upload(self, storage):
        project=self.saved_project()
        storage.return_value.signed_url.return_value='https://test.supabase.co/storage/v1/object/sign/test?token=short-lived'
        path=f"/api/jobs/{project['id']}/clips/0/video"
        self.assertEqual(self.request(path,token='wrong')['code'],404)
        storage.return_value.signed_url.assert_not_called()
        result=self.request(path,token=project['token'])
        self.assertEqual(result['code'],302)
        self.assertIn('token=short-lived',result['headers']['Location'])
        with self.store.connect() as db: db.execute('DELETE FROM project_storage')
        storage.reset_mock()
        self.assertEqual(self.request(path,token=project['token'])['code'],200)
        storage.assert_not_called()

    def test_local_cleanup_keeps_cloud_records_and_account_summary(self):
        project=self.saved_project()
        self.app.accounts.link(project['id'],project['token'],'UCtest')
        with self.store.connect() as db:
            db.execute('UPDATE jobs SET updated=?,created=? WHERE id=?',(time.time()-200000,time.time()-200000,project['id']))
        cleanup(self.store)
        self.assertEqual(self.store.authorized(project['id'],project['token'])['status'],'complete')
        self.assertFalse((self.store.root/project['id']).exists())
        data=self.app.accounts.history({'channel':{'id':'UCtest','title':'Test'},'expires_at':time.time()+300},[])
        self.assertTrue(data['projects'][0]['media_available'])
        self.assertEqual(data['projects'][0]['storage_backend'],'supabase')

    @patch('service.cloud_storage.Storage')
    def test_new_output_upload_records_manifest_and_checks_restore_integrity(self, storage):
        project=self.submit()
        folder=self.complete(project)
        storage.return_value.request.return_value=(200,{})
        entries=cloud_storage.upload_clip(self.store,project['id'],0)
        self.assertIn('short-1/short.mp4',entries)
        self.assertIn('short-1/short-package.zip',entries)
        self.assertTrue(all(call.args[0]=='POST' for call in storage.return_value.request.call_args_list))
        (folder/'short.mp4').unlink()
        def download(*args,**kwargs):
            Path(kwargs['output']).write_bytes(b'corrupt')
            return 200,{}
        storage.return_value.request.side_effect=download
        with self.assertRaises(cloud_storage.StorageError):
            cloud_storage.restore_clip(self.store,project['id'],0)
        self.assertFalse((folder/'short.mp4').exists())
        self.assertFalse((folder/'short.mp4.cloud-download').exists())

    def test_signed_paths_and_bucket_privacy_are_validated(self):
        with patch.dict(os.environ,{'SUPABASE_URL':'https://test.supabase.co','SUPABASE_SECRET_KEY':'sb_secret_test'}):
            storage=cloud_storage.Storage()
            with self.assertRaises(cloud_storage.StorageError): storage.signed_url('../other-user/video.mp4')
            with patch.object(storage,'request',return_value=(200,{'public':True})):
                with self.assertRaises(cloud_storage.StorageError): storage.ensure_bucket()


if __name__=='__main__':
    unittest.main()
