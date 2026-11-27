"""Set public routing without overwriting an existing server's secrets/settings."""
import argparse
import re
from pathlib import Path
from urllib.parse import urlsplit


def configure(root, hostname, origin):
    if len(hostname)>253 or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?',hostname) or '.' not in hostname or '..' in hostname:
        raise ValueError('Use a DNS hostname without a scheme, port, path, or wildcard.')
    parsed=urlsplit(origin)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ('','/') or parsed.query or parsed.fragment:
        raise ValueError('Website origin must be an HTTPS origin without a path or credentials.')
    root=Path(root)
    path=root/'.env'
    template=path if path.exists() else root/'deploy/oracle/settings.env.example'
    rows=template.read_text(encoding='utf-8').splitlines()
    updates={'API_DOMAIN':hostname,'ALLOWED_ORIGINS':origin.rstrip('/'),'TRUST_PROXY':'true'}
    out=[]
    for line in rows:
        key=line.partition('=')[0].strip()
        if key in updates:
            out.append(key+'='+updates.pop(key))
        else:out.append(line)
    out.extend(k+'='+v for k,v in updates.items())
    path.write_text('\n'.join(out)+'\n',encoding='utf-8')
    path.chmod(0o600)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--hostname',required=True)
    parser.add_argument('--origin',default='https://shortlist-shorts.vercel.app')
    args=parser.parse_args()
    configure(Path(__file__).resolve().parents[2],args.hostname,args.origin)
