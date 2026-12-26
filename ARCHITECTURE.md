# Architecture

This repository preserves the repeatable, direct-first, headless/background code path used to download Bloomberg videos. The normal path does not use the user's foreground Chrome browser and does not require the proxy subscription; proxy and Chrome paths remain explicit fallbacks for hostile network conditions or page-shape changes.

## Scope

The workflow downloads public HLS media URLs exposed by Bloomberg's own media manifests. It does not bypass DRM, paywall checks, or encrypted streams. If a future page exposes only DRM-protected media, this workflow should stop rather than attempt circumvention.

Raw Bloomberg downloads, HLS segment caches, and temporary proxy material are intentionally
excluded from git. The verified short-form publishing outputs are different: rendered MP4s,
their plans, source identities, summaries, and duplicate-prevention ledgers under
`rendered-clips/` are intentionally committed to `main`. That committed tree is the publishing
source of truth and the retryable input for downstream delivery.

Full transcripts for final successful, non-duplicate Show, Top Videos, and ARK
Invest sources are retained separately under `transcripts/`. This tree contains
only CMS `AuthEnvelopedData` ciphertext encrypted with AES-256-GCM to the checked-in
RSA-3072 public certificate. The private key remains on the operator's Mac and is
not an Actions secret. GitHub runners necessarily handle plaintext while the
existing transcription and planning jobs execute, but plaintext is confined to
ignored `work/` paths and is never committed or uploaded as an artifact.

## DeepSeek usage in daily jobs

Show, Top Videos and ARK report token counts by stage, model and Beijing time in
each Actions job summary. The client records returned usage before validating
model JSON, so a malformed answer and its retry are both counted when the API
reports usage. Independent Search requests are counted separately. Only counts,
timestamps and fixed labels go to the usage log. A missing response, missing
usage data or an interrupted runner can leave the totals incomplete.

To combine the jobs of one run, including the Top Videos matrix, use

```bash
gh run view RUN_ID --log | python3 tools/deepseek_usage.py --from-logs
```

The RMB estimate uses the [published rate card](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)
as of 2026-12-25 and the request start time. It cannot reconstruct pre-metering runs.
Search is priced separately per successful call.

Scheduled and manual runs use the same Beijing clock. On weekdays outside
statutory holidays, DeepSeek requests wait from 09:00 until 12:00 and from
14:00 until 18:00. Update the statutory dates in `tools/deepseek_window.py`
annually. Unlisted years follow the weekday rule. Daily workflows queue
overlapping runs and wait on a separate runner before production. Chat,
Search and balance checks repeat the time check before every HTTP attempt,
including retries. A call whose configured timeout would reach the next peak
also waits. No model, clip limit or review setting changes during the wait.
For backfills, dispatch the current workflow on main with the original date.
Re-running a historical workflow uses its original code.

Daily titles omit legacy per-subtitle commentary. KC keeps the full editorial
review and repairs only rejected windows. For overlong copy with a verified
quote, the default model proposes shorter fields before the review model is
asked to repair the window. All candidates pass the existing validation checks.
The topic filter can reuse an identical successful decision within a runner job.

Scheduled Show retries check the latest 100 repository artifacts for small
recovery archives (up to 8 MB) from failed scheduled runs on main. The job
verifies the digest, source identity, date and timed transcript before choosing
the plan with the fewest clips needing work. If no plan qualifies, normal
planning proceeds. Manual recovery still requires the original date and artifact ID.

## Target Operating Mode

The target operator experience is:

```bash
python3 tools/download_bloomberg_video.py --url '<Bloomberg video URL>'
```

That single command should resolve the page, choose the best first-party Bloomberg HLS stream, download the MP4, verify it, and exit. The operator should not need to approve browser automation, proxy scans, manual manifest probing, or repeated shell commands during the normal path.

Default behavior is tuned around the fastest verified 2026-06-09 path:

1. Run fully in the background.
2. Reuse a cached URL-to-asset mapping if available.
3. Otherwise fetch the Bloomberg page metadata from the BRP background endpoint.
4. Fetch Bloomberg's `media-manifest/embed` JSON directly.
5. Expand the LOOP/HD master playlist to a first-party Bloomberg CDN media playlist.
6. Prefer `FHD5000.m3u8` from Bloomberg delivery hosts such as Fastly or Akamai.
7. Download with `yt-dlp` using 32 concurrent fragments.
8. Try direct CDN download before any proxy path.
9. Verify the output with `ffprobe`.

The workflow should interrupt the operator only when the URL cannot be classified, the selected stream is encrypted/DRM-protected, required runtime dependencies are missing, or the environment lacks network access to both Bloomberg and the configured fallback proxy.

## Components

- `tools/download_bloomberg_video.py`
  - The daily entry point.
  - Accepts a Bloomberg video page URL and orchestrates the full flow.
  - Reuses cached URL-to-asset mappings when available, tries Bloomberg's BRP background endpoint for page metadata, fetches Bloomberg's `embed` manifest directly first, selects the best HLS variant, prefers `yt-dlp` for HLS download/remux, falls back to proxy-backed download paths only when needed, verifies the MP4, and cleans temporary work files.
  - Uses `tmp/proxy_sub.raw` and `tmp/working_proxy.url` so repeated runs do not need subscription input or full proxy rescans.
  - Uses `tmp/download_strategy.json` as a local strategy cache. When the local network repeatedly times out on direct Bloomberg/`yt-dlp` paths, the one-command workflow can prefer the last successful route, currently pure proxy-mode `BRP via proxy` discovery plus the built-in segmented downloader.
  - Defaults to non-invasive discovery. It only uses the visible Chrome/AppleScript path when `--fetch-mode chrome` is explicitly supplied.
  - Defaults to 32 HLS fragment workers, matching the fastest verified local run.
  - For `yt-dlp`, reads `YTDLP_BIN`, `PATH`, common local install paths, or `python -m yt_dlp`. The repo records this dependency in `requirements.txt`.
  - Cleans failed `yt-dlp` partial files before falling back to the segmented downloader, so a near-complete failed run does not poison the next attempt.
  - Fetches small text resources such as embed manifests and HLS playlists through bounded `curl --max-time` requests before falling back to `urllib`, so a stalled terminal connection fails clearly instead of hanging the one-command flow.
  - If a cached or overridden `assetId` is available but direct embed-manifest fetch fails, automatically tries the same embed manifest through the cached/scanned proxy before falling back to page resource candidates.
  - Also accepts direct `.m3u8` URLs and Haystack mirror pages. Those paths skip Bloomberg page discovery and go straight to HLS selection/download.

- `tools/activate_bloomberg_tab.applescript`
  - Finds and activates an already-open Chrome tab by URL substring.
  - Used before page probing so AppleScript reads the intended Bloomberg tab.

- `tools/chrome_media_probe.applescript`
  - Runs JavaScript in the active Chrome tab.
  - Extracts page title, video element metadata, performance resource URLs, media manifest clues, direct `.m3u8` URLs, and candidate `assetId` values.
  - Primary output is used by the one-command script to locate Bloomberg `media-manifest` and `.m3u8` URLs without manual page inspection.

