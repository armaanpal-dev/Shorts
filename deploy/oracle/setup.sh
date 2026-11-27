#!/usr/bin/env bash
# Run on an existing Ubuntu 24.04 / 22.04 Always Free VM, not on Windows.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
api_hostname="${1:?Usage: bash deploy/oracle/setup.sh api.example.com [https://website.vercel.app]}"
website_origin="${2:-https://shortlist-shorts.vercel.app}"
source /etc/os-release
if [[ "$ID" != ubuntu || ( "$VERSION_ID" != 24.04 && "$VERSION_ID" != 22.04 ) ]]; then
  echo 'This setup supports Ubuntu 24.04 or 22.04 only.' >&2
  exit 1
fi
if ! command -v python3 >/dev/null; then
  sudo apt-get update
  sudo apt-get install -y python3
fi
python3 deploy/oracle/configure.py --hostname "$api_hostname" --origin "$website_origin"
if ! command -v docker >/dev/null; then
  sudo apt-get update
  sudo apt-get install -y ca-certificates curl
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  docker_arch="$(dpkg --print-architecture)"
  ubuntu_codename="${UBUNTU_CODENAME:-$VERSION_CODENAME}"
  printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu %s stable\n' "$docker_arch" "$ubuntu_codename" | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update
  sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
sudo docker compose version
sudo systemctl enable --now docker
compose=(sudo docker compose -f compose.yaml -f compose.public.yaml -f compose.oracle.yaml)
"${compose[@]}" config --quiet
"${compose[@]}" build api
echo 'Checking ARM CPU support and downloading the base speech model. This can take a few minutes.'
"${compose[@]}" run --rm --no-deps worker python -c 'import ctranslate2; from faster_whisper import WhisperModel; print("CPU compute types:", ctranslate2.get_supported_compute_types("cpu")); WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=2); print("Speech model ready")'
"${compose[@]}" up --no-build -d
python3 - <<'PY'
import json,time,urllib.request
for attempt in range(90):
    try:
        with urllib.request.urlopen('http://127.0.0.1:8080/api/health',timeout=5) as r:
            if json.load(r).get('worker_online'):
                print('Local API and worker are healthy.')
                break
    except (OSError,ValueError):
        pass
    time.sleep(2)
else:
    raise SystemExit('Worker did not become healthy. Run: sudo docker compose logs worker')
PY
printf '\nServer started. Verify public HTTPS next: https://%s/api/health\n' "$api_hostname"
echo 'Vercel must be updated only after that public endpoint works.'
echo 'If HTTPS fails, check DNS, Oracle ingress rules, host firewall and Caddy logs. No firewall rules were erased by this script.'
