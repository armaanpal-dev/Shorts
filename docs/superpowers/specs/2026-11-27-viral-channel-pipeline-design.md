# Viral Channel Pipeline — Design

Date: 2026-11-27 · Status: draft for approval

## Intent

The user wants Shortlist to take them from "no channel" to "two months of
scheduled Shorts" with AI doing the research and suggesting at every step, while
the user makes every final choice. Today the pieces exist separately (a template
channel planner, channel reading, clip finding, Gemini video inspection, scheduled
uploads). This project connects them into one guided flow inside the existing app,
and makes every suggestion depend on **real research** and on **the user's own
channel**.

Success: a beginner can open Shortlist, get a researched channel package, create
and connect the channel, pick from 7 or 14 suggested source videos, make Shorts,
and schedule them across a period they choose, with AI-written metadata and AI-
recommended upload times shown next to their own choices.

## Goals

1. **Channel planner** — research what is currently going viral on YouTube and the
   wider web, what the fast-growing channels in a niche have in common (the
   "formula": topics, title patterns, video length, posting rhythm, thumbnail
   style), and propose a complete channel package: niche, channel name, @handle
   (checked for availability), description, keywords, links section, banner and
   profile-picture ideas, posting plan. Every claim shows its evidence (links,
   view counts, dates checked). The user can re-run or refine; the package changes
   as research changes.
2. **Channel reading** — once the user connects the channel (existing YouTube OAuth),
   build a channel profile: niche, audience, what performs, tone, posting history.
   For a new channel with no videos, use the planner's package as the profile.
   The profile is refreshed regularly from the channel's real stats (views,
   retention, audience-active hours via YouTube Analytics when the user grants it)
   so later suggestions shift toward what is actually working.
3. **Suggestions** — present a batch of **7 or 14** (user picks the batch size)
   ranked suggestions: long source videos to clip and existing viral Shorts ideas,
   each with a fit-to-channel reason, a viral-potential score with explanation,
   evidence, and a rights/reuse status. Ranking uses a two-pass approach:
   transcript + metadata screening for many candidates, then **frame-by-frame
   Gemini video inspection** (existing `editorial.inspect_video`, 1 frame/second)
   only on the best few, to stay inside free-tier limits.
4. **Shorts making** — from selected suggestions, the existing pipeline cuts
   Shorts; AI writes title, tags, description, caption text and hashtags tuned to
   the channel profile. All fields editable.
5. **Scheduling** — user chooses: how far ahead (any period up to 60 days), how many
   Shorts per day, and the exact time of every Short. Each slot shows an
   **AI-recommended time** (from the channel's audience-active hours once it has
   data; from niche benchmarks found in research before that) that the user can
   accept with one click or ignore.

## Non-goals

- No separate app or service; everything lives in Shortlist.
- No fully automatic posting without the user selecting suggestions and confirming
  the schedule.
- No guarantee of virality; scores are rankings with reasons, not predictions.
- No thumbnail image generation in this project (ideas/text only).

## Anti-goals (would be a failure even if it works)

- Suggestions that look researched but are template text (the current planner's
  problem).
- Pushing the user toward re-uploading content they have no rights to, risking
  channel strikes. Every suggestion shows reuse status; unclear rights are flagged,
  never hidden.
- Burning the user's whole Gemini free quota on one run without warning.
- A confusing UI: the flow must read as clear steps a beginner can follow.

## Constraints

- **"Whole internet" is not literally searchable.** Research sources: Gemini with
  Google Search grounding (broad web), YouTube Data API (search, trending,
  channel and video stats), plus the existing Google News/Bing RSS as fallback.
- **Gemini free tier** limits tokens/requests per day. Frame-by-frame inspection is
  the most expensive step; the app estimates cost before running and limits deep
  inspection to the top candidates.
- **YouTube API quota** (default 10,000 units/day; an upload costs ~1,600) allows
  roughly 6 uploads/day. Scheduling 60+ Shorts means uploading over several days as
  private videos with `publishAt`; YouTube then publishes them at their times, so
  the PC need not be on at publish time — only during uploads. The app caps
  uploads at 5 per channel per day. The UI shows this
  upload progress plainly.