- `tools/chrome_fetch_text.applescript`
  - Fetches same-origin text from the active Bloomberg page context.
  - Used for Bloomberg URLs that the terminal cannot reach directly, such as the first master manifest.

- `tools/chrome_fetch_url.applescript`
  - Fetches arbitrary JSON/text via Chrome's current network path.
  - Used here for DNS-over-HTTPS lookups when system DNS cannot resolve proxy node hostnames.

- `tools/proxy_hls_downloader.py`
  - The fallback downloader when `yt-dlp` is missing or fails.
  - Reads a local proxy subscription file.
  - Decodes Ghelper-style base64 subscription entries.
  - Normalizes curl-compatible `https` and `socks5` proxy nodes.
  - Uses Google DNS-over-HTTPS or Chrome DNS-over-HTTPS results to add curl `resolve` mappings for proxy node hostnames.
  - Tests proxies with an HTTP endpoint.
  - Reuses a cached working proxy when one is provided.
  - Downloads HLS segments concurrently.
  - Writes each segment to a temporary file, then atomically replaces the final segment path only after curl succeeds.
  - Marks completed segment files with `.ok` sidecars while still accepting older non-empty cached segments.
  - Stores segment caches under a playlist-URL hash, so an interrupted wrong-source run cannot be reused for a different HLS playlist.
  - Retries only missing or failed segments for multiple rounds before writing `segment_failures.json`.
  - Reports segment progress by actual completion order, so one slow early segment does not hide the rest of the active downloads.
  - Refuses encrypted HLS playlists containing `#EXT-X-KEY`.
  - Remuxes into a temporary MP4 first, then atomically replaces the final output after success.
  - Tries strict `ffmpeg -c copy` remux first, then retries with corrupt-packet discard for isolated bad AAC packets.

- `tools/resolve_china_show_url.py`
  - Resolves the daily Bloomberg China Show URL.
  - Defaults to yesterday in `Asia/Shanghai`, matching the scheduled 03:00 Beijing-time run.
  - Reads the official China Show series page and matches the exact publication-date
    directory. The slug itself may use a short year or an inconsistent month.
  - If the listing is unavailable or no longer includes the requested date, probes
    long/short-year date URLs and requires a unique video asset bound to that URL.
    Explicit URL overrides and Weekend selection retain their existing behavior.
  - Writes `SHOW_DATE`, `SHOW_URL`, and `OUTPUT_DIR` into `GITHUB_ENV` for workflow steps.

- `tools/transcribe_video.py`
  - Transcribes the full downloaded show with `faster-whisper`.
  - Uses CPU `int8` inference and retries HuggingFace model loading on transient 429 failures.
  - Writes `work/daily/transcript.json` with absolute timestamps from the source video.

- `tools/select_daily_speakers.py`
  - Reads the full-show transcript and asks DeepSeek to identify non-anchor guest/keynote interview segments.
  - Processes overlapping transcript windows using absolute video seconds for both inputs and responses.
  - Validates guest names, scores and time ranges before accepting a window. Invalid JSON or malformed candidates trigger a corrected prompt within the same three attempts. An explicit empty list is valid. Exhausted attempts stop the run even with `--allow-empty`.
  - To check a dated episode without rendering or uploading clips, run `Test China Show Overlay` with `selection_only=true` and the episode's `show_date`.
  - Excludes anchors, hosts, reporters, correspondents, market-board updates, headlines, teasers, and transitions.
  - Consolidates repeated detections by speaker name, merges nearby overlapping interview windows, scores candidates by importance/confidence/duration, and keeps the configured top speakers.
  - Writes `work/daily/speakers.json`.

- `tools/plan_daily_highlights.py`
  - Iterates over `speakers.json`.
  - Calls `tools/plan_speaker_highlights.py` once per selected speaker segment.
  - Requests 3-5 high-quality clips per speaker, with each clip constrained to 30-150 seconds in the daily workflow.
  - Combines all per-speaker plans into `work/daily/highlight_plan.json`, the format consumed by the renderer.

- `tools/plan_speaker_highlights.py`
  - Generates KC Desktop short-video clip plans for one speaker segment.
  - Produces Chinese title lines, highlight terms, and bilingual subtitle entries.
  - Supports optional `--min-clips` and `--max-clips` constraints for daily automation.
  - Enforces clip duration bounds during post-processing and rejects host outros or market recaps.

- `tools/scrape_top_videos.py`
  - Extracts Bloomberg Top Videos links from `https://www.bloomberg.com/videos`.
  - Uses the Top Videos carousel XPath when running through headless Chrome and falls back to direct HTML link extraction when available.
  - Writes `work/top-videos/top_videos.json` for daily batch processing.

- `tools/plan_top_video_full.py`
  - Builds a one-clip KC Desktop plan for a single short Bloomberg video.
  - Uses DeepSeek to generate Chinese title lines and subtitle translations from the transcript.

- `tools/process_top_videos.py`
  - Iterates through `top_videos.json`.
  - Downloads each Bloomberg video with the normal downloader, transcribes it, plans one full-video vertical clip, renders it, and writes per-video metadata.
  - Continues past individual video failures and fails the run only if no Top Videos render successfully.

- `tools/render_clips_linux.py`
  - Renders the final KC Desktop vertical clips on GitHub Actions.
  - Uses Pillow overlay PNGs plus `ffmpeg`, avoiding platform-specific macOS text APIs.
  - Applies the existing visual packaging, watermark, CTA, bilingual subtitles, highlight styling, and video/audio de-duplication filters.
  - Supports explicit CJK font presets through `BBG_OVERLAY_FONT_PRESET`; the daily workflow defaults to `noto-serif-sc`.
  - Uses a chunked render path for long clips with many subtitle overlays, so full/long speaker clips do not pass every subtitle PNG through the entire video duration.

## Preferred Data Flow

The preferred path is the one-command orchestrator:

```bash
python3 tools/download_bloomberg_video.py \
  --url 'https://www.bloomberg.com/news/videos/2026-06-09/the-china-show-6-9-26-video'
```

Internally, the script performs these steps:

1. Derive a stable output name from the input URL, for example `downloads/the_china_show_2026_06_08_1080p.mp4`.
2. If that MP4 already exists and `--force` is not set, verify it with `ffprobe` and exit without re-downloading.
3. If the input URL is already `.m3u8`, skip page discovery and evaluate that HLS playlist directly.
4. If the input URL is a Haystack video page, fetch the static HTML directly, extract the current page's Bloomberg Haystack media ID, derive the CloudFront HLS master URL, and evaluate that HLS playlist. The parser deliberately restricts itself to the page's Bloomberg video ID so recommended videos in the page payload cannot win variant selection.
5. For Bloomberg pages, reuse a cached `assetId` for the exact Bloomberg URL when one exists in `tmp/auto_*/media_probe.json`. This lets historical playlist items download without opening any browser.
6. If no cached mapping exists, attempt non-invasive discovery first through `https://brp-prod-bcc.bloomberg.com/...`. This backend route can return the same Next.js/RSC metadata while avoiding the normal `www.bloomberg.com` robot page from terminal/headless clients.
7. If the local strategy cache says the current machine should use `proxy-brp`, switch default `headless` mode to pure `proxy` mode and try BRP through the cached/scanned proxy before spending time on direct BRP timeouts or Chrome startup. Otherwise, if BRP discovery fails or is transiently unavailable, fall back to BRP-through-proxy, then the background proxy and isolated-headless paths. Visible Chrome is reserved for explicit `--fetch-mode chrome` fallback.
8. When Bloomberg page discovery is required, prefer a playlist item `assetID` whose `url` matches the requested Bloomberg path. This matters for older episode pages because Bloomberg can render a current/recommended video in `currentVideo` while the requested historical episode appears in `playlistItems`.
9. Fetch Bloomberg's own media metadata directly first, using a bounded manifest timeout. In the default headless/direct mode, a failed direct embed fetch is not repeated through the same direct fetcher. If an `assetId` is known and direct manifest fetch fails, the orchestrator tries the proxy fetcher before falling back to page resource candidates. Proxy and Chrome fetchers still get their normal second chance when explicitly selected.

