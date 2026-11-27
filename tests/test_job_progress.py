import json
import subprocess
import time
import unittest
from unittest.mock import patch
import engine
from service.job_progress import Progress
from service.store import JobCancelled
from tests import test_service


class ProgressTests(unittest.TestCase):
    setUp=test_service.HostedTests.setUp
    request=test_service.HostedTests.request

    def test_slow_database_check_does_not_immediately_repeat(self):
        clock=[0]
        calls=[]
        class SlowStore:
            def check_processing(self,*args):
                calls.append(args);clock[0]+=2
        tracker=Progress(SlowStore(),'job','worker')
        with patch('service.job_progress.time.monotonic',side_effect=lambda:clock[0]):
            tracker.check(force=True)
            tracker.check()
        self.assertEqual(len(calls),1)

    def job(self,automatic=False):
        options=dict(self.options)
        if automatic: options['automatic_upload']={'channel_id':'UCtest'}
        job,token=self.store.submit(options,'progress-test')
        return job,token

    def test_stop_is_authorized_and_only_stops_the_selected_queued_job(self):
        a,token=self.job(True);b,_=self.job()
        path=f'/api/jobs/{a}/cancel'
        self.assertEqual(self.request(path,'POST',{},'wrong')['code'],404)
        result=self.request(path,'POST',{},token)
        self.assertEqual(json.loads(result['body'])['status'],'cancelled')
        self.assertEqual(self.store.claim('worker')['id'],b)
        self.assertFalse(self.app.automatic.status(a)['enabled'])

    def test_cancel_preserves_percentages_and_prevents_a_late_success(self):
        job,token=self.job(True);self.store.claim('worker')
        progress=Progress(self.store,job,'worker')
        progress.set(4,37,estimated=True,force=True)
        progress.set(4,12,estimated=True,force=True)
        result=self.request('/api/jobs/'+job,token=token)
        saved=json.loads(result['body'])['progress']
        self.assertEqual(saved['percentages'][:5],[100,100,100,100,37])
        self.assertTrue(saved['estimated'][4])
        self.store.cancel(job)
        with self.assertRaises(JobCancelled): progress.check(force=True)
        self.store.finish(job,'worker',{'source':{'title':'Too late'},'clips':[]})
        public=json.loads(self.request('/api/jobs/'+job,token=token)['body'])
        self.assertEqual(public['status'],'cancelled');self.assertIsNone(public['result'])
        self.assertEqual(public['progress']['percentages'][4],37)

    def test_completed_job_is_not_reclassified_as_cancelled(self):
        job,_=self.job(True);self.store.claim('worker');self.store.finish(job,'worker',{'clips':[]})
        self.assertEqual(self.store.cancel(job)['status'],'complete')
        self.assertFalse(self.app.automatic.status(job)['enabled'])

    def test_real_media_reports_processed_duration(self):
        events=[]
        class Control:
            def check(self): pass
            def event(self,kind,value,estimated): events.append((kind,value))
        with engine.processing_control(Control()):
            engine.run_media(['-f','lavfi','-i','color=c=black:s=32x32:r=10:d=2','-f','null','-'])
        self.assertTrue(any(kind=='media_seconds' and value>=1 for kind,value in events),events)

    def test_stop_kills_an_active_media_process(self):
        processes=[];native=subprocess.Popen
        def capture(*args,**kwargs):
            process=native(*args,**kwargs);processes.append(process);return process
        class Control:
            calls=0
            def check(self):
                self.calls+=1
                if self.calls>=3: raise JobCancelled('Stopped')
            def event(self,*args): pass
        started=time.monotonic()
        with patch('engine.subprocess.Popen',side_effect=capture),engine.processing_control(Control()):
            with self.assertRaises(JobCancelled):
                engine.run_media(['-re','-f','lavfi','-i','color=c=black:s=32x32:r=10:d=30','-f','null','-'])
        self.assertLess(time.monotonic()-started,5)
        self.assertTrue(processes);self.assertIsNotNone(processes[0].poll())


if __name__=='__main__': unittest.main()