- OAuth credentials are kept in memory today (`automatic_uploads.py`); the upload
  queue must resume when the user reconnects after a restart (existing `resume`).
- Handle availability check: via YouTube channel lookup by handle; treat as a hint
  ("appears free"), since YouTube is the final authority.

## Approaches considered

- **A. Extend Shortlist; research via Gemini Google Search grounding + YouTube Data
  API — CHOSEN.** Reuses existing Gemini, vision, clip finding, OAuth, uploads.
  Broad research with little maintenance. Trade-off: depends on search quality and
  consumes Gemini quota.
- **B. Extend Shortlist; custom scrapers (Trends, Reddit, YouTube pages).** More
  source control, but scrapers break often and cost ongoing maintenance.
- **C. Separate new app.** Clean start but rebuilds login, rendering and uploads.
  Rejected by the user: keep everything in this app.

## Decided by the user

- Everything inside the existing Shortlist app.
- User selects which suggestions to use; suggestions come in batches of 7 or 14.
- User controls schedule length (up to 2 months), Shorts per day, and the exact
  time of each Short; AI recommended time is shown but optional.
- AI keeps adapting suggestions from the live channel's real performance.
- UI and page changes are left to the builder, with beginner-friendliness first.

## Answers from the builder check

User decisions:
- **Viral Short ideas → re-cut the other creator's Short.** Picking an "existing
  viral Short" suggestion downloads that Short and runs it through the normal
  editing pipeline (reframe, captions, cut). This goes through the rights gate below.
- **Rights: warn, user decides.** Statuses: `yours`, `creative_commons`, `unknown`,
  `standard_license`. Anything that isn't `yours` or `creative_commons` shows a red
  warning badge, and the user must tick "I have the rights to reuse this" before Make
  is enabled. Rights never block anything and never lower the viral score. The badge
  sits next to the score.
- **Several channels per user.** Each connected channel has its own profile,
  suggestion batches, calendar and upload queue. A channel switcher appears in the
  header. The Plan step can save several packages, and the user links a package to
  a channel when connecting it.
- **Login stays in memory (unchanged).** Uploads continue only while the app runs
  and the channel is connected. After a restart the user reconnects and the queue
  resumes. **Limit: 5 uploads per channel per day**, explained in a tooltip next to
  the per-day picker and the upload progress ("YouTube lets this app upload about 5
  videos a day; the rest upload on the following days").

Builder's calls (Claude):
- **Quota vs schedule:** a Short must be uploaded before its publish time. When the
  schedule needs more uploads than 5 a day allows, the scheduler warns, marks the
  slots it can't reach in time, and offers "Shift start date to <date>". It never
  blocks silently.
- **Gemini budget:** before each research or inspection run, show an estimate
  ("about 12% of today's free AI limit"). Over 50% asks for confirmation. When the
  limit is hit, stop cleanly, keep partial results, and offer to continue tomorrow.
  Deep frame inspection defaults to the top 3 candidates per batch.
- **Recommended times:** use the channel's own audience-active hours once
  Analytics is granted and the channel has at least 14 days of data and 1,000 views.
  Before that, or if Analytics is declined, use niche benchmarks from research,
  labelled "based on similar channels".

## Build order (each part usable on its own)

1. Channel planner (replace template planner with real research + full package).
2. Channel reading + 7/14 suggestions with two-pass frame-by-frame scoring.
3. Metadata writing + scheduler with per-Short times and recommended times.

## UI direction (builder's call, guided)

A step-by-step flow in the existing app shell: **Plan → Connect → Pick → Make →
Schedule**, with a progress indicator. Each step works alone (e.g. a user with an
existing channel starts at Connect). The scheduler is a calendar/list view: rows
per Short with date, time picker and a "Use recommended (7:30 PM)" chip; bulk
"fill per day" controls on top.

## Left to the builder

- Data model and storage tables for packages, profiles, suggestion batches, slots.
- Exact prompts, JSON schemas, and scoring formula (must output reasons).
- How many candidates go to deep video inspection (start ~3–5, tune for quota).
- Refresh cadence for channel profile (suggest daily when the app runs).
- Caching of research results and quota display.
- Page layout and visual design within the existing style.