```text
https://www.bloomberg.com/media-manifest/embed?id=<assetId>&variant=LOOP&streamType=HD
```

10. From that JSON, prefer `streams[].url` pointing to Bloomberg `media-manifest/videos/LOOP/HD/...m3u8`.
11. Fetch the LOOP/HD master manifest directly first and expand it to the final CDN media playlist. Bloomberg has used both Fastly and Akamai hosts; both `bbgvod-...fastly.net` and `bbgvod-...akamaized.net` are treated as first-party Bloomberg delivery.
12. Select the highest useful Bloomberg delivery variant, typically `FHD5000.m3u8`, while deprioritizing `pubads.g.doubleclick.net` DAI playlists.
13. Try `yt-dlp` first when available. The orchestrator passes the already-selected final CDN HLS variant, `--concurrent-fragments <workers>`, retry settings, Bloomberg Referer, browser User-Agent, and an MP4 output template. The default worker count is 32. In default `--yt-dlp-proxy-mode auto`, it tries direct CDN download first because the final HLS segments are often globally reachable. If `yt-dlp` exits non-zero or does not create the expected MP4, the orchestrator removes matching `.part` and `.ytdl` residues before trying the next backend.
14. If direct `yt-dlp` download fails and a cached working proxy is available with `http` or `https`, the orchestrator starts a local `127.0.0.1` proxy forwarder and passes that local URL to `yt-dlp`. This avoids exposing upstream proxy credentials in the `yt-dlp` process arguments.
15. If the local strategy cache says the current machine should use `custom`, skip `yt-dlp` in default `auto` mode and go straight to `proxy_hls_downloader.py`. Otherwise, if `yt-dlp` is unavailable or exits non-zero in `--download-backend auto` mode, fall back to `proxy_hls_downloader.py` with `--google-doh`, the selected HLS variant, and the original Bloomberg URL as the HTTP Referer.
16. The fallback downloader:
   - decodes proxy nodes,
   - resolves proxy node DNS via DoH,
   - writes curl-only `resolve` mappings in temporary config files,
   - tries the cached working proxy first when available,
   - tests the proxy path,
   - downloads all `.ts` segments with a worker pool,
   - records successful segments with `.ok` markers,
   - retries missing or failed segments for `--segment-rounds` rounds,
   - writes a local `.m3u8`,
   - remuxes to MP4 with a strict pass, then a corrupt-packet-tolerant pass if needed.
17. Verify the MP4 with `ffprobe`.
18. Delete the per-video work directory unless `--keep-tmp` is set. The final MP4, cached subscription, and cached working proxy remain local and ignored by git.

## Approval And Automation Model

The user-facing goal is one approval for one top-level command when Codex runs the workflow:

```bash
python3 tools/download_bloomberg_video.py --url '<Bloomberg video URL>'
```

That command owns cached asset lookup, BRP discovery, Bloomberg manifest fetches, direct `yt-dlp` downloads, optional proxy fallback, ffmpeg remux, ffprobe verification, and temporary cleanup. In Codex, approving the command prefix `python3 tools/download_bloomberg_video.py` is the practical way to avoid separate confirmations for every subprocess. After that prefix is approved, normal Bloomberg URL requests should be handled by running the orchestrator directly instead of asking for separate approval for `curl`, browser probing, `yt-dlp`, `ffmpeg`, or proxy test internals.

The visible Chrome path is not part of default operation anymore. Use it only as an explicit fallback:

```bash
python3 tools/download_bloomberg_video.py \
  --url '<Bloomberg video URL>' \
  --fetch-mode chrome
```

The proxy subscription URL should not be committed. For normal local use, store it in one of these ignored/local locations:

- `tmp/proxy_subscription_url.txt`
- `BLOOMBERG_PROXY_SUBSCRIPTION_URL`
- `tmp/proxy_sub.raw` if the subscription has already been fetched
- `tmp/download_strategy.json` for the ignored local route cache; it contains route names only, not proxy credentials

## GitHub Actions Deployment Shape

The current resolver/downloader path is suitable for a GitHub Actions `workflow_dispatch` job that accepts one Bloomberg URL input. The job does not need a desktop browser on the fast path.

Recommended job shape:

1. Check out this private repo.
2. Install Python 3.10+ dependencies with `python3 -m pip install -r requirements.txt`.
3. Install `ffmpeg` so both `ffmpeg` and `ffprobe` are available.
4. Optionally expose `BLOOMBERG_PROXY_SUBSCRIPTION_URL` from a GitHub secret for fallback only.
5. Run:

```bash
python3 tools/download_bloomberg_video.py --url "$BLOOMBERG_URL"
```

6. Upload `downloads/*.mp4` to the chosen storage target.

GitHub Actions-specific notes:

- The primary path is BRP metadata discovery plus direct Bloomberg CDN download through `yt-dlp`; it should not require Chrome, AppleScript, local macOS state, or the user's browser profile.
- Keep `--yt-dlp-proxy-mode auto` so the job tries direct CDN first and uses the proxy only after a direct CDN failure.
- Keep proxy subscription material in GitHub Secrets. Do not write decoded proxy nodes to logs.
- Raw Bloomberg episodes are commonly 3-4 GiB and remain transient runner inputs. The much
  smaller verified clips and their publishing metadata are committed under `rendered-clips/`.
- The two production publishing workflows are `.github/workflows/daily-china-show.yml` and
  `.github/workflows/daily-top-videos.yml`; their complete publish-and-deliver contract is
  documented below.

## Production Automation And Jianguoyun Delivery (2026-07-25)

The production pipeline has two independent producers, one committed source of truth, and two
WebDAV reconciliation layers:

```text
Bloomberg Show (content date D) ─┐
                                ├─ verify/deduplicate ─ commit `rendered-clips/` to `main`
Bloomberg Top Videos (date D) ───┘                         │
                                                          ├─ immediate Jianguoyun reconcile
                                                          └─ rpt_edit hourly 3-day reconcile
```

Committing verified clips is the publication boundary. Jianguoyun delivery happens immediately
after that commit, but it is a reconciliation step rather than a second source of truth. This
ordering makes a missed or interrupted upload recoverable without rendering the video again.

