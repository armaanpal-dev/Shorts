"""Copy existing SQLite records to the app's private PostgreSQL schema; never uploads files."""
import argparse
import json
import os
import sqlite3
import time
from pathlib import Path

from service.api import API
from service.local import load_config

TABLES=('jobs','research_cache','research_requests','channel_accounts','account_projects','account_project_access','youtube_uploads','project_storage')


def migrate(source, store):
    source=Path(source).resolve()
    if store.backend!='postgres': raise ValueError('Configure the PostgreSQL destination before migrating.')
    original=sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)
    original.row_factory=sqlite3.Row
    try:
        present={row[0] for row in original.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        with store.connect() as target:
            target.executescript('CREATE TABLE IF NOT EXISTS app_migrations(id TEXT PRIMARY KEY,created REAL NOT NULL,details TEXT NOT NULL);')
            target.execute('BEGIN IMMEDIATE')
            previous=target.execute('SELECT details FROM app_migrations WHERE id=?',('sqlite-initial-v1',)).fetchone()
            if previous: return {'already_migrated':True,'counts':json.loads(previous[0])}
            if any(target.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in TABLES):
                raise ValueError('The destination already contains records. Migration stopped without overwriting them.')
            counts={}
            for table in TABLES:
                rows=original.execute(f'SELECT * FROM {table}').fetchall() if table in present else []
                columns=[row[1] for row in original.execute(f'PRAGMA table_info({table})')] if table in present else []
                for row in rows:
                    target.execute(f"INSERT INTO {table} ({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",tuple(row))
                count=target.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                if count!=len(rows): raise ValueError('Migration row counts did not match; transaction rolled back.')
                counts[table]=count
            target.execute('INSERT INTO app_migrations VALUES(?,?,?)',('sqlite-initial-v1',time.time(),json.dumps(counts)))
            return {'already_migrated':False,'counts':counts}
    finally:
        original.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',required=True)
    args=parser.parse_args()
    load_config()
    # Enabling this process does not alter the running service or its config.
    os.environ['DATABASE_URL_FILE']='.local-services/supabase-database.secret'
    os.environ['DATABASE_SCHEMA']='shortlist'
    app=API(os.getenv('DATA_DIR','data'))
    print(json.dumps(migrate(args.source,app.store)))


if __name__=='__main__':
    main()
