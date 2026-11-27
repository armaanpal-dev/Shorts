# Shortlist creator studio

Shortlist is one application at `/`, with Create, Research, Projects, Channel &
history, Settings and live creators in the same persistent interface. Research and
YouTube analysis are mounted components of that app, not separate pages or iframes.
Old `/studio/app` links still resolve into the shared application.

`node web/build.mjs` exports the creator tools and composes the application with
`scripts/unify-app.mjs`. `web/quick-workspace.html` preserves the source markup for
the existing research and analysis tools. `web/index.html`, `web/workspace.js` and
`web/creator-studio.html` are generated; edit the source controllers or composition
script and rebuild rather than editing those generated files.

The Projects view includes original Shorts projects and studio recordings. Existing
browser project grants are verified and attached to the current private workspace
through `/studio/api/shortlist/projects`. Recovery issues expiring grants without
storing plaintext bearer tokens. Project files and original grants remain valid.

**Analyze & recommend** uses the same source composer as Make clips. With AI review
enabled it downloads video for transcript and visual analysis; otherwise it downloads
only audio. Selected moments are rendered after review. A stalled download is reported explicitly, with no invented progress.
The downloader enables installed Node/Deno runtimes and aborts transfers that stop
receiving data. After a local backend upgrade, `restart-shortlist.bat` restarts only
this checkout's services and republishes its current tunnel address. Interrupted
queue jobs become eligible for recovery after their existing lease expires (up to
two minutes); a video that YouTube refuses may still require a file upload.

## Run

Double-click `start-local-web.bat` to run the complete service, background worker,
public tunnel and linked Vercel interface. Use `start-studio.bat` for local creator
editing without publishing the website. Both launchers install the extra Python
dependencies and workspace-local FFmpeg/FFprobe when necessary. Python 3.12 is
recommended; Python 3.14 was also checked in the development environment.

For Docker, rebuild with `docker compose up --build -d`. The API now uses one
ASGI process, with the creator studio's internal fair queues and the existing
durable Shortlist worker. Do not run multiple gateway processes against the same
creator-studio data directory: live recorders and posting queues are process-owned.

Shortlist opens directly into a
private browser workspace without registration. Its real UI is hosted with the
rest of the website; processing uses the same service behind same-origin routes.
There are no seeded sample projects. Video generation still requires the processing
service, just as Quick Shorts does. Browser cookies preserve access to your studio
projects, so clearing them can remove access to an unregistered workspace.

Optional registered accounts remain available for owner administration and account
recovery. To give your registered account access to provider credentials and
connected-app setup, run this on the processing machine after signup:

```powershell
.venv\Scripts\python.exe -m service.studio_admin grant you@example.com
```

On a Docker host: `docker compose exec api python -m service.studio_admin grant you@example.com`.
The CLI reads the existing local config; guest workspaces never receive owner
permissions. `revoke` and `list` are also supported. Keep account isolation enabled
on public services. Set `SHORTLIST_STUDIO_GUESTS=0` if registration is required.
Guest processing is limited to three jobs per browser workspace and twenty jobs
across guest workspaces per day by default.

## What is included

- YouTube, Twitch, Kick and local video uploads, including chunked large uploads.
- Creator workspaces, saved framing/caption settings and activity logs.
- Live recording, rolling buffers, transcript/reaction judgments and phrase triggers.
- Bounce, Hype and Clean captions, word highlighting, hook overlays, cover images,
  blurred-fill/zoom/crop layouts and hardware-encoder fallback.
- Editable clip boundaries and re-rendering; original source segments are retained.
- YouTube, Instagram and TikTok connections, posting queues, spacing, daily caps,
  posting pause, notifications and usage reporting.
- Downloadable publishing kits with MP4, SRT, metadata, publishing text and cover.
- AI provider/model discovery, connection tests and fallback model lists. The
  owner-saved provider also powers Shortlist research and moment discovery.
- Storage management, resource monitoring, fair per-user scheduling, accounts and
  an owner dashboard. Both workflows are available in the shared Projects view.

## Selection and language improvements

Quick Shorts now discovers moments directly from overlapping transcript windows
and compares them globally. AI returns transcript segment IDs, never invented
timestamps. Titles, tags and descriptions cannot influence moment selection.
The explained publishing score remains available separately from moment quality.

The creator studio likewise compares discoveries across the whole video instead
of allocating a fixed number of final clips to each ten-minute block. It keeps
PeakCut's loudness signals and sentence/pause boundary adjustment. Its prompt is
adapted for teaching, interviews, stories and commentary as well as gaming.
Ambiguous failed uploads stop for review instead of automatically creating another
post. Scores remain uncalibrated editorial judgments.

