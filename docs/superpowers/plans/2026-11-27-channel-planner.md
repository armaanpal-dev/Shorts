# Channel Planner (Part 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the template-based channel planner with a researched planner that
studies what is going viral and proposes a full, evidence-backed channel package
(niche, name, @handle checked, description, keywords, links, banner/avatar ideas,
posting plan). Users can save several packages and re-run them.

**Architecture:** Three small research sources (Gemini web search with Google Search
grounding, YouTube viral scan, handle check) feed one orchestrator,
`service/channel_planner.py`. The orchestrator runs as a background task, like
`service/channel_research.py`, and stores results in two new SQLite tables. The API
adds `/api/planner/*` routes in `service/api.py`. The web planner in `web/app.js`
and `web/index.html` is rebuilt as step 1 of a Plan → Connect → Pick → Make →
Schedule stepper.

**Tech Stack:** Python 3.12, stdlib `unittest`, `httpx`, `requests`, `yt-dlp`,
SQLite via `service/store.py`, Gemini REST `generateContent`, vanilla JS.

**Spec:** `docs/superpowers/specs/2026-11-27-viral-channel-pipeline-design.md`

## Global Constraints

- Everything lives inside Shortlist; no new service or app.
- Every claim in a package carries evidence: source URL, view count or date, and `checked_at`.
- Handle status is a hint: `appears_free` | `taken` | `unknown`, shown as "appears free".
  YouTube decides in the end.
- Before a run, show the Gemini estimate as a percentage of today's free limit. Over 50%
  requires `confirm: true`. When the limit is hit, stop, keep partial results, and set
  `status: 'partial'`.
- Gemini key and model come from `service/editorial.vision_settings()`. Never send the
  key to the browser.
- Wording never promises virality. Use "viral signal" or "potential", never "will go viral".
- Run tests with `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`.

## Review Focus

1. **The Gemini key is missing, or the free limit is already used up.** Expect a clear
   message and a link to settings, no stack trace, and the existing template planner still
   reachable as a fallback. (Task 4 test `test_plan_without_key_raises_friendly`.)
2. **A search returns 0 YouTube videos** (obscure niche, or yt-dlp blocked). Expect a package
   that is still produced from web research, with a warning "no YouTube evidence found".
   (Task 4 test `test_plan_with_no_videos_warns`.)
3. **Gemini returns malformed or partial JSON for the package.** Expect one retry, then
   `status: 'partial'` with whatever fields validated. (Task 4 test `test_partial_package`.)
4. **A handle with invalid characters, or a check that times out.** Expect `unknown`, never a
   crash. Invalid AI-proposed handles are dropped. (Task 3 tests.)
5. **The user leaves the page mid-run and comes back.** Expect the task id in the URL or
   storage to resume polling the status. (Task 6 `planner-resume` browser check.)

---

### Task 1: Grounded web research

**Files:**
- Create: `service/grounded.py`
- Test: `tests/test_grounded.py`

**Interfaces:**
- Produces: `search(prompt: str, *, key: str, model: str, base_url: str|None=None) -> dict`, which
  returns `{'text': str, 'sources': [{'title': str, 'url': str}], 'tokens': int}`. It raises
  `GroundedError(kind, message)`, where kind is one of `'auth'|'quota'|'network'|'empty'`.
- Produces: `estimate_tokens(calls: int) -> int` (constant 6000 per grounded call).

- [ ] **Step 1: Write failing tests** with `unittest.mock.patch('service.grounded.httpx.post')`:
  - `test_sends_google_search_tool`: the posted JSON has `tools == [{'google_search': {}}]`, and the URL ends `:generateContent`.
  - `test_parses_text_and_sources`: the response has `candidates[0].content.parts=[{'text':'A'},{'text':'B'}]` and
    `groundingMetadata.groundingChunks=[{'web':{'uri':'https://x.com','title':'X'}}]`. Expect
    `{'text':'AB','sources':[{'title':'X','url':'https://x.com'}],...}`.
  - `test_drops_non_https_sources` (`http://` and `javascript:` dropped).
  - `test_429_raises_quota` gives `GroundedError` with `.kind=='quota'`; `test_403_raises_auth` gives `'auth'`.
