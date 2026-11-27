# Connect, Pick, Make, Schedule (Parts 2 + 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish the guided flow after Plan. You connect one or more channels, the AI
reads each channel, suggests 7 or 14 source videos and Shorts ranked for that channel
(the top few watched frame by frame), you make Shorts from your picks, and you schedule
them up to 60 days ahead with your own times next to AI-recommended times.

**Architecture:** Four new backend modules follow the existing patterns:
`channel_profile.py`, `suggestions.py`, `schedule.py` and `scheduler_runner.py`. They
reuse `youtube.Connections`, `channel_research.Research.context`, `analytics.snapshot`,
`youtube_scan.scan`, `editorial.inspect_video`, `engine.download`, the `/api/jobs`
pipeline (which already writes titles, tags, descriptions, captions and hashtags through
`editorial.improve`), and `youtube.Uploads`. The UI adds Connect, Pick, Make and Schedule
panels to `web/planner.js` and `web/quick-workspace.html`, bundled by
`node scripts/export-creator-studio.mjs`.

**Tech Stack:** Python 3.12, stdlib `unittest`, SQLite via `service/store.py`, yt-dlp,
ffmpeg, the `service.llm.complete` provider layer, Gemini for video only, vanilla JS, Playwright.

**Spec:** `docs/superpowers/specs/2026-11-27-viral-channel-pipeline-design.md` (Goals 2–5 and "Answers from the builder check")

## Global Constraints

- Everything lives inside Shortlist. Never edit `web/workspace.js`, `web/index.html` or `web/creator-studio.html` by hand.
  Rebuild only with `node scripts/export-creator-studio.mjs`. Never run `unify-app.mjs` separately, because it applies its patches twice.
- **Several channels per user.** The browser keeps a map `channel_id → connection_id` in localStorage `yt-connections`
  (wrapped in try/catch) and shows a channel switcher. The server is already multi-connection.
- **Suggestions come in batches of 7 or 14** (the user picks). The user selects; nothing runs automatically.
- **Rights statuses:** `yours` | `creative_commons` | `standard_license` | `unknown`. Anything other than `yours` or
  `creative_commons` shows a red badge, and Make stays disabled until the user ticks "I have the rights to reuse this".
  Rights never block a video and never lower its score.
- **Re-cutting other creators' Shorts is allowed.** It goes through the same rights gate.
- **Deep frame-by-frame inspection** runs only on the top 3 candidates per batch, and only when a Gemini key exists. Without one,
  add the warning "Frame-by-frame review needs a Gemini key; ranked from titles, stats and transcripts." The video
  sent per candidate is at most 4 windows of 300s (`windows=4`).
- **AI usage:** show an estimate as a percentage of `GEMINI_DAILY_TOKENS` before suggestion runs. Over 50% requires `confirm`. On quota, stop,
  keep partial results and set `status: 'partial'`.
- **Scheduling:** the user picks a length of 1–60 days, 1–5 Shorts per day, and the exact time of each Short. **Upload cap: 5 per channel
  per day.** Tooltip copy, verbatim: "YouTube lets this app upload about 5 videos a day; the rest upload on the following days."
  Uploads go up as `private` with `publishAt`. If a slot can't be uploaded before its time, warn, mark it, and offer "Shift start
  date to <date>". Never drop a slot silently.
- **Recommended time:** use the channel's own data when Analytics is granted and the channel has ≥14 days of uploads and ≥1,000 views.
  It is the publish hour of its best views-per-day uploads, labelled "based on your channel". Otherwise use the linked package's
  `posting_plan.best_times_hint`, or the default `["18:00","20:00"]` local, labelled "based on similar channels".
- The login stays in memory. Uploads continue only while the app runs and the channel is connected. Otherwise the state is
  `needs_connection` and uploading resumes on reconnect.
- Every server string is escaped in the UI. Links are https only with rel=noopener. No alert/confirm/prompt. No horizontal scroll at 360px.
- Wording never promises virality. Use "viral potential" or "viral signal".
- New `/api/*` routes need an Authorization Bearer planner token (the same `planner_owner(env)` as the planner) and a `connection_id`
  where a channel is involved. Rate-limit AI-heavy starts with the shared client hash and `AI_RESEARCH_DAILY_LIMIT`/`AI_RESEARCH_CHANNEL_LIMIT`.
