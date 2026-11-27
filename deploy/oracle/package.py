"""Build a source-only Oracle deployment archive without local secrets or media."""
import tarfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
INPUTS=('engine.py','requirements-web.txt','requirements-studio.txt','vendor/peakcut','Dockerfile','.dockerignore','compose.yaml',
        'compose.public.yaml','compose.oracle.yaml','Caddyfile','service','web','deploy/oracle')


def package(root=ROOT):
    root=Path(root)
    destination=root/'.local-services/shortlist-oracle.tar.gz'
    destination.parent.mkdir(parents=True,exist_ok=True)
    def include(info):
        parts=Path(info.name).parts
        if '__pycache__' in parts or info.name.endswith('.pyc') or Path(info.name).name in ('.env','.env.local'):
            return None
        if info.issym() or info.islnk():
            raise ValueError('Deployment archives must not contain symbolic links.')
        return info
    with tarfile.open(destination,'w:gz') as archive:
        for name in INPUTS:
            archive.add(root/name,arcname=name,filter=include)
    return destination


if __name__=='__main__':
    print('Deployment archive:',package())
    print('Source/templates only; no local secrets, keys, data or Python environments.')
