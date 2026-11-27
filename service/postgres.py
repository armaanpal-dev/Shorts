"""PostgreSQL adapter for the small SQL surface used by the existing queue."""
import os
import re
from contextlib import contextmanager


class Row(dict):
    def __getitem__(self, key):
        return list(self.values())[key] if isinstance(key,int) else super().__getitem__(key)


def row_factory(cursor):
    names=[column.name for column in cursor.description] if cursor.description else []
    return lambda values: Row(zip(names,values))


class Cursor:
    def __init__(self, cursor):
        self.cursor=cursor
        self.rowcount=cursor.rowcount
        self.names=[column[0] for column in (cursor.description or [])]

    def fetchone(self):
        values=self.cursor.fetchone()
        return Row(zip(self.names,values)) if values is not None else None

    def fetchall(self):
        return [Row(zip(self.names,values)) for values in self.cursor.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class Connection:
    def __init__(self, native):
        self.native=native

    def execute(self, sql, parameters=()):
        cursor=self.native.cursor()
        cursor.execute(sql,parameters)
        return Cursor(cursor)

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        try:
            self.native.rollback() if kind else self.native.commit()
        finally:
            self.native.close()


def schema_name():
    name=os.getenv('DATABASE_SCHEMA','shortlist')
    if not re.fullmatch(r'[a-z][a-z0-9_]{0,62}',name):
        raise ValueError('DATABASE_SCHEMA must be a lowercase PostgreSQL schema name.')
    return name


def translate(sql):
    text=sql.strip()
    if text.upper()=='BEGIN IMMEDIATE':
        return 'SELECT pg_advisory_xact_lock(736467215)', ()
    if re.match(r'INSERT\s+OR\s+REPLACE\s+INTO',text,re.I):
        match=re.match(r'INSERT\s+OR\s+REPLACE\s+INTO\s+(\w+)\s*\(([^)]+)\)',text,re.I)
        if not match:
            raise ValueError('Unsupported upsert in PostgreSQL adapter.')
        table=match[1]
        columns=[name.strip() for name in match[2].split(',')]
        keys={'heartbeat':['name'],'research_cache':['key'],'youtube_uploads':['job','clip','channel']}[table]
        text=re.sub(r'INSERT\s+OR\s+REPLACE\s+INTO','INSERT INTO',text,count=1,flags=re.I)
        updates=','.join(f'{name}=EXCLUDED.{name}' for name in columns if name not in keys)
        if table=='youtube_uploads':
            updates+=',actual_privacy=NULL,actual_publish_at=NULL'
        text+=f" ON CONFLICT ({','.join(keys)}) DO UPDATE SET {updates}"
    elif re.match(r'INSERT\s+OR\s+IGNORE\s+INTO',text,re.I):
        text=re.sub(r'INSERT\s+OR\s+IGNORE\s+INTO','INSERT INTO',text,count=1,flags=re.I)+' ON CONFLICT DO NOTHING'
    if text.upper().startswith('CREATE TABLE'):
        text=re.sub(r'\bREAL\b','DOUBLE PRECISION',text,flags=re.I)
    return text.replace('?','%s'), None


class Database:
    def __init__(self, connection):
        self.connection=connection

    def execute(self, sql, parameters=()):
        translated, replacement=translate(sql)
        return self.connection.execute(translated,parameters if replacement is None else replacement)

    def executescript(self, script):
        for sql in script.split(';'):
            if not sql.strip() or sql.strip().upper().startswith('PRAGMA'):
                continue
            self.execute(sql)
            match=re.match(r'\s*CREATE TABLE IF NOT EXISTS\s+(\w+)',sql,re.I)
            if match:
                self.connection.execute(f'ALTER TABLE {match[1]} ENABLE ROW LEVEL SECURITY')

    def column_names(self, table):
        return {row[0] for row in self.connection.execute('SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s',(schema_name(),table))}


def raw_connection(url):
    import ssl
    import socket
    from pathlib import Path
    from urllib.parse import urlsplit,unquote
    import pg8000.dbapi
    parts=urlsplit(url)
    if parts.scheme not in ('postgres','postgresql') or not parts.hostname:
        raise ValueError('Invalid PostgreSQL connection configuration.')
    ca=Path(__file__).resolve().parent/'certs'/'supabase-ca.crt'
    context=ssl.create_default_context(cafile=str(ca)) if parts.hostname.endswith('.supabase.com') else ssl.create_default_context()
    socket_connection=socket.create_connection((parts.hostname,parts.port or 5432),timeout=10)
    try:
        native=pg8000.dbapi.connect(user=unquote(parts.username or ''),password=unquote(parts.password or ''),
            database=parts.path.strip('/') or 'postgres',host=parts.hostname,port=parts.port or 5432,
            ssl_context=context,sock=socket_connection,timeout=20,application_name='shortlist')
    except Exception:
        socket_connection.close()
        raise
    return Connection(native)


def initialize(url):
    name=schema_name()
    with raw_connection(url) as connection:
        connection.execute('SELECT pg_advisory_xact_lock(736467214)')
        connection.execute(f'CREATE SCHEMA IF NOT EXISTS {name}')
        connection.execute(f'REVOKE ALL ON SCHEMA {name} FROM PUBLIC')


@contextmanager
def connect(url):
    with raw_connection(url) as connection:
        connection.execute(f'SET search_path TO {schema_name()}, public')
        connection.execute("SET statement_timeout='20000'")
        connection.execute("SET lock_timeout='10000'")
        yield Database(connection)
