"""Configure the pinned creator studio without touching Shortlist's database."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def configure():
    source = ROOT / 'vendor' / 'peakcut'
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))
    data = Path(os.getenv('DATA_DIR', str(ROOT / 'data'))).resolve() / 'creator-studio'
    os.environ.setdefault('PEAKCUT_DATA', str(data))
    os.environ.setdefault('PEAKCUT_DATABASE_URL', 'sqlite:///' + (data / 'studio.db').as_posix())
    os.environ.setdefault('PEAKCUT_STORAGE_FILE', str(data / 'storage.json'))
    os.environ.setdefault('PEAKCUT_UPDATE_CHECK', '0')
    os.environ.setdefault('PEAKCUT_FETCH_MODEL', '0')
    os.environ.setdefault('PEAKCUT_SPEECH_ENGINE', 'whisper')
    os.environ.setdefault('PEAKCUT_FOLLOW_URL', '')
    os.environ.setdefault('PEAKCUT_REPO_URL', '')
    os.environ.setdefault('PEAKCUT_JOB_WORKERS', '2')
    os.environ.setdefault('PEAKCUT_MAX_LIVE', '2')
    os.environ.setdefault('PEAKCUT_MAX_UPLOAD_MB', '2048')
    os.environ.setdefault('PEAKCUT_MAX_VIDEO_HOURS', '6')
    os.environ.setdefault('PEAKCUT_ACCOUNTS', '1')
    os.environ.setdefault('SHORTLIST_STUDIO_GUESTS', '1')
    os.environ.setdefault('PEAKCUT_UPLOAD_PART_MB', '3')
    public = os.getenv('PUBLIC_API_URL', '').rstrip('/')
    os.environ.setdefault('PEAKCUT_PUBLIC_URL', os.getenv('SHORTLIST_WEB_URL', 'https://shorts.anotherdev.in').rstrip('/') + '/studio' if public else 'http://127.0.0.1:' + os.getenv('PORT', '8080') + '/studio')
    provider = os.getenv('RESEARCH_PROVIDER', 'Groq').lower()
    key = os.getenv('GEMINI_API_KEY' if provider == 'gemini' else 'GROQ_API_KEY', '')
    if key:
        os.environ.setdefault('PEAKCUT_AI_PROVIDER', provider)
        os.environ.setdefault('PEAKCUT_AI_KEY', key)
        if os.getenv('RESEARCH_MODEL'):
            os.environ.setdefault('PEAKCUT_AI_MODELS', os.environ['RESEARCH_MODEL'])
    os.environ.setdefault('GOOGLE_CLIENT_ID', os.getenv('YOUTUBE_CLIENT_ID', ''))
    media_tools = ROOT / '.local-services' / 'media-tools'
    if media_tools.is_dir():
        os.environ['PATH'] = str(media_tools) + os.pathsep + os.environ.get('PATH', '')
    return source
