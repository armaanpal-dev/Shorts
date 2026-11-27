# Use your Windows PC as the processing server

Your website stays at **https://shortlist-shorts.vercel.app**. Video downloads, transcription and rendering run on your PC. Visitors can generate and download while your PC, launcher and internet connection are available. Turning the PC off or letting it sleep stops generation and access to stored videos. The website itself remains online.

## Start

Double-click **start-local-web.bat** from this project folder.

The launcher:

1. Installs the Python processing libraries and the Windows-compatible Waitress server in `.venv` if needed. Python 3.12 is recommended.
2. Creates `.env.local` from `.env.local.example` on first use. The default website origin is already configured.
3. Starts the API on `127.0.0.1:8080` and a separate video worker. Other local files and services are not exposed.
4. Downloads the official Cloudflare tunnel executable into `.local-services/` if it is not installed. A temporary public HTTPS address routes to this API. No router port-forwarding or Cloudflare account is needed for a Quick Tunnel.
5. Checks the public connection and uses your existing Vercel CLI login/project link to redeploy the same website with its processing address.
6. Keeps running until you press Ctrl+C in the launcher window. Closing/stopping it takes the worker and tunnel offline.

Keep the launcher window open and your computer awake. The launcher does not change Windows power settings or install a Windows service. It supervises the processes it starts and stops only those processes on normal shutdown. If the window is force-killed and leaves services running, check Task Manager for this project's Python/cloudflared processes before restarting; the launcher refuses to take over an occupied API port.

The first local transcription downloads the Whisper model. Video processing can be slower on CPU. Default writing is an extractive draft rather than an LLM; Groq or a running local Ollama model can be configured in `.env.local` if desired. No paid API key is required for the defaults.

## Requirements

- A Windows PC with Python, internet access and adequate RAM/disk space. Start with the `base` speech model.
- Vercel CLI installed and signed in: `vercel whoami`. The existing project link is in `.vercel/project.json`. On a new computer, run `vercel login`, then `vercel link` in this folder and select the existing `shortlist-shorts` project.
- Permission to download Python packages from PyPI, model weights from Hugging Face, and cloudflared from GitHub; outgoing HTTPS connectivity to Cloudflare and Vercel.
- Only public source videos you may legally reuse. YouTube may still block automated downloads.

The build environment could not download the dependencies or tunnel executable, so the initial install and live tunnel connection have not been completed here. The launcher prints errors and does not mark the site connected when startup fails.

## Temporary address and restarts

Cloudflare Quick Tunnels are intended for testing: their addresses change after restart and they have no uptime guarantee. The launcher redeploys your existing Vercel website on each successful start so visitors receive the new address. Deployment takes a little time; visitors with an old page open should reload after you restart. Official limitations: https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/

For a stable endpoint later, create a named Cloudflare Tunnel with your own hostname, route it to `http://127.0.0.1:8080`, keep that tunnel running, and set `PUBLIC_API_URL=https://your-api-hostname` in `.env.local`. In that mode the launcher does not create/manage a temporary tunnel. Named tunnel setup requires your Cloudflare account and domain; no such account access is assumed by this launcher.

## Controls and troubleshooting

- YouTube channel connection and direct uploads: configure `YOUTUBE_CLIENT_ID` in `.env.local` using [YOUTUBE-SETUP.md](YOUTUBE-SETUP.md). Google access tokens are temporary; reconnect after reloading the page.

- Settings: `.env.local` (ignored by Git and Vercel uploads). Restart the launcher after changes.
- Generated files and queue: `data/`. Completed outputs expire after 24 hours by default. The worker must be running to perform cleanup.
- With `DATABASE_URL` or `DATABASE_URL_FILE` configured, records and the queue use PostgreSQL in the private `shortlist` schema. Supabase Storage is enabled by `SUPABASE_URL`, a server-only `SUPABASE_SECRET_KEY`/`SUPABASE_SECRET_KEY_FILE`, and `SUPABASE_STORAGE_BUCKET`. Only newly generated publishing files are uploaded. Cloud files are retained; the 24-hour cleanup applies to their local cache and to older local-only projects. Keep all secret configuration out of Vercel's browser assets.
- API, worker and tunnel logs: `.local-services/api.log`, `worker.log`, `tunnel.log`. They are overwritten on startup. API request logging is disabled to avoid recording private download tokens.
- Current tunnel address: `.local-services/connection.json`.
- If install fails on Python 3.14, use Python 3.12 to recreate the project's `.venv`; do not delete `data/` if you want to keep jobs.
- If port 8080 is occupied, stop an older launcher or set another `PORT` in `.env.local`.
- If Vercel login has expired, run `vercel login` and restart.
- If Cloudflare cannot connect, check outgoing HTTPS/firewall access. The launcher uses HTTP/2 for the tunnel.
- If the website says offline, check the launcher, reload the site, then use Check connection in its footer.