### Daily Bloomberg Show

`.github/workflows/daily-china-show.yml` produces China Show clips on weekdays and Bloomberg
Weekend clips on weekend dates.

- The primary run is 03:00 `Asia/Shanghai`; a second run at 07:30 retries sources that Bloomberg
  published late. The Sunday and Monday 09:17 catch-up is limited to the Weekend
  episode due on that delivery date. It derives the date from the most recent
  scheduled slot and ignores empty files and nested ARK movies.
  `workflow_dispatch` supports explicit `show_date`, `show_type`, and source URL
  overrides.
- Weekday catch-up runs at 13:15 and 15:15 select the current Beijing date using
  `--current-weekday`, so Monday no longer has to wait until Tuesday for its China Show.
  These runs retain the content-date directory and the existing next-day delivery mapping.
  A missing current episode fails visibly for the next scheduled attempt to retry.
- `SHOW_DATE` is the Bloomberg content date, denoted `D`. The resolver writes the source output
  directory as `OUTPUT_DIR=rendered-clips/D`, regardless of whether the selected program is
  China Show or Bloomberg Weekend.
- The normal delivery mapping is **Show `D` → delivery date `D+1`**. For example,
  `rendered-clips/2026-07-24/` is reconciled into the Jianguoyun delivery folder
  `2026-07-25/BBG Show/`.
- The pipeline resolves and downloads the episode, performs source and transcript duplicate
  checks, transcribes it, selects non-anchor speakers, plans clips, renders MP4s, verifies that
  at least one requested render exists, records the source identity, and commits the result.
- A rerun that finds MP4s already present under `OUTPUT_DIR` skips expensive generation but must
  still execute the post-commit WebDAV reconciliation. This is the recovery path when rendering
  and Git publication succeeded but storage delivery did not.
- Manual `repair_failed_speakers=true` with an explicit `show_date` recovers recorded planner
  failures from a published show. It preserves existing clips, replans failed speakers, and
  appends eligible results. A genuine planner failure stops normal publication and source-ledger
  finalization; an intentional content exclusion does not.

Show duplicate state is durable:

- `rendered-clips/show_sources.json` records source identities that reached a terminal published
  state.
- Each published date directory includes `source_identity.json`, allowing asset and transcript
  fingerprints to reject the same long video even when Bloomberg changes its title or URL.
- `rendered-clips/weekend/processed_shows.json` additionally records terminal Bloomberg Weekend
  outcomes, including shows with no eligible speakers or clips, so the weekend backlog is not
  selected repeatedly.
- Configured Weekend backlog entries receive a lightweight BRP availability probe before the
  expensive download stage. Confirmed HTTP 404/410 entries are skipped within the same run so
  one removed episode cannot block the backlog queue; timeouts and other inconclusive probe
  results still go through the full downloader.
- The Show workflow uses a one-commit checkout and initially fetches only recent commit history
  before rebasing a publication commit. If a long run outlives that shallow window, it deepens to
  the complete commit graph with `blob:none`, so historical MP4 blobs are still not downloaded.

### Daily Bloomberg Top Videos

`.github/workflows/daily-top-videos.yml` scrapes Bloomberg Top Videos, appends the configured
Bloomberg Television YouTube backup candidates, and processes candidates in a bounded matrix.

- The 06:00 and 13:30 `Asia/Shanghai` runs check the latest branch state after queuing.
  Each reads the delivery date once and pins the same commit for all subsequent jobs.
  Both skip generation if five or more nonempty MP4s already exist for that date.
  Manual dispatch remains available regardless of the count.
- At the default size, a same-day refill can use eligible Bloomberg candidates for
  the three backup slots before trying YouTube. The matrix remains capped at 12.
  Topic exclusions, duplicate content and sources with no recognized speech stay out
  of the pool while their summaries are retained. Download and transcription errors
  remain retryable.
- Candidate discovery uses direct HTTP and Bloomberg's BRP page. It scans up to six times the
  requested primary quota (capped at 72), applies the existing semantic content filter, and
  fills the quota from eligible later candidates. Rejections are saved in the scrape manifest.
- The source output directory is
  `OUTPUT_DIR=rendered-clips/top-videos/D`.
- The normal delivery mapping is **Top Videos `D` → delivery date `D`**, for example
  `rendered-clips/top-videos/2026-07-25/` to
  `2026-07-25/BBG Top Videos/`.
- Matrix workers may fail independently. The collect job validates artifacts, removes partial or
  undeclared files, deduplicates successful results, records summaries, commits all usable clips,
  and publishes whenever at least one candidate succeeds.
- One successful video is a publishable batch: other candidate failures are warnings and do not
  turn the Action red. New batches append to the daily manifest, summaries and files with
  fresh indices. All-filtered reruns preserve earlier clips and append the new
  exclusions. A completely empty scrape restores the previous delivery unchanged.
  After committing diagnostics and attempting storage sync, the final delivery check
  fails if the output directory still has zero MP4s, including an all-filtered empty batch.

Top Videos duplicate state lives in
`rendered-clips/top-videos/processed_sources.json`. It records successful source identities and
content fingerprints, is backfilled from complete Git history, and is checked both against
historical publications and within the current batch. Renaming a title or rediscovering a source
therefore does not make the same clip publishable again.

### Daily ARK Invest Videos

`.github/workflows/daily-ark-invest-videos.yml` discovers new Cathie Wood videos from the ARK
Invest feed, resolves the official Wistia media embedded on the matching ARK article, and renders
a translated KC Desktop clip. YouTube is a secondary source, not the primary delivery path.

- `rendered-clips/ark-invest/wistia_sources.json` is the durable, committed source ledger. It maps
  an exact canonical ARK article URL/guid, RSS slug, title, and publication date to a previously
  verified Wistia media ID. A ledger hit is still checked against live official Wistia metadata;
  mismatched or conflicting entries are ignored rather than guessed or overwritten.
- On a new ledger miss, discovery requests the canonical ARK page and the text-only Jina reader,
  then makes one Tavily Extract request for that exact public article. Tavily is only a discovery
  transport: its result URL must canonicalize to the requested ARK URL, and it can supply only a
  candidate Wistia ID. An isolated headless Chrome fetch is the final discovery fallback. Every
  candidate is checked against official Wistia metadata plus the RSS title/series/date, with a
  minimum positive binding and winner margin before selection. All video bytes, metadata, and
  captions come from ARK's official Wistia player and CDN.
- `fast.wistia.com/embed/medias/<id>.json` supplies progressive MP4 assets. The processor selects
  the highest public asset at or below 720p, downloads it with resumable curl retries, and falls
  back to Wistia's official HLS master if the progressive asset fails validation. Both paths must
  pass ffprobe video-stream and duration checks; a complete Wistia failure activates the YouTube
  fallback rather than ending the item early.
- Official timed English Wistia captions are converted directly to the repository transcript JSON
  format. Whisper remains the fallback when captions are absent or malformed.

