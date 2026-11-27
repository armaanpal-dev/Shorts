# Deploy the public web app

The web UI is ready for Vercel. Video jobs run on a separate always-on Linux server. **Deploying only to Vercel will show the interface but will not enable generation.** The existing Streamlit desktop app remains available through `start.bat`.

To run processing on your Windows PC instead of renting a server, use `start-local-web.bat` and follow [LOCAL-HOSTING.md](LOCAL-HOSTING.md). The launcher connects the existing Vercel website automatically once the local worker and public tunnel are healthy.

## Architecture

- `web/`: responsive, static browser app. No API secrets or video processing run on Vercel.
- `service/gateway.py`: single-process ASGI gateway served by Uvicorn. It mounts the full creator studio at `/studio` and preserves `service/api.py` for research, quick Shorts, private project access and downloads. See [CREATOR-STUDIO.md](CREATOR-STUDIO.md).
- `service/worker.py`: durable job consumer that downloads, transcribes, selects, writes metadata, renders and packages Shorts.
- `service/store.py`: SQLite WAL queue and job state on persistent storage. Leases and heartbeats allow interrupted jobs to retry, with at most two attempts.
- `compose.yaml`: API + worker on one host with a shared durable `jobs` volume. Speech model files use a separate volume. Do not deploy API and worker to independent machines with unrelated disks: this configuration requires shared local storage.
- `compose.public.yaml` + `Caddyfile`: optional public HTTPS endpoint with automatic certificates.

## 1. Run the processing service

Use an always-on Linux server with Docker Compose. For a starting personal deployment, allow roughly 4 CPU cores, 8 GB RAM, and 30 GB available disk; actual needs depend on model, video length and usage. These are sizing suggestions, not guaranteed capacity. Larger local speech models need more resources. No paid API is required for local speech and extractive writing.

Copy this project to the server, then:

```sh
cp .env.example .env
```

Edit `.env`:

```dotenv
API_DOMAIN=api.your-domain.com
ALLOWED_ORIGINS=https://your-project.vercel.app
SPEECH_PROVIDER=Local
WRITING_PROVIDER=Local draft
WHISPER_MODEL=base
TRUST_PROXY=true
```

Point the API domain's DNS A/AAAA record at the server. Open incoming TCP 80 and 443. Start HTTPS, API and worker:

```sh
docker compose -f compose.yaml -f compose.public.yaml up --build -d
docker compose logs -f worker
```

The API is bound to loopback on host port 8080; Caddy exposes only HTTPS publicly. Health check:

```sh
curl https://api.your-domain.com/api/health
```

Wait until `worker_online` is `true`. First transcription downloads the configured speech model and may be slow. Containers restart after a crash or host reboot when Docker is configured to start on boot. A stopped/sleeping/free-tier server will not provide continuous processing.

For local testing without public HTTPS:

```sh
docker compose up --build -d
```

Use the local origins from `.env.example` and open http://127.0.0.1:8080. For Python development without Docker, install `requirements-studio.txt`, then run `uvicorn service.gateway:create_app --factory --port 8080` and `python -m service.worker` in separate terminals. Export environment variables in those terminals; Compose uses `env_file`. Run one gateway process so live recording and posting are not duplicated. The Windows launchers configure this automatically.

## 2. Optional free-plan AI writing/transcription

In the server's `.env`:

```dotenv
GROQ_API_KEY=your-key
SPEECH_PROVIDER=Groq
WRITING_PROVIDER=Groq
TEXT_MODEL=llama-3.3-70b-versatile
```

Restart the worker after changing settings:

```sh
docker compose up -d --force-recreate worker
```

Use a Groq free-plan account if you want free API usage. Quotas and model availability can change. The app cannot enforce your provider's billing policy. Keys stay on the processing server and are never sent to visitors. The UI discloses cloud processing. If AI writing fails, the worker uses an explicitly labeled extractive draft; speech quota failures fail the job with a retry-later message. Free-plan limits: https://console.groq.com/docs/rate-limits