The API binds only to loopback. The local launcher trusts Cloudflare's client-IP header only on loopback requests so per-IP quotas work through the tunnel. Defaults limit your PC to three queued/active jobs, ten jobs per day globally, two per visitor IP, five Shorts per job, and 15-minute/300 MB sources. Tune the limits conservatively: visitors consume your CPU, disk and upload bandwidth. No unlimited concurrent processing is promised.

For manual checks after dependencies are installed:

```powershell
.\.venv\Scripts\python.exe -m service.local check
```

To start without changing the Vercel deployment:

```powershell
.\.venv\Scripts\python.exe -m service.local --no-publish
```

This still creates a public processing tunnel; it only skips publishing its address to Vercel. You must run the launcher locally to keep the services available. A configured deployment does not make the PC stay on automatically.

Optional AI research: add your Groq key to `GROQ_API_KEY` in the server's `.env.local`, then restart the launcher. Keep the key out of browser configuration and chat. `RESEARCH_MODEL` defaults to `openai/gpt-oss-20b`; availability and quotas depend on your Groq account. No additional Google scope is required. Without a key, the UI explains that AI is disabled, and normal creation still works.

Scheduled publication: after a set finishes, choose **Schedule publication** under Visibility for each Short, select a date and time in the displayed device time zone (at least 10 minutes ahead), review the audience and rights, then confirm **Upload & schedule**. This uploads now with YouTube's private `status.publishAt`, rather than delaying an upload on the PC. Keep the studio online until the upload finishes and YouTube confirms the schedule. YouTube then handles publication even if the studio is offline. Requested and confirmed times are saved with upload history and survive reloads. Unconfirmed schedules are explicitly identified; check YouTube Studio. Change or cancel a confirmed schedule in YouTube Studio. Existing YouTube permissions are sufficient.

**Analyze video & recommend Shorts** runs download, full audio transcription and an editorial scan without rendering or uploading. Results show distinct candidate passages and a suggested count (up to 24 local recommendations or 12 with AI review), not a count of guaranteed viral hits. Silent and visual-only moments are not assessed. Choose one to five recommendations and create that set. Selection references are checked against the private original analysis; source or duration changes require another analysis. Analysis uses the same processing queue and quotas as creation.

**Automatically upload the next set** is opt-in and requires channel connection, rights, audience and an explicit confirmation. Choose private/public/unlisted uploads or scheduled publication with a first date and spacing between Shorts. The server uploads sequentially after rendering even if the browser closes. The saved set has its own on/off switch, persisted in the database. Turning it off stops remaining uploads; active transfers and accepted YouTube schedules continue. Credentials are not stored in the plan. If authorization expires or the API restarts, the plan pauses until the same channel reconnects. Failed or ambiguous uploads and unconfirmed schedules require review rather than an automatic retry that could duplicate a video. Dates that become too close during rendering/uploading are rejected; the app does not turn a missed schedule into an immediate public upload.

Reopen a project from Recent projects or Account to use **Upload & schedule** on every created Short. The **Schedule this Short** switch reveals its date/time field even when no schedule was chosen during creation. After a YouTube upload, the saved schedule is displayed and changes are made through its YouTube Studio link. An existing set also offers **Set up uploads & schedule**, so automatic publishing can be enabled later after reviewing its channel, rights, audience and visibility. Only remaining Shorts upload; existing uploads are skipped. Switch automatic uploads off before changing the set's saved settings.

Processing shows an overall percentage and a separate percentage bar for each stage. Overall progress weights stages equally and does not estimate time remaining. Download/selection estimates are labelled; transcription, rendering and completed-item counts use reported work. Progress is saved in the database and survives reloads. **Stop processing** cancels a queued job immediately or stops active work at a safe checkpoint, disables its remaining automatic uploads, and preserves the last percentages. Active FFmpeg work is terminated; an in-flight provider request or model initialization may need to finish before the worker acknowledges cancellation. It does not cancel videos or schedules already accepted by YouTube.

AI launch planning uses the selected niche and public search titles. Connected-channel research uses the channel's public profile and public uploads, caches results for six hours, and can refresh with unseen sources. Private videos are excluded. The optional AI moment-selection checkbox sends candidate transcript passages and relevant channel context to Groq; failures produce clearly identified transcript-based drafts. Daily research limits default to 20 globally and 8 per channel or visitor (`AI_RESEARCH_DAILY_LIMIT`, `AI_RESEARCH_CHANNEL_LIMIT`). Statistics come from YouTube; fit labels, hooks, channel names and the seven content experiments are suggestions requiring review. No system can confirm or guarantee future virality.

Gemini: set `GEMINI_API_KEY` in `.env.local`, `WRITING_PROVIDER=Gemini`, `RESEARCH_PROVIDER=Gemini`, and `RESEARCH_MODEL=gemini-3.8-flash`. `GEMINI_MODEL` selects the metadata-writing model (default `gemini-3.8-flash`). Restart the launcher after changes. Gemini receives transcripts for metadata writing and the supplied public evidence for AI research. Speech transcription remains separately configured. Keep the key in server configuration.
