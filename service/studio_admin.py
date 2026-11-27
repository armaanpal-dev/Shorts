"""Owner-only CLI: python -m service.studio_admin grant you@example.com."""
import sys
from pathlib import Path
from service.local import load_config
from service.studio_runtime import configure

if __name__ == '__main__':
    if (Path(__file__).resolve().parents[1] / '.env.local').is_file():
        load_config()
    configure()
    from studio.admin import _cli
    raise SystemExit(_cli(sys.argv[1:]))