- Tests: `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` (currently 191 OK). Browser:
  `$env:PYTHONPATH='.'; .venv\Scripts\python.exe tests\<name>.py`.

## Review Focus

1. **The connection expired mid-run.** `ConnectionExpired` gives a clear "Reconnect your channel" message, and the profile or
   suggestion task fails cleanly. (Task 2 `test_expired_connection`.)
2. **A brand-new channel with 0 uploads.** The profile falls back to the linked package, or to the interest the user types.
   (Task 1 `test_new_channel_uses_package`.)
3. **A deep inspection download fails or is too long** (an age-restricted or 3-hour video). That candidate keeps its screening score
   with a note, and the batch still completes. (Task 2 `test_deep_failure_keeps_candidate`.)
4. **A schedule that needs more than 5 uploads a day.** The validator marks the unreachable slots and proposes the shift date.
   (Task 4 `test_over_cap_marks_and_shifts`.)
5. **The app restarts with scheduled slots pending.** Slots stay in the DB. On reconnect the runner resumes, and nothing is
   uploaded twice. (Task 5 `test_resume_no_duplicates`.)

---

### Task 1: Channel profile and package link (Part 2)

**Files:** Create `service/channel_profile.py`. Modify `service/store.py` (table). Test `tests/test_channel_profile.py`.

**Interfaces:**
- Consumes: `youtube.channel(token)`, `channel_research.Research(store).context(connection)` (read its exact
  signature and return shape first; if it is not separable, extract the "channel + last 12 uploads" part into
  a module-level `public_context(connection)` without behavior change), `analytics.snapshot(token, enabled)`, `Planner(store).list(owner)`.
- Table: `channel_profiles(channel_id TEXT, owner TEXT, updated REAL, profile TEXT, PRIMARY KEY(channel_id, owner))`.
- Produces: `Profiles(store)` with:
  - `get(connection, owner, refresh=False) -> dict`. Recompute when the profile is older than 24h or on refresh.
  - `link_package(package_id, connection, owner)`. Calls `Planner.link` and then refreshes.
  - **Profile shape:** `{channel:{id,title,handle,subscribers,views,videos,created_at}, is_new: bool,`
    ` niche, audience, tone, what_works:[str], what_to_avoid:[str], top_videos:[{video_id,title,views,views_per_day,published_at}],`
    ` search_queries:[3-6 str], package_id|None, analytics:{enabled, status, basis}, best_hours:[int 0-23], best_hours_basis: 'your channel'|'similar channels',`
    ` checked_at}`.
  - `is_new` is true when the channel has fewer than 3 uploads. In that case `niche`, `audience` and `search_queries` come from the linked package
    (the niche name, `formula.topics`, plus keywords), with no AI call. Otherwise one `llm.complete` call summarises the profile from the
    public context and analytics.
  - `best_hours`: when analytics is enabled, the channel has uploads spanning ≥14 days, and total views are ≥1000, take the publish hours (UTC) of the
    top 5 uploads by views per day, deduplicated (`'your channel'`). Otherwise parse HH:MM values from the package's `posting_plan.best_times_hint`,
    or use the default [18, 20] (`'similar channels'`).
