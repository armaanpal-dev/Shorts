"""Private Supabase Storage for newly generated publishing files."""
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import quote,urlsplit

from service.secrets import read_protected

FILES=('short.mp4','captions.srt','metadata.json','publish.txt','short-package.zip')


class StorageError(ValueError):
    pass


def secret_key():
    key=os.getenv('SUPABASE_SECRET_KEY') or os.getenv('SUPABASE_SERVICE_ROLE_KEY')
    if key:
        return key
    file=os.getenv('SUPABASE_SECRET_KEY_FILE','')
    if file:
        path=Path(file)
        if not path.is_absolute(): path=Path(__file__).resolve().parents[1]/path
        return read_protected(path)
    return ''


def configured():
    return bool(os.getenv('SUPABASE_URL','').strip() and secret_key())


def _quoted(value):
    return '"'+str(value).replace('\\','\\\\').replace('"','\\"').replace('\r','').replace('\n','\\n')+'"'


class Storage:
    def __init__(self):
        self.base=os.getenv('SUPABASE_URL','').rstrip('/')
        parts=urlsplit(self.base)
        if parts.scheme!='https' or not parts.hostname or not parts.hostname.endswith('.supabase.co') or parts.path or parts.query or parts.fragment or parts.username:
            raise StorageError('Configure a valid Supabase project URL.')
        self.key=secret_key()
        if not self.key: raise StorageError('Configure the server-side Supabase secret API key.')
        self.bucket=os.getenv('SUPABASE_STORAGE_BUCKET','shortlist-videos')
        if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,62}',self.bucket): raise StorageError('Invalid private Storage bucket name.')

    def request(self, method, path, payload=None, source=None, output=None, content_type=None):
        url=path if path.startswith('https://') else self.base+'/storage/v1'+path
        if not url.startswith(self.base+'/storage/v1/'):
            raise StorageError('Unexpected cloud Storage destination.')
        # curl handles this Windows installation's outbound HTTPS policy. Keys
        # travel through stdin, never process arguments or browser code.
        cli=shutil.which('curl.exe') or shutil.which('curl')
        if not cli: raise StorageError('Cloud Storage needs curl installed on the processing server.')
        headers={'apikey':self.key}
        if not self.key.startswith('sb_secret_'): headers['Authorization']='Bearer '+self.key
        if content_type: headers['Content-Type']=content_type
        if source: headers['x-upsert']='true'
        if payload is not None: headers['Content-Type']='application/json'
        lines=['url = '+_quoted(url),'request = '+_quoted(method)]
        lines.extend('header = '+_quoted(name+': '+value) for name,value in headers.items())
        if payload is not None: lines.append('data = '+_quoted(json.dumps(payload)))
        if source: lines.append('upload-file = '+_quoted(Path(source).resolve()))
        with tempfile.TemporaryDirectory(prefix='shortlist-storage-') as temp:
            destination=Path(output) if output else Path(temp)/'response'
            destination.parent.mkdir(parents=True,exist_ok=True)
            try:
                result=subprocess.run([cli,'--config','-','--silent','--show-error','--connect-timeout','15','--max-time','240' if source or output else '30','--output',str(destination),'--write-out','%{http_code}'],
                    input=('\n'.join(lines)+'\n').encode(),capture_output=True,timeout=250,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            except (OSError,subprocess.TimeoutExpired):
                raise StorageError('Cloud Storage could not be reached. Your local files are kept; retry later.') from None
            if result.returncode: raise StorageError('Cloud Storage could not complete the transfer. Your local files are kept; retry later.')
            try: status=int(result.stdout.decode().strip())
            except ValueError: raise StorageError('Cloud Storage returned an invalid response.') from None
            data={}
            if not output and destination.exists() and destination.stat().st_size < 2_000_000:
                try: data=json.loads(destination.read_text(encoding='utf-8'))
                except (ValueError,UnicodeError): pass
            return status,data

    def ensure_bucket(self):
        status,data=self.request('GET','/bucket/'+self.bucket)
        if status==404 or data.get('code')=='NoSuchBucket' or str(data.get('statusCode'))=='404':
            status,data=self.request('POST','/bucket',{'id':self.bucket,'name':self.bucket,'public':False})
            if status not in (200,201,409): raise StorageError('Could not create the private Storage bucket.')
            status,data=self.request('GET','/bucket/'+self.bucket)
        if status!=200 or data.get('public') is not False:
            raise StorageError('The configured Storage bucket must exist and be private.')

    def signed_url(self, object_path, download=False):
        if not re.fullmatch(r'projects/[a-f0-9]{32}/short-\d+/(short\.mp4|captions\.srt|metadata\.json|publish\.txt|short-package\.zip)',object_path):
            raise StorageError('Invalid private file path.')
        status,data=self.request('POST',f'/object/sign/{self.bucket}/'+quote(object_path,safe='/'),{'expiresIn':600})
        signed=data.get('signedURL') or data.get('signedUrl')
        if status!=200 or not isinstance(signed,str): raise StorageError('Could not open this private cloud file. Retry later.')
        url=self.base+'/storage/v1'+signed if signed.startswith('/object/') else self.base+signed if signed.startswith('/storage/v1/') else signed
        if not url.startswith(self.base+'/storage/v1/object/sign/'+self.bucket+'/'): raise StorageError('Unexpected signed file destination.')
        if download: url+='&download='+quote(Path(object_path).name)
        return url


def manifest(store, job):
    with store.connect() as db:
        row=db.execute('SELECT manifest FROM project_storage WHERE job=?',(job,)).fetchone()
    return json.loads(row[0]) if row else None


def upload_clip(store, job, index, progress=lambda _:None, completed=None):
    if not re.fullmatch(r'[a-f0-9]{32}',job): raise StorageError('Invalid project.')
    storage=Storage()
    folder=store.root/job/f'short-{index+1}'
    entries={}
    for name in FILES:
        file=folder/name
        if not file.is_file(): continue
        object_path=f'projects/{job}/short-{index+1}/{name}'
        progress(f'Saving Short {index+1} to cloud storage: {name}…')
        mime=mimetypes.guess_type(name)[0] or 'application/octet-stream'
        status,_=storage.request('POST',f'/object/{storage.bucket}/{object_path}',source=file,content_type=mime)
        if status not in (200,201): raise StorageError('Supabase could not save a publishing file. Check Storage limits; local files are kept.')
        with file.open('rb') as data: digest=hashlib.file_digest(data,'sha256').hexdigest()
        entries[f'short-{index+1}/{name}']={'object':object_path,'size':file.stat().st_size,'sha256':digest,'content_type':mime}
        if completed: completed()
    if f'short-{index+1}/short.mp4' not in entries: raise StorageError('The rendered video is missing; no cloud project was marked ready.')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT manifest FROM project_storage WHERE job=?',(job,)).fetchone()
        saved=json.loads(row[0]) if row else {}
        saved.update(entries)
        db.execute('''INSERT INTO project_storage(job,manifest,updated,local_cleaned) VALUES(?,?,?,0)
            ON CONFLICT(job) DO UPDATE SET manifest=excluded.manifest,updated=excluded.updated,local_cleaned=0''',(job,json.dumps(saved),time.time()))
    return entries


def restore_clip(store, job, index):
    saved=manifest(store,job)
    if not saved: return False
    storage=Storage()
    folder=store.root/job/f'short-{index+1}'
    folder.mkdir(parents=True,exist_ok=True)
    downloaded=False
    for name in ('short.mp4','captions.srt'):
        entry=saved.get(f'short-{index+1}/{name}')
        target=folder/name
        if not entry or target.is_file(): continue
        temporary=folder/(name+'.cloud-download')
        try:
            status,_=storage.request('GET',storage.signed_url(entry['object']),output=temporary)
            if status!=200 or temporary.stat().st_size!=entry['size']:
                raise StorageError('Cloud file download was interrupted. Retry later.')
            with temporary.open('rb') as data: digest=hashlib.file_digest(data,'sha256').hexdigest()
            if digest!=entry['sha256']: raise StorageError('The downloaded file failed its integrity check.')
            temporary.replace(target)
            downloaded=True
        finally:
            temporary.unlink(missing_ok=True)
    if downloaded:
        with store.connect() as db:
            db.execute('UPDATE project_storage SET local_cleaned=0,updated=? WHERE job=?',(time.time(),job))
    return (folder/'short.mp4').is_file()