- YouTube extraction uses `yt-dlp[default]`, including `yt-dlp-ejs`, with an explicit Node.js 24
  runtime and `--js-runtimes node` for both search and download commands when Wistia resolution
  is unavailable. This runtime is part of the YouTube fallback contract because current YouTube
  extraction requires external JavaScript challenge solving.
- When the feed contains a processable video, the workflow starts the pinned
  `bgutil-ytdlp-pot-provider:1.3.1` service on runner-local port 4416 and installs the matching
  Python plugin. Search and download commands point the plugin at that local service, and the
  downloader tries yt-dlp's `mweb` client first so the provider can supply the PO token used to
  pass YouTube's datacenter-address challenge. The container is stopped in an `always()` cleanup
  step; no personal browser cookies are copied into the repository or Action.
- `rendered-clips/ark-invest/processed_urls.json` is updated only for successful videos. A failed
  source remains eligible for the next scheduled retry.
- A newly discovered Wistia mapping is written atomically to the source ledger only after the
  full source validation, transcript/planning, render, and final MP4 checks succeed. Repeated
  mappings are byte-stable; URL-to-ID and ID-to-URL conflicts are never automatically replaced.
- Multiple selected videos are isolated: any successful video is retained and recorded; the
  processor exits non-zero only when a non-empty batch has zero successes.
- The workflow uses a one-commit checkout and initially fetches only recent main history before
  rebasing a publication commit, with the same metadata-only unshallow fallback used by Show.

### Immediate WebDAV Reconciliation

The Show and Top Videos workflows invoke `tools/sync_rendered_clips_to_jianguoyun.py`
immediately after the `rendered-clips/` commit step. The script recursively discovers MP4s in
the workflow's source directory and flattens them into the appropriate category directory:

```text
/我的坚果云/KCdesk/Ops/<delivery-date>/BBG Show/<clip>.mp4
/我的坚果云/KCdesk/Ops/<delivery-date>/BBG Top Videos/<clip>.mp4
```

Remote path components are encoded independently so Chinese titles remain valid WebDAV paths.
Names that become identical after sanitization receive a stable content-derived suffix.

The reconciliation is idempotent per file:

1. Create each missing WebDAV collection; an already-existing collection is success.
2. Inspect the remote filename.
3. If the remote and local byte sizes are equal and non-zero, skip the upload.
4. If the file is missing or its size differs, upload it and verify the final remote size.

The remote-size check prevents routine scheduled runs, workflow reruns, and the downstream
reconciler from uploading the same completed file again. It also ensures that a truncated remote
file is replaced instead of being mistaken for a completed delivery.

WebDAV availability must not undo a completed video publication. Once at least one verified clip
has been committed, an immediate WebDAV error is reported as an Action warning and the already
published Action remains green. The next workflow rerun and the downstream reconciler can fill
the missing files. Top Videos is green with one or more delivered clips; a zero-MP4 batch is red.

The GitHub Actions integration requires exactly these repository secrets:

| Secret | Purpose |
| --- | --- |
| `JIANGUOYUN_WEBDAV_URL` | Jianguoyun WebDAV HTTPS endpoint. |
| `JIANGUOYUN_WEBDAV_USERNAME` | Jianguoyun WebDAV account name. |
| `JIANGUOYUN_WEBDAV_PASSWORD` | Jianguoyun application-specific WebDAV password. |

Secret values must never appear in this document, committed configuration, command output, or
diagnostic logs.

### Downstream And Manual Recovery

The `yt-feng/rpt_edit` operations repository provides a second reconciliation layer. Its
Jianguoyun sync runs hourly over the latest three delivery dates and uploads only files still
missing from the same date/category layout. This is deliberately redundant with the immediate
post-commit upload: either layer can repair a transient omission without creating duplicate
remote files.

Manual recovery uses `.github/workflows/sync-jianguoyun.yml` and is selected by **delivery
date**, not by guessing a Bloomberg content date:

- For delivery date `P`, reconcile Show from `rendered-clips/(P-1)` into
  `P/BBG Show/`.
- For delivery date `P`, reconcile Top Videos from `rendered-clips/top-videos/P` into
  `P/BBG Top Videos/`.

The manual path performs reconciliation only. Existing equal-size files are skipped, missing or
truncated files are uploaded, unrelated files in the delivery folder are left untouched, and no
video is regenerated.

### Rendered Clip Retention

GitHub keeps `rendered-clips/` as a short retry cache, not a permanent media archive. The
standalone `.github/workflows/cleanup-rendered-clips.yml` workflow removes rendered Show and Top
Videos date folders older than 72 hours. Jianguoyun remains the durable operator-facing copy.

The standalone cleanup workflow uses a shallow sparse checkout and runs
`tools/cleanup_rendered_clips.py --git-index`. In that mode the script reads date directories
from the Git tree and removes expired paths with `git rm --sparse`, so the runner does not need
to materialize MP4 blobs just to delete them. The daily producer workflows still call the same
script in normal worktree mode after rendering clips locally.

### Concurrency And Failure Boundaries

The Show and Top Videos workflows use separate concurrency groups with
`cancel-in-progress: false`. Runs of the same producer are serialized, while Show and Top Videos
may publish concurrently. Their distinct category directories prevent filename collisions; the
idempotent collection creation and per-file size checks make concurrent delivery safe.

The boundaries are:

- download, transcription, planning, rendering, verification, and Git publication are producer
  responsibilities;
- `main` plus the committed ledgers are the authoritative history;
- immediate WebDAV sync is best-effort delivery and cannot invalidate already-committed clips;
- hourly `rpt_edit` and manual delivery-date reconciliation repair omissions.

### Architecture Document Maintenance

`ARCHITECTURE.md` is part of every production pipeline change. A change that modifies a schedule,
workflow stage, date mapping, output or remote directory, duplicate ledger, secret contract,
concurrency rule, publication criterion, or recovery path must update this document in the same
commit or pull request. Replace stale statements instead of appending contradictory notes, date
material production contracts, and document secret names only—never their values.

## yt-dlp Test Results And Cloud Shape

`yt-dlp` is the better default HLS downloader/remuxer, but it is not a complete replacement for Bloomberg page discovery in this environment.

Tested on 2026-06-09 against:

```text
https://www.bloomberg.com/news/videos/2026-06-03/dalio-ai-bubble-to-burst-as-wealth-converts-to-money-video
```

Observed behavior:

- Direct `yt-dlp` against the Bloomberg page timed out without proxy.
- Direct `yt-dlp` against the Bloomberg page through the cached proxy reached Bloomberg but got HTTP 403.
- `yt-dlp` does not support the Haystack mirror page URL as an extractor.
- Haystack's static HTML exposed the real HLS master:

```text
https://d2ufudlfb4rsg4.cloudfront.net/bloomberg/EzhiMr9I/adaptive/EzhiMr9I_master.m3u8
```

- `yt-dlp` downloaded that direct HLS URL successfully and produced a verified MP4.
- The integrated Haystack path selected:

```text
https://d2ufudlfb4rsg4.cloudfront.net/bloomberg/EzhiMr9I/adaptive/hls_manifests/EzhiMr9I_hd720.m3u8
```

