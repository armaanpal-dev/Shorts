# Shortlist — local YouTube Shorts studio

**One Shortlist app:** Create, Research, Projects, Channel and Settings now share
one interface. Video uploads, Twitch/Kick inputs, live clipping, animated captions,
clip editing and social posting are built into the app. Open the home page to create;
use **Projects** to find both video recordings and existing YouTube analysis projects.
See [CREATOR-STUDIO.md](CREATOR-STUDIO.md) for launch, owner access and platform setup.
The existing research and quick-Shorts workflows remain available.

**Web app:** the project now also includes a Vercel-ready browser interface, durable background queue, hosted processing API, private downloads and Docker deployment. See [DEPLOYMENT.md](DEPLOYMENT.md) for setup. Hosting the interface alone does not enable video generation; the processing service must be online.

**Use your own PC for processing:** double-click `start-local-web.bat`. It starts the local worker and HTTPS tunnel, then connects your existing Vercel website. See [LOCAL-HOSTING.md](LOCAL-HOSTING.md).

**Use Oracle Always Free instead:** server templates and setup scripts are ready; see [ORACLE-HOSTING.md](ORACLE-HOSTING.md). Oracle account/VM access is needed before deployment.

A Windows-friendly local app that accepts a YouTube video link, transcribes speech, selects non-overlapping moments, and exports 1080 × 1920 MP4 Shorts with subtitles and editable publishing metadata.

## Start

1. Install Python (3.11 or 3.12 recommended for speech-library compatibility).
2. Double-click **start.bat**. On first launch it creates `.venv` and installs the dependencies using your internet connection.
3. The app opens in your browser at **http://127.0.0.1:8501**. Keep the terminal open while using it.

Manual setup:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

FFmpeg is provided by `imageio-ffmpeg`; a separate system installation is not normally needed. If installation fails on Python 3.14, install Python 3.12, remove the project's `.venv` folder, and rerun the launcher using Python 3.12.

## Plan a channel

Open **Plan a channel**. The page walks through five steps: **Plan → Connect → Pick → Make → Schedule**.

**Step 1 · Plan.** Type an interest, or leave it blank, and click **Find my channel**. The planner:

1. Researches what is getting attention now. It uses Gemini's Google Search when your key allows it, and Google News and Bing web feeds otherwise.
2. Scans YouTube for videos and Shorts in that niche and ranks them by views per day.
3. Studies what the fast-growing channels have in common: topics, title patterns, video length, posting rhythm and thumbnail style.
4. Writes a starter kit: niche and why, 3–5 names with @handles, a description, keywords, links, banner and profile-picture ideas, and a posting plan. Every claim links to its evidence.
5. Checks each @handle. "Appears free" is a hint; YouTube makes the final decision when you claim it.

A run takes about 1–2 minutes. The page shows how much of today's free AI limit it will use, and asks first if a run would use more than half. You can save several packages (they're kept per browser) and run the research again whenever you like. These are researched suggestions, not guaranteed results.

Already have a channel? Use **Connect** below the planner.

**Step 2 · Connect.** Connect one or more YouTube channels and switch between them from the channel menu. Link a saved plan to a new channel so suggestions match it. The AI reads each channel's topic, audience and best-performing uploads, and refreshes this profile daily.

**Step 3 · Pick.** Choose **7 or 14** suggestions. Each one is a long video to cut Shorts from or a viral Short to re-cut, with a viral-potential score, why it fits your channel, a Short idea and evidence links. The top 3 are watched frame by frame (this needs a Gemini key) to find their best moments. Near-duplicate uploads of the same video are merged.

**Rights:** a green badge means it is your video or Creative Commons. A red **Check reuse rights** badge means you must confirm you have the rights before making Shorts from it. Reusing other creators' videos without permission can lead to copyright strikes.

**Step 4 · Make.** Shorts are made from your picks with AI-written titles, captions, descriptions, tags and hashtags, which you can edit. Unfinished Shorts survive a page reload. The processing service allows `PER_IP_DAILY_LIMIT` videos per day (default 3); the rest wait.

**Step 5 · Schedule.** Choose how many days (up to 60), how many Shorts per day (up to 5), and the exact time of each Short. Each one shows a recommended time based on your channel's best uploads, or on similar channels for a new channel. YouTube lets this app upload about 5 videos a day; the rest upload on the following days. Shorts upload as private with a publish time, so YouTube publishes them on schedule. The app must be running and the channel connected while uploads happen. If a Short can't be uploaded in time, it is marked and you are offered a later start date. Answer **Made for kids** for every schedule.

**AI provider.** Writing uses the AI you choose in Settings (Gemini, OpenAI, Claude, Groq, Grok or Ollama). Gemini's web search is used only with a Gemini key that allows it.

Optional settings in `.env.local`:
- `YOUTUBE_API_KEY`: use the YouTube Data API for scans and real licence (rights) data.
- `SHORTLIST_SCHEDULER=0`: turn off the background scheduled uploader.
- `GEMINI_DAILY_TOKENS` (default `1000000`): the daily AI budget used for the "% of today's limit" estimate.
- `AI_RESEARCH_DAILY_LIMIT` / `AI_RESEARCH_CHANNEL_LIMIT`: total and per-visitor AI planning runs allowed per day (defaults 20 / 8).