- [ ] **Step 2: Run** `.venv\Scripts\python.exe -m unittest tests.test_grounded -v`. Expect FAIL (module not found).
- [ ] **Step 3: Implement** `service/grounded.py`. POST to
  `{base_url or 'https://generativelanguage.googleapis.com/v1beta/models'}/{model}:generateContent` with header
  `x-goog-api-key`, body `{'contents':[...], 'tools':[{'google_search':{}}]}` and timeout 60s. No `responseSchema`,
  because grounding returns free text. Deduplicate sources by URL, keep at most 20, and truncate titles to 180 characters.
- [ ] **Step 4: Run tests.** Expect PASS.
- [ ] **Step 5: Commit** `feat(planner): grounded Gemini web research`.

### Task 2: YouTube viral scan

**Files:**
- Create: `service/youtube_scan.py`
- Test: `tests/test_youtube_scan.py`

**Interfaces:**
- Produces: `scan(query: str, *, limit: int = 20, now: float|None = None) -> list[dict]`. Each item is
  `{'video_id','title','url','channel','channel_url','views':int,'duration':int,'upload_date':'YYYY-MM-DD'|None,'views_per_day':float|None,'is_short':bool}`,
  sorted by `views_per_day` descending, with None values last.
- Uses `YOUTUBE_API_KEY` (env) with `search.list` + `videos.list` when that key is set. Otherwise it uses yt-dlp
  `ytsearch{limit}:{query}` with `extract_flat='in_playlist'`, so nothing is downloaded.

- [ ] **Step 1: Failing tests** using a patched `yt_dlp.YoutubeDL`:
  - `test_views_per_day`: views 10000, uploaded 10 days before `now`, gives `views_per_day == 1000.0`.
  - `test_is_short`: duration 45 gives True, and 300 gives False.
  - `test_sort_none_last`, and `test_query_validation`: an empty query, or more than 120 characters, raises `ValueError`.
  - `test_ytdlp_failure_returns_empty`: an exception in yt-dlp returns `[]`.
- [ ] **Step 2: Run tests.** Expect FAIL.
- [ ] **Step 3: Implement** `scan`. Cache results per query for 6h with `store.cached_research('yt-scan:'+query)` when a
  store is passed (`store=None` parameter, last keyword).
- [ ] **Step 4: Run tests.** Expect PASS.
- [ ] **Step 5: Commit** `feat(planner): YouTube viral scan`.

### Task 3: Handle availability check

**Files:**
- Create: `service/handles.py`
- Test: `tests/test_handles.py`

**Interfaces:**
- Produces: `normalize(handle: str) -> str|None`. It strips a leading `@` and lowercases. Valid handles are 3–30 characters
  matching `^[a-z0-9._-]+$`, without a leading or trailing `.`. Returns None if invalid.
- Produces: `check(handle: str) -> {'handle': str, 'status': 'appears_free'|'taken'|'unknown'}`. It uses a GET to
  `https://www.youtube.com/@{handle}` with a timeout of 6s and no redirects followed to consent pages. A 404 means
  `appears_free`, a 200 means `taken`, and anything else or an exception means `unknown`.

- [ ] **Step 1: Failing tests:** `normalize('@My.Channel')=='my.channel'`, `normalize('ab') is None`,
  `normalize('bad handle!') is None`. Use a patched `requests.get`: 404 gives appears_free, 200 gives taken,
  a Timeout gives unknown, and an invalid handle gives unknown without any network call.
- [ ] **Step 2: Run tests.** Expect FAIL. **Step 3: Implement.** **Step 4: Run tests.** Expect PASS.
- [ ] **Step 5: Commit** `feat(planner): handle availability hint`.

### Task 4: Planner orchestrator and storage

**Files:**
- Create: `service/channel_planner.py`
- Modify: `service/store.py` (add tables in the `CREATE TABLE` block near line 41)
- Test: `tests/test_channel_planner.py`

**Interfaces:**
- Consumes: `grounded.search`, `grounded.estimate_tokens`, `youtube_scan.scan`, `handles.normalize/check`,
  `editorial.vision_settings()`, and `studio.gemini.generate(key, model, prompt, schema=..., max_tokens=...)`
  (run `service.studio_runtime.configure()` before importing `studio`).
- New tables:
  - `planner_tasks(id TEXT PRIMARY KEY, interest TEXT, created REAL, updated REAL, status TEXT, message TEXT, result TEXT)`
  - `channel_packages(id TEXT PRIMARY KEY, name TEXT, created REAL, updated REAL, package TEXT, channel_id TEXT)`