- Verification output from the integrated path:
  - Downloader: `yt-dlp`, direct CDN, no proxy needed
  - Fragments: 89
  - Duration: 266.60 seconds
  - Size: 31.1 MiB
  - Video: H.264, 1280x720
  - Audio: AAC

Recommended cloud deployment shape:

- Keep this repo's Bloomberg/Haystack discovery code as the page-to-HLS resolver.
- Use `yt-dlp` as the first HLS downloader with `--concurrent-fragments`, retries, and MP4 remux. Prefer direct CDN download first, then proxy fallback.
- Keep `proxy_hls_downloader.py` as a fallback for environments where `yt-dlp` cannot use the available proxy or where per-segment curl diagnostics are needed.
- Use Python 3.10+ for the host image. The local Python 3.9 run works, but current `yt-dlp` warns that Python 3.9 support is deprecated.
- Install `ffmpeg` and `ffprobe` on the host image. Install Python dependencies with `python3 -m pip install -r requirements.txt`.
- Store proxy subscription material in environment variables or ignored runtime files, never in git.

## Fallback Data Flow

If Bloomberg's `embed` manifest does not expose a usable `streams[].url`, inspect `performance` resources from `chrome_media_probe.applescript`.

Treat `pubads.g.doubleclick.net/ondemand/hls/.../master.m3u8` as a fallback source only. It can be valid HLS, but it is a DAI path and may include ad segments, lower initial variants, or extra discontinuities. Prefer Bloomberg delivery playlists such as `bbgvod-...fastly.net/...FHD5000.m3u8` or `bbgvod-...akamaized.net/...FHD5000.m3u8` whenever available.

## Why The 2026-06-08 Run Was Slower

The 2026-06-05 run was straightforward because the page quickly exposed the Bloomberg LOOP/HD HLS URL in the browser resource list:

```text
https://www.bloomberg.com/media-manifest/videos/LOOP/HD/b5f7dc2a-2355-4c06-93a9-bc85306af160.m3u8?idType=BMMP
```

The 2026-06-08 page initially exposed a `pubads.g.doubleclick.net/ondemand/hls/...` DAI playlist in `performance` resources. That playlist was downloadable, but the first obvious media playlist was only `SD600`, and the 1080p DAI path could include ad-related segments. The correct optimization was to ignore that as the primary source, fetch Bloomberg's `media-manifest/embed` JSON by asset ID, and then use the direct Bloomberg LOOP/HD stream URL from `streams[]`.

The download itself also looked more stalled than it was because the downloader consumed futures with `pool.map`, which returns results in input order. One slow early segment could block progress printing even while later segments were already downloaded. This is now fixed by consuming futures with `as_completed`.

## Known Runs

Target page:

```text
https://www.bloomberg.com/news/videos/2026-06-10/the-china-show-6-10-2026-video
```

Asset ID:

```text
bb052e15-6e0f-414e-9b25-12f4a46c3a20
```

Selected 1080p HLS variant:

```text
https://bbgvod-s3-us-east1-zenko.global.ssl.fastly.net/vod/m/MTAyNTM1MTA/Q2xvdWRfMTQxODMwNQ/Thechinashow61026/Thechinashow61026FHD5000.m3u8
```

Final output:

```text
downloads/the_china_show_2026_06_10_1080p.mp4
```

Download notes:

- Direct BRP discovery timed out locally.
- Pure proxy-mode BRP discovery found the matching asset ID.
- Direct and proxied `yt-dlp` timed out at the HLS manifest fetch step.
- The built-in segmented downloader completed 621 segments with 32 workers and produced the verified MP4.
- The local strategy cache now prefers proxy-mode BRP discovery plus the built-in segmented downloader for Bloomberg pages on this machine.

Verified properties:

- Video: H.264, 1920x1080, 29.97 fps
- Audio: AAC
- Duration: 6139.33 seconds
- Size: 3,915,689,156 bytes, about 3.6 GiB
- Bit rate: 5,102,429 bps

Target page:

```text
https://www.bloomberg.com/news/videos/2026-05-27/the-china-show-5-27-2026-video
```

Asset ID:

```text
d75c72e1-0001-49ce-8ee9-4ce59c629e52
```

Selected 1080p HLS variant:

```text
https://bbgvod-s3-us-east1-zenko.global.ssl.fastly.net/vod/m/MTAyMzk2Nzk/Q2xvdWRfMTQwNzQzMw/TCS05272026v2/TCS05272026v2FHD5000.m3u8
```

Final output:

```text
downloads/the_china_show_2026_05_27_1080p.mp4
```

Download notes:

- `yt-dlp` direct Fastly download reached the tail of the file and then failed with connection errors and skipped fragments.
- The built-in fallback downloader completed all 559 segments after retrying failures.
- Strict remux hit an isolated corrupt AAC packet; the corrupt-packet-tolerant remux path produced the final MP4.

Verified properties:

- Video: H.264, 1920x1080
- Audio: AAC
- Duration: 5513.31 seconds
- Size: 3,515,773,239 bytes, about 3.3 GiB
- Bit rate: 5,101,508 bps

Target page:

```text
https://www.bloomberg.com/news/videos/2026-06-04/the-china-show-6-4-2026-video
```

Asset ID:

```text
60917b5e-c2fc-4063-8e1e-7021324686ea
```

Selected 1080p HLS variant:

```text
https://bbgvod-s3-us-east1-zenko.global.ssl.fastly.net/vod/m/MTAyNDgyNDA/Q2xvdWRfMTQxNDEzMw/1870f065-3f58-431f-a613-b8e675c5155d/1870f065-3f58-431f-a613-b8e675c5155dFHD5000.m3u8
```

Final output:

```text
downloads/the_china_show_2026_06_04_1080p.mp4
```

Verified properties:

- Video: H.264, 1920x1080, 29.97 fps
- Audio: AAC
- Duration: 5507.87 seconds
- Size: about 3.3 GB

Target page:

```text
https://www.bloomberg.com/news/videos/2026-06-05/the-china-show-6-5-2026-video
```

Selected master manifest:

```text
https://www.bloomberg.com/media-manifest/videos/LOOP/HD/b5f7dc2a-2355-4c06-93a9-bc85306af160.m3u8?idType=BMMP
```

Selected 1080p HLS variant:

```text
https://bbgvod-s3-us-east1-zenko.global.ssl.fastly.net/vod/m/MTAyNDk0MjM/Q2xvdWRfMTQxNTEzNQ/Thechinashow562026/Thechinashow562026FHD5000.m3u8
```

Final output:

```text
downloads/the_china_show_2026_06_05_1080p.mp4
```

Verified properties:

- Video: H.264, 1920x1080, 29.97 fps
- Audio: AAC
- Duration: 5528.69 seconds
- Size: about 3.3 GB

Target page:

```text
https://www.bloomberg.com/news/videos/2026-06-08/the-china-show-6-8-2026-video
```

Asset ID:

```text
479ef363-55bb-4fa0-a489-b58aed39ceb7
```

Selected master manifest:

```text
https://www.bloomberg.com/media-manifest/videos/LOOP/HD/479ef363-55bb-4fa0-a489-b58aed39ceb7.m3u8?idType=BMMP
```