## Make a Short

1. Paste a YouTube video link. Select the number and duration range of clips.
2. Choose speech processing and metadata writing in the sidebar.
3. Click **Find my Shorts**. Downloading and transcription can take several minutes, particularly on a CPU or on first use.
4. Review each transcript. Edit the title, social caption, description, tags and hashtags, then save to update its score.
5. Choose Fit (full picture with black bars) or Center crop (fills the screen), and render each video.
6. Download the MP4, SRT, or ZIP publishing kit. The ZIP includes the video, subtitles, metadata JSON, and copyable publishing text.

Saved projects can be reopened in the app. All job files are in `outputs/<project-id>/`. These include the source video and extracted audio, so they can be large. Delete a project's folder when finished with it. API keys are never saved to project files.

## Free processing choices

| Mode | Account/key | What happens |
| --- | --- | --- |
| Local speech | None | Multilingual faster-whisper runs on CPU. First use downloads model weights. |
| Local draft writing | None | Extracts a title, caption, keywords and description from the transcript. This is a simple draft, not an LLM. |
| Groq speech / writing | Groq API key | Uses Groq's rate-limited free plan. Selected audio/transcripts are sent to Groq. |
| Ollama writing | None | Uses your installed local language model through `127.0.0.1:11434`. |

Groq: create a free-plan account at https://console.groq.com/keys and paste the key into the sidebar. Do not enable paid billing if you want to stay on the free plan. Actual quotas depend on the account/model and can change. The app reports rate-limit errors; it does not switch to a paid provider. Text model names are editable to accommodate availability changes.

Ollama: install Ollama, pull a suitable model (for example `ollama pull qwen3:8b`), and enter the installed model's name in the sidebar. An 8B model may need more RAM than a smaller model. Ollama is optional; local draft mode works without it.

Official references checked October 25, 2026:

- Groq free-plan limits: https://console.groq.com/docs/rate-limits
- Groq speech API: https://console.groq.com/docs/speech-to-text
- Groq text API: https://console.groq.com/docs/text-chat
- Local speech engine: https://github.com/SYSTRAN/faster-whisper
- Ollama API: https://docs.ollama.com/api
- FFmpeg package: https://github.com/imageio/imageio-ffmpeg

## What the score means

The **0–100 publishing readiness score** is an uncalibrated transcript and metadata rubric, **not a probability of going viral**. Moment quality is shown separately and metadata cannot influence moment selection. The publishing rubric shows every factor:

- Spoken opening hook: 30 points
- Complete thought / sentence ending: 15 points
- Speech pacing and duration: 15 points
- Title length and transcript relevance: 15 points
- Description relevance: 10 points
- Social caption relevance: 10 points
- Tag relevance: 5 points

The displayed score uses transcript and metadata checks, not engagement predictions. It does not measure visual action, emotional delivery or actual retention. Hook and pacing rules are strongest for English. Human review is necessary; a high score is not evidence that a clip will perform well. Metadata edits update only the relevant factors. Optional web AI research discovers moments across overlapping transcript windows, validates their source segment IDs and compares them globally without inventing timestamps, and labels its audience-fit and hook judgments as editorial hypotheses.

Optional web AI research uses Groq for a niche launch plan, a connected channel strategy with seven content experiments, public source-video recommendations and transcript-based moment selection. YouTube supplies the observed statistics; AI cannot overwrite them or invent source IDs. Actual view growth is shown only after two observations at least one hour apart. This uses public metadata, not YouTube Analytics retention or verified audience demographics. No feature guarantees virality. See LOCAL-HOSTING.md to enable it; standard research and video generation work without a key.

## Practical limits

- Spoken videos in Whisper-supported languages are supported. Optional Gemini video review adds sampled visual and audio observations to transcript-based selection. Silent-only clips still need manual selection. See CREATOR-STUDIO.md for coverage, research and analytics setup.
- Subtitle phrase timing is estimated within transcribed segments. Check names, spelling and timing. Complex scripts depend on available system fonts.
- Vertical framing is fixed, not face tracking. Fit preserves the full picture; crop can remove speakers or text near the edge.
- YouTube can block automated downloads or require login. Private, age-restricted and DRM-protected videos are not supported. Quick Shorts accepts recorded YouTube videos; use Creator studio for supported live sources and file uploads.
- Long videos need disk space and time. Downloads have a 2 GB file limit. Groq audio uploads use ten-minute chunks; account-level daily audio quotas still apply.
- Only reuse material you own or have permission to publish. Source attribution alone does not grant permission.
- The browser app can connect a YouTube channel and upload finished Shorts after explicit confirmation. Google OAuth setup is required; see [YOUTUBE-SETUP.md](YOUTUBE-SETUP.md). Downloads remain available without a channel connection. The Streamlit app still uses manual publishing.

## Validation

```powershell
python -m unittest discover -s tests -v
```

Tests cover URL validation, timestamp validation, actual segment bounds, non-overlapping selection, metadata scoring, clipped subtitles, render command construction, export package contents and quota errors. They mock rendering and do not claim to test real YouTube access or AI services.

Real FFmpeg rendering, decoding, covers and publishing packages are checked by `python tests/studio_media_smoke.py`. Model output, OAuth, live sources and social publishing also depend on their configured providers and accounts.
