"""Read credentials without echoing, verify access and save server-only configuration."""
import getpass
import os
import re
from pathlib import Path
from urllib.parse import quote

from service.secrets import save_protected,read_protected
from service.postgres import raw_connection

ROOT=Path(__file__).resolve().parents[1]


def main():
    database_file=ROOT/'.local-services/supabase-database.secret'
    storage_file=ROOT/'.local-services/supabase-storage.secret'
    if database_file.exists() and storage_file.exists():
        from urllib.parse import urlsplit,unquote
        url=read_protected(database_file)
        password=unquote(urlsplit(url).password)
        key=read_protected(storage_file)
    else:
        password=getpass.getpass('Database password (hidden): ')
        key=getpass.getpass('Supabase secret API key (hidden): ')
        url='postgresql://postgres.quqywkovayboxiochaao:'+quote(password,safe='')+'@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres'
        save_protected(database_file,url)
        save_protected(storage_file,key)
    database_ok=True
    try:
        with raw_connection(url) as db:
            db.execute('SELECT 1').fetchone()
        print('Database authentication and TLS verification successful.',flush=True)
    except Exception as error:
        detail=str(error).lower()
        reason=next((label for phrase,label in [
            ('password authentication failed','The database password was rejected.'),
            ('tenant or user not found','The pooler did not recognize this project/user.'),
            ('certificate verify failed','TLS certificate verification failed.'),
            ('timeout','The database connection timed out.'),
            ('timed out','The database connection timed out.'),
            ('could not translate host','The pooler hostname could not be resolved.'),
            ('connection refused','The database refused the network connection.')]
            if phrase in detail), type(error).__name__)
        print('Database connection failed: '+reason+' No configuration was changed.',flush=True)
        safe=str(error).replace(url,'[database URL]').replace(password,'[redacted]').replace(quote(password,safe=''),'[redacted]').replace(key,'[redacted]')
        print(re.sub(r'postgres(?:ql)?://\S+','[database URL]',safe)[:1000],flush=True)
        database_ok=False
    try:
        from service.cloud_storage import Storage,StorageError
        os.environ.update(SUPABASE_URL='https://quqywkovayboxiochaao.supabase.co',SUPABASE_SECRET_KEY=key)
        status,_=Storage().request('GET','/bucket')
        if status!=200:
            print('Storage authentication failed (HTTP '+str(status)+'). No configuration was changed.',flush=True)
            raise SystemExit(1)
        print('Supabase Storage authentication successful.',flush=True)
    except StorageError:
        print('Could not reach Supabase Storage. No configuration was changed.',flush=True)
        raise SystemExit(1)
    print('Credentials saved in ignored server-only files. Database switch is not enabled yet.',flush=True)
    if not database_ok:
        raise SystemExit(1)


if __name__=='__main__':
    main()