- [ ] Failing tests: `test_existing_channel_profile` (a mocked context of 12 uploads gives the profile fields, with search_queries from the
  llm mock), `test_new_channel_uses_package` (0 uploads plus a linked package gives no llm call, with the package's niche),
  `test_best_hours_from_channel` and `test_best_hours_fallback`, `test_cached_24h`, and `test_link_package_scoped_to_owner`.
- [ ] Run tests and confirm they FAIL. Implement. Run tests and confirm they PASS. Run the full suite. Commit `feat(pick): channel profile`.

### Task 2: Suggestions engine (Part 2)

**Files:** Create `service/suggestions.py`. Modify `service/store.py` (table). Test `tests/test_suggestions.py`.

**Interfaces:**
- Consumes: `Profiles.get`, `youtube_scan.scan(query, limit, store=)`, `llm.complete`, `editorial.vision_settings()`,
  `editorial.inspect_video(source, duration, title, progress, start, end)`, `engine.download(url, folder, progress, max_duration, max_bytes, audio_only)`.
- Table: `suggestion_batches(id TEXT PK, owner TEXT, channel_id TEXT, created REAL, updated REAL, size INT, status TEXT, message TEXT, result TEXT)`.
- Produces: `Suggestions(store, profiles)` with `estimate(size) -> {tokens, percent_of_daily}`,
  `start(connection, owner, size: 7|14, confirm=False) -> {status:'processing', task_id}` (raises `ConfirmNeeded`, or `PlannerBusy` if
  one is already running for this owner), `status(task_id, owner)`, and `latest(channel_id, owner)`.
- **Batch result:** `{channel_id, checked_at, status, warnings, size, items:[item]}`, where an item is
  `{id (video_id), kind:'source'|'short', title, url, channel, views, views_per_day, duration, upload_date,`
  ` score: 0-100, fit_reason, viral_reason, short_angle, rights:'yours'|'creative_commons'|'standard_license'|'unknown',`
  ` deep_review: null | {status, moments:[{start,end,observation,opportunity}]}, evidence:[{title,url,views,date}]}`.
- Pipeline:
  1. Profile.
  2. Scan each `search_queries` item twice: long-form (keep 120–3600s) and `<q> #shorts` (keep is_short). Dedupe and drop the user's own channel's
     Shorts from the "short" kind, but keep their long videos as `rights='yours'`.
  3. Screen up to 40 candidates in one `llm.complete` call (title, views/day, duration, channel, profile) for `score`, `fit_reason`, `viral_reason` and `short_angle`.
  4. Deep review of the top 3 kind='source' candidates when a Gemini key exists: `engine.download` at the lowest video quality, capped at 3600s and 400MB, into a temp dir
     deleted afterwards. Run `inspect_video` over the first 4×300s windows. Fold the moments into the item, then re-score with one more `llm.complete` call
     over the top 10.
  5. Take the top `size` by score, keeping at least 2 Shorts and at least 2 sources when available.
  6. Set rights: `yours` when the item's channel is the connected channel. Use the API license `creativeCommon` (when `YOUTUBE_API_KEY`)
     for `creative_commons`, `standard_license` when the license is known, and `unknown` otherwise.
- [ ] Failing tests: `test_batch_of_7` and `test_batch_of_14` (sizes respected, both kinds present), `test_rights_statuses`, `test_deep_review_top3_only`
  (inspect called ≤3 times), `test_no_gemini_key_warns_and_skips_deep`, `test_deep_failure_keeps_candidate`, `test_expired_connection`
  (ConnectionExpired gives failed + "Reconnect your channel"), `test_quota_partial`, `test_confirm_needed`, and `test_owner_scoped_status`.
- [ ] TDD cycle as above. Commit `feat(pick): suggestion batches with deep review`.

### Task 3: API routes for Connect and Pick (Part 2)

**Files:** Modify `service/api.py`. Test `tests/test_pick_api.py`.

**Interfaces** (all require Bearer planner token; channel routes also take `connection_id` in the body and use `self.connections.get`):
- `POST /api/channel/profile {connection_id, refresh?}` returns the profile.
- `POST /api/channel/link-package {connection_id, package_id}` returns the profile.
- `POST /api/suggestions/estimate {size}`, `POST /api/suggestions/start {connection_id, size, confirm}` (409 needs_confirm, 429 limits, shared client-hash
  limiter in one `BEGIN IMMEDIATE` like `/api/planner/start`), `POST /api/suggestions/status {task_id}`, and `POST /api/suggestions/latest {connection_id}`.
- Size must be exactly 7 or 14, otherwise 400. An expired connection gives 401 `{error:'Reconnect your channel.', reconnect:true}`.
- [ ] Failing tests for each route's happy path, the 400/401/404/409/429 cases, and cross-owner 404. Then implement, run, and commit `feat(pick): API routes`.

### Task 4: Schedule model and validator (Part 3)

**Files:** Create `service/schedule.py`. Modify `service/store.py` (table). Test `tests/test_schedule.py`.

**Interfaces:**
- Table: `schedule_slots(id TEXT PK, owner TEXT, channel_id TEXT, job TEXT, clip INT, publish_at TEXT, state TEXT, message TEXT, video_id TEXT, metadata TEXT, created REAL, updated REAL)`.
  States: `planned`, `uploading`, `scheduled` (on YouTube), `needs_connection`, `needs_review`, `failed` and `cancelled`.
- Produces `Schedule(store)` with:
  - `propose(clips:[{job,clip}], start_date:'YYYY-MM-DD', days:1-60, per_day:1-5, times:['HH:MM'], tz:str, best_hours:[int]) -> {slots:[{job,clip,publish_at(ISO UTC),recommended:'HH:MM'}], warnings}`.
    This fills clips in order across days × per_day using `times[i % len(times)]`. `recommended` is the best_hours entry mapped to local time.
  - `validate(slots, channel_id, now) -> {ok:bool, unreachable:[index], shift_to:'YYYY-MM-DD'|None, warnings}`. It simulates uploads at ≤5 per channel per
    UTC day starting `now` (counting already-`planned`/`uploading` slots for that channel). A slot is unreachable if its upload day is after its publish date or
    it falls <10 minutes ahead (`youtube.publish_time` rule). `shift_to` is the earliest start date that makes all slots reachable.
  - `save(slots, owner, channel_id, metadata_by_clip) -> [ids]` rejects when `validate` is not ok, unless `accept_warnings=True`.
  - `update(slot_id, owner, publish_at|metadata)`, `cancel(slot_id, owner)`, and `list(owner, channel_id)`.
- Metadata per slot is the clip's `{title, caption, description, tags, hashtags}`, editable. It is validated with the same limits as `API.metadata`
  (factor that into a shared function if it isn't one already).
- [ ] Failing tests: `test_propose_days_per_day_times`, `test_recommended_time_mapping`, `test_over_cap_marks_and_shifts` (e.g. 3/day for 30 days starting
  tomorrow, with 25 already planned, gives unreachable slots and a shift date), `test_sixty_day_limit`, `test_publish_at_min_10_minutes`, `test_owner_scoped`,
  and `test_metadata_validation`. TDD cycle. Commit `feat(schedule): slot model and validator`.

### Task 5: Scheduled upload runner (Part 3)

**Files:** Create `service/scheduler_runner.py`. Modify `service/api.py` (start the runner thread at API init, and add routes). Test `tests/test_scheduler_runner.py`.

**Interfaces:**
- `Runner(store, connections, uploads)` with `tick(now) -> int` (uploads started), `run_forever(interval=30)` (a daemon thread), and
  `register(channel_id, connection_id)`. This is called whenever a channel connects or reconnects (hook it into the existing `/api/youtube/connection`
  handler, keeping an in-memory map of channel_id → latest connection_id).
- `tick`: for each channel with `planned` slots ordered by publish_at, while uploads started today (UTC) for the channel are <5 and the job's clip file exists:
  call `uploads.start(job, clip, {privacy:'private', made_for_kids, confirmed:True, metadata, access_token, channel_id, publish_at})`, set `uploading`,
  then poll `uploads.status` to move to `scheduled` (with video_id) or `needs_review`. If there is no live connection, mark `needs_connection`. Never start the same
  slot twice: claim it with `UPDATE ... WHERE id=? AND state='planned'` and check the rowcount.
- `made_for_kids` and the rights confirmation are stored on the slot's metadata JSON at save time (`made_for_kids` false by default, and the user confirms in the UI).
- Routes (Bearer token): `POST /api/schedule/propose`, `/validate`, `/save`, `/list {connection_id}`, `/update`, `/cancel`, and `/recommend {connection_id}`
  (returns `best_hours` and its basis from the profile).
- [ ] Failing tests: `test_daily_cap_5`, `test_claim_once` (two ticks start one upload), `test_needs_connection_then_resume`, `test_resume_no_duplicates`,
  `test_status_to_scheduled`, and route tests (400/401/404, happy path). TDD cycle. Commit `feat(schedule): upload runner and routes`.

### Task 6: Connect + Pick UI (Part 2)

**Files:** Modify `web/planner.js`, `web/quick-workspace.html`, `web/youtube.js` (multi-connection map only), and `web/styles.css`. Rebuild. Test `tests/pick_browser.py`.

- **Stepper:** Connect, Pick, Make and Schedule become live buttons (no "coming soon"). A step is disabled with a hint until its prerequisite exists.
- **Channel switcher:** in the planner header, a select of connected channels from `yt-connections`, plus "+ Connect another channel" (reuses the existing
  `#youtube-connect` flow). `youtube.js` writes each successful connection into the map, and the switcher sets the active one.
- **Connect panel:** the connected channel card (title, @handle, subscribers), "Link a saved plan" (select from saved packages, then `/api/channel/link-package`), and
  the profile summary (niche, audience, what works, best hours and their basis). "Refresh profile" button.
- **Pick panel:** the batch size toggle **7 | 14**, then "Find videos", with the AI-limit estimate line and the in-page confirm when over 50%. A progress list follows.
  Cards: thumbnail (`i.ytimg.com/vi/<id>/hqdefault.jpg`), title, channel, a kind chip (Long video / Short), the score with a "viral potential" bar, fit_reason,
  viral_reason, short_angle, views/day, and evidence links. The deep-review moments are shown as timestamps when present. The rights badge is green for `yours`/`creative_commons`
  and red for the others with the text "Check reuse rights". A select checkbox on each card. Red-badge cards need the "I have the rights to reuse this" tick before selecting.
  "Make Shorts from N selected" goes to Make. Polling uses the same lost-connection handling as the planner.
- [ ] Browser test with patched Profiles/Suggestions: switcher lists 2 channels; profile renders; batch of 7 renders 7 cards and batch of 14 renders 14; a red badge
  blocks selection until ticked; the selected count updates; 360px has no horizontal scroll. Rebuild, run, take screenshots at 360 and 1280. Commit `feat(pick): connect and pick UI`.

### Task 7: Make + Schedule UI (Part 3)

**Files:** Modify `web/planner.js`, `web/quick-workspace.html` and `web/styles.css`. Rebuild. Test `tests/schedule_browser.py`.

- **Make panel:** for each selected item, submit the existing `/api/jobs` call with `{url, count, min_seconds, max_seconds, layout, burn:true, ai_research:true, mode:'create', connection_id}`
  (count defaults to 2 per long source and 1 per Short, editable). Reuse the existing job polling helpers in `app.js`, read them first. Show per-job progress. On complete,
  list the clips with an editable **title, caption, description, tags and hashtags** (prefilled from the job result's `metadata`, with `analysis.title_options` as one-click
  alternatives) and a video preview. If the existing per-IP daily job limit is hit, show its message and keep the remaining picks queued with a
  "Try again tomorrow" note.
- **Schedule panel:** controls are start date, **How many days (1–60)**, **Shorts per day (1–5)** with the info tooltip (exact copy from Global
  Constraints), and the time zone (browser default). Then "Fill schedule" calls `/api/schedule/propose`. A table follows: one row per Short with a date picker and a time picker, plus a chip
  "Use recommended (7:30 PM)" showing the basis tooltip, the title, and a remove button. "Check schedule" calls `/validate`: unreachable rows turn red, and a banner with
  "Shift start date to <date>" re-proposes. "Made for kids" yes/no is required. "Schedule N Shorts" calls `/save`. After saving, the rows show their state (planned, uploading,
  scheduled with a YouTube link, needs connection with a Reconnect button). Polling uses `/api/schedule/list` every 30s.
- [ ] Browser test with patched routes: fill 2 days × 3 per day gives 6 rows; changing one time persists in the save payload; the recommended chip sets the time; validate
  with unreachable rows shows red rows and the shift banner; the tooltip text is exact; 360px has no horizontal scroll. Rebuild, run, take screenshots. Commit `feat(schedule): make and schedule UI`.

### Task 8: Live smoke, docs, deploy

- [ ] Controller live smoke with the real key and a connected channel, if the user connects one; otherwise use a profile built from the saved cricket package:
  run a batch of 7, confirm real items with views/day, rights and (if Gemini allows video) ≥1 deep review; record token use and adjust estimates if they are off by more than 2×.
- [ ] README: replace "Steps 3–5 are coming" with Connect/Pick/Make/Schedule usage, the 5/day limit, the made-for-kids note and the rights note.
- [ ] Full suite plus the three browser tests pass. Final whole-branch review. Merge to main, then push.
- [ ] Vercel: the user asked to deploy. Check for the `vercel` CLI and `.vercel/project.json`, and run `vercel --prod` from the repo (its build runs `node web/build.mjs`).
  If the CLI is missing or not logged in, stop and give the user the one command to run. Remind the user to restart `start-local-web.bat` so the local API runs the new backend.