Multilingual faster-whisper is the default, with genuine word timestamps and
original-language captions. English caption translation is optional. Set
`PEAKCUT_SPEECH_ENGINE=parakeet` to use PeakCut's Parakeet engine and optional
remote GPU transcription; its speech model downloads on first use. Whisper uses
the existing `WHISPER_MODEL` and `WHISPER_THREADS` settings.

## External setup and persistence

Recorded-video jobs now offer **Review video, current research and channel results**.
The review compares real transcript passages with observed video events before
selection, then drafts title alternatives, descriptions, relevant tags, platform
captions, cover text, actionable editing suggestions and a measurable experiment.
Suggestions are advice; they do not automatically apply edits or promise performance.

Video review needs a Gemini key saved in Settings, AI, or `GEMINI_API_KEY`.
`GEMINI_VIDEO_MODEL` selects the model when using the environment key. Video is
sent as temporary MP4 proxies with audio and one frame per second. By default,
at most twelve five-minute windows are reviewed, spread across longer sources.
`SHORTLIST_VIDEO_REVIEW_WINDOWS` changes that cap (1–72). Actual successful ranges,
gaps and provider failures are shown; transcript review remains available without
vision. Brief actions can be missed, and silent-only clips still need manual selection.

Current research samples Google News editions for US/en, IN/en, GB/en, IN/hi,
BR/pt and MX/es, plus Bing web RSS. It uses source-topic queries, records links
and a check time, and reads headlines rather than full articles. This is limited
international coverage, not a worldwide scan, a demand measurement or a forecast.

Reconnect YouTube to grant optional `yt-analytics.readonly` access, and enable
YouTube Analytics API in the Google project. Existing upload connections still work
without this permission. Channel research refreshes up to ninety days of observed
video metrics and available retention curves. Quick Shorts uses the most recent
channel-research snapshot; Creator Studio uses only the current user's posting
history and authorized connected accounts. Without analytics, existing public view
observations remain descriptive feedback. No metrics or trends are invented.

Checks: `python -m unittest discover -s tests -v`, `node web/build.mjs`, and
`python tests/editorial_media_smoke.py`. Add `--live-ai` to verify a small synthetic
video against the configured Gemini service (uses its normal quota).

AI credentials and platform app registrations are still required for their
respective integrations. Existing Groq/Gemini research credentials are inherited
by the creator studio. OAuth redirect URLs include `/studio`, for example
`https://YOUR-PROCESSING-HOST/studio/oauth/youtube/callback`. See the pinned
[upstream deployment guide](vendor/peakcut/DEPLOY.md) for platform requirements.
Configure `SHORTLIST_WEB_URL` with the existing website origin and
`PUBLIC_API_URL` with the processing origin. The tunnel launcher sets the latter
automatically. Never register a localhost callback for a public deployment.

Gemini selection, research and metadata writing share
`vendor/peakcut/studio/gemini.py`. Requests use at most two attempts within a
45-second retry budget, with short exponential backoff and jitter for transient
failures. Invalid credentials, unsupported models and invalid responses are not
retried. An exhausted model pauses for 60 seconds in that process; configured
fallback models remain eligible. Saving AI settings or running an explicit
connection test resets the pause. Errors distinguish connection failures,
timeouts, quota, authentication and invalid answers without logging credentials,
transcripts or provider response bodies. Gemini 3/4 requests use low thinking and
omit custom temperature; Gemini 2.5 Flash uses its supported thinking budget.
Local selection and metadata drafts remain available when AI fails.

Creator data, credentials and its separate SQLite database live under
`DATA_DIR/creator-studio`. Original Shortlist jobs and Supabase downloads retain
their existing storage flow. Creator files stay on the processing volume; they
do not automatically enter the existing Shortlist Supabase archive. Back up the
entire data volume. Do not remove source clips while you still need to edit them.

## Attribution and validation

PeakCut is pinned to `599da673c0ec1c44d667fe7f456e725a5f92412e`. Its MIT license
and bundled font notices are preserved in `vendor/peakcut`. Upstream update
polling is disabled so it cannot suggest replacing this integrated code blindly.

Run `python -m unittest discover -s tests -v`, `node web/build.mjs` and
`python tests/studio_media_smoke.py`. The vendored regression suite is available
through `python vendor/peakcut/tests/run.py`. Social publishing, OAuth consent and
live sources additionally require validation with the owner's connected accounts.