Selected 1080p HLS variant:

```text
https://bbgvod-s3-us-east1-zenko.global.ssl.fastly.net/vod/m/MTAyNTEyODM/Q2xvdWRfMTQxNjczMA/Thechinashow6826/Thechinashow6826FHD5000.m3u8
```

Final output:

```text
downloads/the_china_show_2026_06_08_1080p.mp4
```

Verified properties:

- Video: H.264, 1920x1080, 29.97 fps
- Audio: AAC
- Duration: 5682.04 seconds
- Size: about 3.4 GB

Target page:

```text
https://www.bloomberg.com/news/videos/2026-06-09/the-china-show-6-9-26-video
```

Asset ID:

```text
b13d3699-89f2-401b-bf43-4fd85f10f9dc
```

Embed manifest:

```text
https://www.bloomberg.com/media-manifest/embed?id=b13d3699-89f2-401b-bf43-4fd85f10f9dc&variant=LOOP&streamType=HD
```

Selected 1080p HLS variant:

```text
https://bbgvod-s3-us-east1-zenko.akamaized.net/vod/m/MTAyNTI0MDQ/Q2xvdWRfMTQxNzU1Nw/TheChinashow6926/TheChinashow6926FHD5000.m3u8
```

Final output:

```text
downloads/the_china_show_6_9_26_2026_06_09_1080p.mp4
```

Download properties:

- Downloader: `yt-dlp`, direct Akamai CDN, no proxy needed
- Workers: 32 concurrent fragments
- Fragments: 568
- Total download time: 4 minutes 53 seconds
- Average transfer rate: 11.94 MiB/s

Verified properties:

- Video: H.264, 1920x1080, 29.97 fps
- Audio: AAC
- Duration: 5599.29 seconds
- Size: 3,571,427,767 bytes, about 3.4 GiB
- Bit rate: 5,102,683 bps

## Operational Commands

Daily download:

```bash
python3 tools/download_bloomberg_video.py \
  --url 'https://www.bloomberg.com/news/videos/2026-06-09/the-china-show-6-9-26-video'
```

Discovery-only dry run:

```bash
python3 tools/download_bloomberg_video.py \
  --url 'https://www.bloomberg.com/news/videos/2026-06-09/the-china-show-6-9-26-video' \
  --dry-run \
  --keep-tmp
```

One-time local proxy subscription setup:

```bash
mkdir -p tmp
printf '%s\n' '<proxy subscription URL>' > tmp/proxy_subscription_url.txt
chmod 600 tmp/proxy_subscription_url.txt
```

Manual debug commands remain useful when the orchestrator cannot classify a new Bloomberg page shape.

Explicit visible-Chrome fallback:

```bash
python3 tools/download_bloomberg_video.py \
  --url 'https://www.bloomberg.com/news/videos/2026-06-09/the-china-show-6-9-26-video' \
  --fetch-mode chrome \
  --dry-run \
  --keep-tmp
```

Activate the page manually:

```bash
osascript tools/activate_bloomberg_tab.applescript 'the-china-show-6-5-2026-video'
```

Probe media URLs manually from the active Chrome tab:

```bash
osascript tools/chrome_media_probe.applescript > tmp/media_probe.json
```

Fetch a Bloomberg manifest via Chrome:

```bash
osascript tools/chrome_fetch_text.applescript 'https://www.bloomberg.com/media-manifest/videos/LOOP/HD/b5f7dc2a-2355-4c06-93a9-bc85306af160.m3u8?idType=BMMP' > tmp/master_fetch.json
```

Fetch the preferred metadata manifest by asset ID:

```bash
osascript tools/chrome_fetch_text.applescript \
  'https://www.bloomberg.com/media-manifest/embed?id=b13d3699-89f2-401b-bf43-4fd85f10f9dc&variant=LOOP&streamType=HD' \
  > tmp/master_fetch_2026_06_09_loop_hd.json
```

Test a proxy subscription through Google 204:

```bash
python3 tools/proxy_hls_downloader.py \
  --subscription tmp/proxy_sub.raw \
  --playlist-url 'about:blank' \
  --proxy-test-url 'https://www.google.com/generate_204' \
  --work-dir tmp/google_proxy_test \
  --google-doh
```

Download and remux a known HLS variant manually:

```bash
python3 tools/proxy_hls_downloader.py \
  --subscription tmp/proxy_sub.raw \
  --playlist-url 'https://bbgvod-s3-us-east1-zenko.global.ssl.fastly.net/vod/m/MTAyNDk0MjM/Q2xvdWRfMTQxNTEzNQ/Thechinashow562026/Thechinashow562026FHD5000.m3u8' \
  --work-dir tmp/hls_work \
  --output downloads/the_china_show_2026_06_05_1080p.mp4 \
  --workers 16 \
  --google-doh \
  --referer 'https://www.bloomberg.com/news/videos/2026-06-05/the-china-show-6-5-2026-video'
```

Verify output:

```bash
ffprobe -v error \
  -show_entries format=duration,size,bit_rate \
  -show_entries stream=index,codec_type,codec_name,width,height,avg_frame_rate \
  -of json downloads/the_china_show_2026_06_05_1080p.mp4
```

## Security And Git Hygiene

- Keep proxy subscription files under `tmp/`.
- Keep downloaded media under `downloads/`.
- `.gitignore` excludes `tmp/`, `downloads/*.mp4`, `.DS_Store`, `yt-dlp` partials, remux temp files, and logs.
- Keep transcript plaintext under ignored `work/` paths. Only validated `.cms` files belong under `transcripts/`.
- Keep the transcript archive private key and passphrase off GitHub and out of this repository; only the recipient certificate is public.
- Do not paste or commit decoded subscription contents, proxy credentials, HLS segment caches, or full media files.
- Commit only helper scripts, documentation, and non-sensitive configuration.

## Failure Modes

- `curl` cannot resolve proxy hostnames:
  - Use `--google-doh` first. It resolves proxy hostnames through DNS-over-HTTPS and injects curl `resolve` entries without using Chrome.
  - Use `--chrome-doh` only as a manual legacy fallback.

- Terminal cannot reach Bloomberg or its CDN:
  - Prefer cached URL-to-asset mappings plus Bloomberg `media-manifest/embed`.
  - Use `--fetch-mode chrome` only when page discovery is required and the background paths cannot classify the URL.
  - Use the normalized proxy path for Bloomberg CDN HLS segment downloads only after direct CDN download fails.
  - Small manifest and playlist fetches use bounded `curl --max-time` requests, so this failure should surface as a `FetchError` rather than an indefinitely quiet command.
  - If direct embed-manifest fetch fails while an `assetId` is already known, the orchestrator tries the proxy manifest path automatically.

- `yt-dlp` fails near the tail of a large HLS download:
  - The orchestrator removes matching `.part` and `.ytdl` files before trying the next backend.
  - In `--download-backend auto`, it falls back to the built-in segmented downloader instead of asking for manual cleanup.
  - Keep `--yt-dlp-proxy-mode auto`; direct CDN is still the fastest path when it succeeds, and proxy mode remains a fallback.