- Produces the class `Planner(store)` with:
  - `estimate(interest: str) -> {'tokens': int, 'percent_of_daily': int}`. The daily free budget comes from env
    `GEMINI_DAILY_TOKENS`, default `1000000`.
  - `start(interest: str, confirm: bool=False) -> {'status':'processing','task_id':str}`. It raises `ConfirmNeeded(percent)`
    when the estimate is over 50% and `confirm` is false.
  - `status(task_id) -> {'status':'processing'|'complete'|'partial'|'failed','message':str,'result':dict|None}`
  - `save(package: dict, name: str, package_id: str|None=None) -> str`, `list() -> list[dict]`, `delete(package_id)`,
    `link(package_id, channel_id)` (for Part 2).
- **Package shape** (`result`) is consumed by the UI and by Part 2:
  `{'interest','checked_at','status','warnings':[str],`
  ` 'niche':{'name','why','evidence':[src]},`
  ` 'formula':{'topics':[str],'title_patterns':[str],'video_length':str,'posting_rhythm':str,'thumbnail_style':str,'evidence':[src]},`
  ` 'names':[{'name','handle','handle_status','reason'}] (3–5),`
  ` 'description':str (<=1000 chars), 'keywords':[str] (<=15), 'links':[{'label','suggestion'}],`
  ` 'banner_idea':str, 'avatar_idea':str,`
  ` 'posting_plan':{'shorts_per_day':int,'long_per_week':int,'best_times_hint':str,'basis':'similar channels'},`
  ` 'example_videos':[scan item] (top 10), 'alternatives':[{'niche','why'}] (2–3)}`.
  Here `src` is `{'title','url'}` or `{'title','url','views','date'}`.
- Pipeline in `run(task_id, interest)`:
  1. Grounded call A: "what topics/formats are going viral on YouTube now for <interest or 'any niche'>".
  2. Pick niche queries from A, then run `youtube_scan.scan` twice (long-form, and `<niche> #shorts`).
  3. Grounded call B: "what do the fastest-growing channels in <niche> have in common (titles, length, rhythm,
     thumbnails)".
  4. Structured `gemini.generate` with the JSON schema for the package above. Its prompt includes the texts of A and B,
     their sources and the scan results, and must cite only the supplied URLs.
  5. Normalize and check every proposed handle, dropping invalid ones.
  6. Validate, and store the task result.
  Update `message` after each step ("Searching what's viral now…", "Scanning YouTube…", "Studying top channels…",
  "Writing your channel package…", "Checking handles…"). On `GroundedError('quota')`, mark the task `partial` and keep
  what was gathered.

- [ ] **Step 1: Failing tests.** Patch `grounded.search`, `youtube_scan.scan`, `handles.check` and `gemini.generate`.
  Use a temp `Store`, and run `run()` synchronously.
  - `test_full_package_saved`: the status is complete, the result has 3–5 names each with a `handle_status`, and evidence URLs ⊆ supplied sources.
  - `test_invented_urls_removed`: a URL that is not in the sources is stripped from the evidence.
  - `test_plan_without_key_raises_friendly`: with `vision_settings()` returning an empty key, `start()` raises `ValueError` whose message contains "Gemini".
  - `test_plan_with_no_videos_warns`: when scan returns `[]`, the result is complete and the warnings include "no YouTube evidence found".
  - `test_quota_midway_partial`: when the second grounded call raises quota, the status is `partial` and the niche is present.
  - `test_partial_package`: when generate returns invalid JSON twice, the status is `partial`.
  - `test_confirm_needed`: with `GEMINI_DAILY_TOKENS=20000`, `start('x')` raises `ConfirmNeeded`, and `start('x', confirm=True)` works.
  - `test_packages_crud`: save, list, delete, and link sets channel_id.
- [ ] **Step 2: Run tests.** Expect FAIL. **Step 3: Implement.** Run in a daemon thread like `channel_research.Research.start`,
  with at most one concurrent planner run (`threading.Semaphore(1)`).
- [ ] **Step 4: Run tests.** Expect PASS. Also run the full suite. Expect no new failures.
- [ ] **Step 5: Commit** `feat(planner): researched channel package orchestrator`.

### Task 5: API routes

