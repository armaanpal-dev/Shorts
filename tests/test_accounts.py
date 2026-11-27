import json
import time
import unittest
from unittest.mock import patch

from service.api import API
from service.worker import cleanup
from tests import test_service


class AccountTests(unittest.TestCase):
    setUp = test_service.HostedTests.setUp
    request = test_service.HostedTests.request
    submit = test_service.HostedTests.submit
    complete = test_service.HostedTests.complete

    def connection(self, channel_id='UCaccount'):
        with patch('service.youtube.channel', return_value={'id':channel_id,'title':'Test Creator','handle':'@creator','thumbnail':''}):
            return self.app.youtube_connections.create('account-test-google-token',3600)

    def history(self, connection, projects=None):
        result=self.request('/api/account','POST',{'connection_id':connection['connection_id'],'projects':projects or []})
        self.assertEqual(result['code'],200,result)
        return json.loads(result['body'])

    def test_account_isolation_and_scoped_project_download_access(self):
        project=self.submit()
        self.complete(project)
        a,b=self.connection(),self.connection('UCother')
        result=self.history(a,[project])
        self.assertEqual(result['stats']['shorts'],1)
        access=result['projects'][0]['access_token']
        self.assertNotEqual(access,project['token'])
        self.assertNotIn('account-test-google-token',json.dumps(result))
        self.assertEqual(self.request('/api/jobs/'+project['id'],token=access)['code'],200)
        self.assertEqual(self.history(b,[project])['projects'],[])
        other=self.submit()
        self.assertEqual(self.request('/api/jobs/'+other['id'],token=access)['code'],404)
        with self.store.connect() as db:
            stored=db.execute('SELECT token_hash FROM account_project_access').fetchall()
            self.assertTrue(all(row[0]!=access for row in stored))
        self.app.youtube_connections.rows[a['connection_id']]['expires_at']=0
        self.assertEqual(self.request('/api/account','POST',{'connection_id':a['connection_id']})['code'],410)

    def test_connected_creation_links_all_clips_and_saves_only_selected_upload(self):
        connection=self.connection()
        self.store.beat('worker')
        response=self.request('/api/jobs','POST',{**self.options,'connection_id':connection['connection_id']})
        project=json.loads(response['body'])
        self.complete(project)
        with self.store.connect() as db:
            result=json.loads(db.execute('SELECT result FROM jobs WHERE id=?',(project['id'],)).fetchone()[0])
        result['clips']=[{**result['clips'][0],'metadata':{**result['clips'][0]['metadata'],'title':f'Short {i+1}'}} for i in range(3)]
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET status='processing' WHERE id=?",(project['id'],))
        self.store.finish(project['id'],'worker',result=result)
        with self.store.connect() as db:
            db.execute('''INSERT INTO youtube_uploads(job,clip,channel,status,message,video_id,updated,metadata,privacy,made_for_kids)
                VALUES(?,?,?,?,?,?,?,?,?,?)''',(project['id'],1,'UCaccount','complete','Uploaded','abcdefghijk',time.time(),json.dumps(result['clips'][1]['metadata']),'private',0))
        result=self.history(connection)
        self.assertEqual(result['stats'],{'projects':1,'shorts':3,'uploaded':1})
        self.assertEqual(result['uploads'][0]['metadata']['title'],'Short 2')
        self.assertEqual(result['uploads'][0]['privacy'],'private')

    def test_history_survives_media_cleanup_and_service_restart(self):
        project=self.submit()
        self.complete(project)
        self.history(self.connection(),[project])
        with self.store.connect() as db:
            db.execute('UPDATE jobs SET created=?,updated=? WHERE id=?',(time.time()-200000,time.time()-200000,project['id']))
            db.execute('UPDATE account_projects SET available_until=0 WHERE job=?',(project['id'],))
        cleanup(self.store)
        self.app=API(self.tmp.name)
        history=self.history(self.connection())
        self.assertEqual(history['stats']['shorts'],1)
        self.assertFalse(history['projects'][0]['media_available'])
        self.assertIsNone(history['projects'][0]['access_token'])
        self.assertEqual(history['projects'][0]['clips'][0]['metadata']['title'], 'Why does this useful test show how the service works?')

    def test_invalid_import_and_missing_session_are_rejected(self):
        self.assertEqual(self.request('/api/account','POST',{})['code'],410)
        connection=self.connection()
        self.assertEqual(self.request('/api/account','POST',{'connection_id':connection['connection_id'],'projects':[{'id':'bad','token':'bad'}]})['code'],400)
        project=self.submit()
        self.assertEqual(self.history(connection,[{**project,'token':'incorrect'}])['projects'],[])


if __name__=='__main__':
    unittest.main()