- Historical Bloomberg page resolves to the wrong episode:
  - Do not trust the first `currentVideo.assetId`.
  - Prefer a playlist item `assetID` whose `url` exactly matches the requested Bloomberg path.
  - Segment caches are keyed by selected playlist URL, so a stopped wrong-source run cannot be remuxed as another episode.

- HLS playlist has `#EXT-X-KEY`:
  - Stop and inspect. Do not attempt DRM or protected-content bypass.

- Some segments fail:
  - Each segment downloads to a temp file and is moved into place only after curl succeeds.
  - The fallback downloader retries only missing or failed segments for `--segment-rounds` rounds. The default is 3.
  - If all rounds fail, the downloader writes `segment_failures.json` under the work directory.
  - Re-running the same command reuses already downloaded non-empty segment files and adds `.ok` markers for older caches.

- Remux fails on an isolated corrupt AAC packet:
  - The fallback downloader first tries strict stream copy remux.
  - If strict remux fails, it retries with `-fflags +genpts+discardcorrupt -err_detect ignore_err`.
  - Both attempts write to `<output>.remuxing.mp4` and replace the final MP4 only after success.

- Progress output appears idle:
  - Older downloader revisions printed results in playlist order, so a slow early segment hid later completed segments.
  - Current downloader revisions report by completion order. If output is still quiet, inspect `tmp/<work-dir>/segments` for file growth.

- Page exposes a `pubads.g.doubleclick.net/ondemand/hls` URL first:
  - Do not assume it is the best source.
  - Use the asset ID to fetch Bloomberg `media-manifest/embed` and prefer direct LOOP/HD `bbgvod` sources.

## Extension Points

- Add support for more proxy subscription formats in `normalize_proxy`.
- Add proxy speed benchmarking instead of using the first working proxy.
- Add subtitle playlist download and sidecar `.vtt` export if needed.
- Add a scheduled "latest episode" resolver if the workflow needs to discover the newest Bloomberg China Show URL automatically instead of receiving the URL from the user.

## Speaker Clip Rendering Pipeline

This repo also supports extracting specific speaker segments from Bloomberg episodes and rendering them as vertical short videos with bilingual subtitles, styled identically to the local `vid_cut` pipeline.

### Pipeline Overview

```text
Download video (download_bloomberg_video.py)
    ↓
Transcribe speaker segment only (faster-whisper, base model, CPU)
    ↓
Plan highlights with DeepSeek (plan_speaker_highlights.py)
    ↓
Generate overlay PNGs (render_overlays_pillow.py)
    ↓
Composite with ffmpeg (render_clips_linux.py)
    ↓
Upload final clips as artifact
```

### GitHub Actions Workflow

Workflow: `.github/workflows/cut-speaker.yml` ("Cut Speaker Clips (full render)")

Inputs:
- `url`: Bloomberg video page URL
- `speaker`: Speaker name (e.g. "Wang Yi")
- `speaker_context`: Role/affiliation (e.g. "Goldman Sachs, head of China real estate research")
- `segment_start` / `segment_end`: Known time range (seconds) where the speaker appears
- `min_clip_seconds` / `max_clip_seconds`: Target clip duration bounds (default 20-90s)

Secrets required:
- `DEEPSEEK_API_KEY`: For highlight planning and subtitle translation
- `BLOOMBERG_PROXY_SUBSCRIPTION_URL` (optional): Fallback for video download
- `HF_TOKEN` (optional): Higher HuggingFace rate limit for Whisper model download

### Rendering Components

- `tools/render_overlays_pillow.py`
  - Linux replacement for the macOS Swift renderer (`render_text_overlays.swift` in vid_cut).
  - Reads the same `overlay_batch.json` format: a list of jobs with kind `static` or `subtitle`.
  - Produces transparent PNG overlays using Pillow.
  - Requires `fonts-noto-cjk` on Ubuntu for CJK text rendering.
  - Static overlay (1080×1920): 3-line title with yellow keyword highlights, "KC桌面" watermark, CTA text.
  - Subtitle overlays (1080×430): Chinese text + English text with per-phrase yellow highlights.
  - Text shadow: black with gaussian blur, matching the Swift renderer's visual output.

- `tools/plan_speaker_highlights.py`
  - Generates `highlight_plan.json` in the exact format expected by the renderer.
  - Uses DeepSeek to split the speaker segment into clips and produce bilingual subtitles.
  - Output format per clip: `start`, `end`, `title`, `title_lines[3]`, `title_highlights`, `subtitles[]`.
  - Each subtitle: `start`, `end`, `relative_start`, `relative_end`, `zh`, `en`, `zh_highlights`, `en_highlights`.
  - Applies sensitive-word filtering (投资 → **, 股票 → 权益资产, etc.) in the prompt.

- `tools/render_clips_linux.py`
  - Port of `vid_cut/render_highlight_clips.py` for Linux.
  - Calls `render_overlays_pillow.py` to generate PNGs, then composites with ffmpeg.
  - Uses `libx264` encoder (no VideoToolbox dependency).
  - The interview occupies 1080×768 at y=420. Timed caption, commentary and KC insert layers use the coordinates in `tools/kc_layout.py`.
  - Starting on the 2026-12-27 Shanghai production day, `tools/kc_opening.py` selects a body frame near the clip midpoint between inserts. The renderer seeks once and uses the regular picture, caption and comment filters to make a full-frame poster.
  - The poster is visible for timestamps below 0.1 seconds. Through the rest of the first three seconds the renderer frames the 992×558 interview from the source, independently of the narrower body crop. The original audio and subtitle timeline run continuously.
  - No throttling (SIGSTOP/SIGCONT) since Actions runners have no thermal concern.

- `tools/extract_speaker_clips.py`
  - Full-auto mode: transcribes entire video, uses DeepSeek to find speaker segments, cuts raw clips.
  - Useful for discovery when segment timestamps are not yet known.
  - Name variant matching: handles ASR name order differences (Wang Yi ↔ Yi Wang).

- `tools/cut_speaker_segment.py`
  - Lightweight mode: takes known segment timestamps, transcribes only that segment, cuts clips.
  - Does not produce styled overlays (raw cuts only).

### Visual Output Specification

Final clips match the vid_cut竖版 format:

- Resolution: 1080×1920 (9:16 vertical)
- Background: source video cropped/scaled/darkened with noise
- Main video: cropped (no Bloomberg top/bottom chrome), positioned at y=690
- Title: 3-line bold white text with yellow highlights, positioned at y=250-676
- Subtitle panel: black semi-transparent bar from y=1110 to bottom
- Chinese subtitle: bold, up to 52px, yellow keyword highlights
- English subtitle: bold, up to 52px, 94% alpha
- Watermark: "KC桌面" at y=1668
- CTA: "更多宏观信息，关注公众号KC桌面" at y=1586
- Audio: fade in 3s, fade out 5s, light compression/EQ

### Whisper Model Caching

The workflow caches the Whisper model at `~/.cache/huggingface/hub/models--Systran--faster-whisper-base` using `actions/cache@v4`. First run downloads ~150MB; subsequent runs restore from cache instantly. The script also retries on HuggingFace 429 rate limits with exponential backoff.
