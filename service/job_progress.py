"""Persist measured stage progress; cancellation checks are shared by media work."""
import time


class Progress:
    def __init__(self,store,job,owner):
        self.store,self.job,self.owner=store,job,owner
        self.values=[0]*6;self.estimates=[False]*6;self.stage=0
        self.last_save=0;self.last_check=0;self.message=None
        self.duration=0;self.clip_duration=0;self.clip_index=0;self.clip_count=1
        self.media_kind='extract'
        self.total=5

    def check(self,force=False):
        now=time.monotonic()
        if force or now-self.last_check>=1:
            self.store.check_processing(self.job,self.owner);self.last_check=time.monotonic()

    def set(self,stage,percent,message=None,estimated=False,force=False):
        self.check(force)
        if stage<self.stage: return
        changed=stage!=self.stage or message is not None and message!=self.message
        if stage>self.stage:
            for i in range(stage): self.values[i]=100;self.estimates[i]=False
        self.stage=stage;self.values[stage]=max(self.values[stage],min(100,max(0,int(percent))))
        self.estimates[stage]=bool(estimated)
        now=time.monotonic()
        if force or changed or now-self.last_save>=1:
            if message is not None: self.store.progress(self.job,self.owner,message);self.message=message
            self.store.save_progress(self.job,self.owner,{'current':stage,'total':self.total,'percentages':self.values,'estimated':self.estimates})
            self.last_save=time.monotonic()

    def message_update(self,message):
        self.check()
        self.set(self.stage,self.values[self.stage],message,self.estimates[self.stage])

    def event(self,kind,value,estimated=False):
        self.check()
        if kind=='download': self.set(0,min(95,value),estimated=estimated)
        elif kind=='transcribe': self.set(1,10+value*.9,estimated=estimated)
        elif kind=='highlights': self.set(2,value,estimated=True)
        elif kind=='media_seconds':
            if self.media_kind=='render' and self.clip_duration:
                self.set(4,100*(self.clip_index+min(.99,value/self.clip_duration))/self.clip_count)
            elif self.stage==1 and self.duration: self.set(1,min(10,value/self.duration*10))
