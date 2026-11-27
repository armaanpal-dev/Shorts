"""Install FFmpeg/FFprobe inside this workspace on Windows; preserve system tools."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / '.local-services' / 'media-tools'
URL = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'


def install(archive=None):
    if shutil.which('ffmpeg') and shutil.which('ffprobe'):
        print('FFmpeg and FFprobe are available on PATH.')
        return
    if all((DEST / name).is_file() for name in ('ffmpeg.exe','ffprobe.exe')):
        print('Workspace FFmpeg and FFprobe are ready.')
        return
    if sys.platform != 'win32':
        raise RuntimeError('Install ffmpeg and ffprobe with your system package manager, or use the Docker image.')
    DEST.mkdir(parents=True, exist_ok=True)
    source = Path(archive) if archive else DEST.parent / 'ffmpeg-essentials.zip'
    if not archive:
        print('Downloading FFmpeg essentials from gyan.dev (about 115 MB)...', flush=True)
        subprocess.run(['curl.exe','--fail','--location','--retry','3','--output',str(source),URL], check=True)
    with zipfile.ZipFile(source) as bundle:
        for name in ('ffmpeg.exe','ffprobe.exe'):
            members = [m for m in bundle.infolist() if Path(m.filename).name == name and not m.is_dir()]
            if len(members) != 1:
                raise RuntimeError('The FFmpeg archive did not contain the expected binaries.')
            temporary = DEST / (name + '.tmp')
            with bundle.open(members[0]) as inp, temporary.open('wb') as output:
                shutil.copyfileobj(inp, output)
            temporary.replace(DEST / name)
    print('FFmpeg and FFprobe installed in ' + str(DEST))


if __name__ == '__main__':
    install(sys.argv[1] if len(sys.argv) > 1 else None)