**Files:**
- Modify: `service/api.py` (construct `self.planner = Planner(self.store)` next to `self.channel_research`, line 32,
  and add routes beside `/api/ai/research`, around line 86)
- Test: `tests/test_planner_api.py`

**Interfaces:**
- `POST /api/planner/estimate {interest}` returns `{tokens, percent_of_daily}`.
- `POST /api/planner/start {interest, confirm}` returns `{status, task_id}`, or `409 {error, percent, needs_confirm:true}`.
- `POST /api/planner/status {task_id}` returns `Planner.status`. A task_id that does not match `[a-f0-9]{32}` returns 400.
- `GET /api/planner/packages` returns `{packages:[...]}`. `POST /api/planner/packages {name, package, id?}` returns `{id}`.
  `POST /api/planner/packages/delete {id}` returns `{ok:true}`.
- Validation: `interest` is a string of 0–120 characters with no `\r\n<>`. `name` is 1–80 characters. The package JSON is ≤ 200 KB.

- [ ] **Step 1: Failing tests** in the existing style of `tests/test_research.py` (construct `API` with a temp store and call
  the WSGI app): route happy paths, the 409 confirm path, a bad task id gives 400, and an oversized package gives 400.
- [ ] **Step 2–4:** Run tests and confirm they fail, implement, then run tests and confirm they pass.
- [ ] **Step 5: Commit** `feat(planner): API routes`.

### Task 6: Planner UI (step 1 of the stepper)

**Files:**
- Modify: `web/index.html` (planner section), `web/app.js` (replace `renderResearch` usage for the planner route),
  `web/styles.css`
- Create: `web/planner.js` (the planner UI only, loaded after `app.js`)
- Test: `tests/planner_browser.py` (pattern of `tests/research` browser smokes), run manually

**UI (beginner-first):**
- A stepper bar at the top: **1 Plan · 2 Connect · 3 Pick · 4 Make · 5 Schedule**. Only Plan is active now. The others show "coming soon".
- Input: "What are you interested in? (optional)", plus a **Find my channel** button. Below the button: "Uses about N% of today's
  free AI limit". If the estimate is over 50%, show a confirm dialog built into the page, not a browser `confirm()`.
- Progress: a live step list driven by `status.message`.
- Result cards, in order: **Niche + why** (with evidence links), **The formula** (topics, title patterns, length, rhythm,
  thumbnails), **Name & handle** (3–5 options, each with a radio button and a handle badge: green "appears free", red "taken", grey "couldn't check"),
  **Description** (an editable textarea, with copy), **Keywords** (chips, copy all), **Links**, **Banner & profile picture ideas**,
  **Posting plan**, **Example viral videos** (thumbnail, views, views/day, link), and **Other niches to consider** (each one re-runs the planner).
- Buttons: **Save package** (prompts for a name inline), **Research again**, and **Saved packages** (a list with open and delete).
- Warnings and `partial` status show as a yellow banner: "Some research didn't finish (AI limit reached). Results so far are shown."
- Resume: keep `task_id` in `localStorage['planner-task']` (wrapped in try/catch). On load, resume polling if it is present.
- Keep the old template planner reachable as "Quick ideas (no AI)" when `ai_research_available` is false.

- [ ] **Step 1:** Write `tests/planner_browser.py`. It starts the API with a patched Planner that returns a fixture package,
  opens the page, runs the planner, and asserts that all card headings render, that the handle badge text is
  "appears free", and that save and reload show the package under Saved packages. A `planner-resume` case reloads mid-run
  and checks that polling resumes.
- [ ] **Step 2:** Implement the UI.
- [ ] **Step 3:** Run the browser test, then do a manual check at phone width (360px): no horizontal scroll.
- [ ] **Step 4: Commit** `feat(planner): researched planner UI with stepper`.

### Task 7: Live smoke and docs

- [ ] Run one real planner pass with the user's Gemini key for the interest "cricket". Confirm that the package has real
  source links and handle statuses, and record the actual token use. Then adjust the `estimate_tokens` constant if it is
  off by more than 2×.
- [ ] Add a "Plan a channel" section to `README.md` that replaces the old planner paragraph. Mention
  `YOUTUBE_API_KEY` (optional) and `GEMINI_DAILY_TOKENS` in `.env.local.example`.
- [ ] Commit `docs(planner): researched planner usage`.