Ollama writing is supported when reachable at `127.0.0.1:11434` from the worker process. In Docker, the default address refers to the worker container, not the host; use Local draft or Groq with this Compose configuration unless you adapt Ollama networking.

## 3. Deploy the frontend to Vercel

Import this repository into Vercel as a new project, using the repository root. The supplied `vercel.json` sets the build command to `node web/build.mjs` and output directory to `dist`. No frontend dependencies need installing.

Set this Vercel environment variable **before building**:

```dotenv
SHORTLIST_API_URL=https://api.your-domain.com
```

Deploy the project. Put its exact public origin in the processing server's `ALLOWED_ORIGINS`, then recreate the API container:

```sh
docker compose up -d --force-recreate api
```

List multiple allowed origins separated by commas. Vercel preview URLs must be added explicitly if you want them to access the service. Wildcards are not accepted. Changing `SHORTLIST_API_URL` requires a new frontend build. Never put `GROQ_API_KEY` in frontend variables.

Official Vercel configuration reference: https://vercel.com/docs/project-configuration/vercel-json

## Public access and resource limits

Visitors do not need an account. Each job receives a cryptographically random private access token, stored in that browser's local storage. API requests use bearer authorization; video/download URLs carry the token so the browser can stream and download directly. Anyone who obtains a private URL can access that job until it expires. This is anonymous capability-based access, not account authentication. Use a dedicated origin and protect it from untrusted scripts. Do not enable query-string access logging in proxies or analytics; those URLs contain access tokens.

Defaults are conservative: 3 jobs per IP per rolling day, 30 globally, 10 queued/processing, 5 Shorts per job, 30-minute sources, 500 MB downloads, 2 GB minimum free disk, and 24-hour output retention after completion. Configure `.env` to match your server. Rate limits are basic abuse controls, not a replacement for stronger protections at large scale. People sharing a public IP share its quota. Behind Caddy, `TRUST_PROXY=true` uses the last forwarded IP; do not enable it if the API is directly exposed to untrusted clients.

Downloads and project data are removed after retention, during worker cleanup. Successful jobs discard source media/audio after rendering. The queue and expiry records remain long enough to enforce daily quotas. The `jobs` and `models` volumes persist across container replacements; `docker compose down -v` would remove those volumes and their data. Back up the data volume if you need durable job history. HTTPS certificates use Caddy's persistent volumes.

This setup is one processing host with a durable queue, not a highly available cluster. Host outages pause processing. YouTube may block cloud-server downloads; validate real public videos from the chosen host before inviting users. There is no bypass for private, age-restricted, DRM or login-required sources. Automatic clip selection is speech-based and heuristic, not visual understanding. Scores are uncalibrated editorial estimates.

## Verification before inviting visitors

1. Load the Vercel website and check that it shows Studio online.
2. Submit a short public spoken video you have permission to use.
3. Close and reopen the page in the same browser; verify the saved project resumes.
4. Download and play the MP4, check captions/framing, edit the metadata, and download the updated kit.
5. Confirm that another browser without the private token cannot retrieve that project.

Repository checks:

```sh
python -m unittest discover -s tests -v
python -m tests.media_smoke
node --check web/app.js
node web/build.mjs
```

Optional browser integration, if Playwright and its Chromium browser are installed:

```sh
python -m tests.browser_smoke
```

This uses synthetic source media and mocked download/transcription, with real HTTP requests, queue processing, FFmpeg rendering, browser video playback, metadata saves, MP4/ZIP downloads, reload recovery and mobile layout checks.

The media smoke test generates a synthetic source and uses real FFmpeg for both layouts and subtitles; it does not call YouTube or speech APIs. Hosted API tests exercise queue recovery, isolation, limits, editing, streaming and expiry. Live provider and YouTube processing require network access and an online host.
