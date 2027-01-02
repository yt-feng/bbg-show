# bbg China Show Download

One-command workflow for downloading Bloomberg video pages through the direct-first background path, without using the foreground Chrome browser by default. The proxy subscription is only a fallback.

Install Python dependencies:

```bash
python3 -m pip install -r requirements.txt
```

Daily use:

```bash
python3 tools/download_bloomberg_video.py \
  --url 'https://www.bloomberg.com/news/videos/2026-06-09/the-china-show-6-9-26-video'
```

The script resolves the Bloomberg asset ID, fetches Bloomberg's media manifest directly, selects the best non-ad HLS variant, downloads it with `yt-dlp` when available, falls back to the proxy-backed downloader only if needed, remuxes to MP4, verifies the output with `ffprobe`, and cleans the temporary work directory. The fallback downloader retries failed segments by round and writes the final MP4 atomically after remux succeeds.

It also accepts direct HLS, Haystack mirror, and YouTube watch URLs. YouTube
downloads use `yt-dlp[default]` with an external JavaScript runtime such as
Node.js 22 or newer:

```bash
python3 tools/download_bloomberg_video.py \
  --url 'https://d2ufudlfb4rsg4.cloudfront.net/bloomberg/EzhiMr9I/adaptive/EzhiMr9I_master.m3u8'

python3 tools/download_bloomberg_video.py \
  --url 'https://www.haystack.tv/v/ray-dalio-ai-bubble-burst-wealth-converts-money'

python3 tools/download_bloomberg_video.py \
  --url 'https://www.youtube.com/watch?v=VIDEO_ID'
```

Default discovery is non-invasive: it reuses cached URL-to-asset mappings when available, otherwise uses Bloomberg's BRP background endpoint, then fetches the embed manifest and CDN playlist directly. If direct embed-manifest fetch fails and a proxy is configured, the script tries the proxy path automatically. The foreground Chrome browser is used only when explicitly requested with `--fetch-mode chrome`.

The script also keeps an ignored local route cache at `tmp/download_strategy.json`. If this machine repeatedly times out on direct Bloomberg or `yt-dlp` paths, later Bloomberg runs can start from the last successful route, currently pure proxy-mode BRP discovery plus the built-in segmented downloader.

One-time local proxy setup:

```bash
mkdir -p tmp
printf '%s\n' '<proxy subscription URL>' > tmp/proxy_subscription_url.txt
chmod 600 tmp/proxy_subscription_url.txt
```

`tmp/`, downloaded MP4 files, partial download files, and remux temp files are ignored by git. Do not commit proxy subscriptions, decoded proxy nodes, segment caches, or downloaded video files.

Useful switches:

- `--dry-run`: discover and select the HLS URL without downloading.
- `--fetch-mode chrome`: manually fall back to the older visible-Chrome probe path.
- `--keep-tmp`: keep probe JSON, manifests, playlists, and segment work files.
- `--force`: replace an existing output file.
- `--workers 32`: control concurrent segment downloads.
- `--segment-rounds 3`: control fallback retry rounds for missing or failed HLS segments.
- `--download-backend auto|yt-dlp|custom`: default `auto` tries `yt-dlp` first and falls back to the built-in downloader.
- `--yt-dlp-proxy-mode auto|never|always`: default `auto` tries direct CDN download first, then uses the cached proxy through a local credential-hiding forwarder if direct download fails.
- `--no-strategy-cache`: ignore the local route cache and force the normal discovery/download order.

Known downloaded outputs:

- `downloads/the_china_show_2026_06_10_1080p.mp4`
- `downloads/the_china_show_2026_06_05_1080p.mp4`
- `downloads/the_china_show_2026_05_27_1080p.mp4`
- `downloads/the_china_show_2026_06_04_1080p.mp4`
- `downloads/the_china_show_2026_06_08_1080p.mp4`
- `downloads/the_china_show_6_9_26_2026_06_09_1080p.mp4`
- `downloads/dalio_ai_bubble_to_burst_as_wealth_converts_to_money_2026_06_03.mp4`

The workflow only downloads public media exposed by Bloomberg or the official
Bloomberg Television YouTube channel. It does not bypass DRM, paywall checks, or
encrypted streams.

## Daily Bloomberg show clips

`.github/workflows/daily-china-show.yml` runs at 03:00 Beijing time. Tuesday
through Saturday Beijing runs clip the previous day's Bloomberg China Show;
Sunday and Monday Beijing runs clip the previous day's Bloomberg Weekend. The
03:00 and 07:30 runs check the current Weekend episode first, then drain older
unprocessed episodes. A Sunday and Monday 09:17 catch-up checks only the
episode due that morning. A committed terminal-state ledger prevents a rendered or intentionally
skipped Weekend episode from being downloaded again after its clips expire. It
resolves China Show URLs from the official series page by publication date, with
verified long/short-year URLs as a fallback, then downloads the
episode, transcribes it, selects keynote guest speakers, renders 3-5 KC Desktop
formatted highlight clips per selected speaker, and commits the generated files
to:

```text
rendered-clips/YYYY-MM-DD/
```

Manual dispatch accepts optional `show_date`, `show_type`, `url`,
`max_speakers`, `clips_per_speaker`, and `font_preset` inputs. `show_type`
defaults to `auto`, which uses China Show for Monday-Friday show dates and
Bloomberg Weekend for Saturday-Sunday show dates. The default font preset is
`noto-serif-sc`.

The daily Show, Top Videos and ARK workflows use the same 1080 × 1920
layout. The 1080 × 768 interview window alternates between the source footage
and short KC observation cards or relevant original illustrations. Inserts last
2.6–3 seconds and follow nearby subtitle cues about every 5–6 seconds. The
renderer uses local face positions to frame each interview shot. When two speakers are too far
apart for one crop, it places them side by side. The headline
uses up to three lines at up to 138 pixels, with a separate guest byline.
Bilingual subtitles sit below the video. KC commentary keeps the full text
of each card, with regular type up to 36 pixels and gold highlights. The
footer credits footage and cited research alongside the disclaimer.

From 27 December 2026 (Beijing production date), fresh renders open with
about 0.1 seconds of the normal layout sampled near the middle of the clip.
The renderer skips KC inserts and favors interview frames with a visible
speaker, captions and commentary. A centered 992 × 558 live interview,
English subject, bilingual captions and topic diagram then run until the
three-second mark. Both switches preserve the original sound and clip length.

The planner stores each cited source URL and supporting excerpt with the
corresponding card in `highlight_plan.json`.

To replay one published clip on GitHub Actions, open **Test China Show Overlay**,
select the branch containing the layout, and enter `published_plan_date`,
`published_ref` (the commit containing the archived plan), and the one-based
`clip_index`. The workflow reads the show type and source identity from that
archive for both China Show and Bloomberg Weekend. An optional
`preview_headline` accepts an editor’s exact wording. With an empty headline,
the archived daily title is used. For a layout-only comparison, enter a successful
preview ID in `reviewed_run` to reuse its Chinese subtitles and KC copy. Both paths keep the original programme audio,
English dialogue and cue timings. They check Chinese subtitles in context, using the official timed English captions
when available. They then research and write the KC cards. The artifact holds the MP4, editorial
plan, and receipt for 14 days. Web results and generated commentary can change
between runs. Pin both the code commit and the archive commit when comparing
revisions.

If a previously published show has a recorded speaker-planning failure, set
`repair_failed_speakers=true` with its explicit `show_date`. This retries only
the failed speakers and appends eligible clips while preserving existing MP4s.
New runs fail on actual speaker-planning errors instead of publishing an
incomplete show as successful; intentional content exclusions remain valid.

## Daily video batches

The early check starts an empty day. The two later checks refill days with
fewer than five verified videos. Each batch selects up to nine primary
candidates and three backups. Same-day refills prefer eligible primary
sources for spare slots. Workers independently download, transcribe, plan
and render the selected clips. The collector checks for duplicates and
preserves earlier deliveries on the same day.

The collector saves media, manifests and source history in private WebDAV
storage. It verifies each delivered file by SHA-256 before recording the
delivery. The repository receives only encrypted transcript pairs from
this batch. Keep the WebDAV credentials and the separate staging directory
(`BATCH_WORKSPACE_ROOT`) in repository secrets.

Manual dispatch takes `run_date`, `page_url`, `max_videos`, `prefer_primary`
and `font_preset`. The date defaults to the current day in Asia/Shanghai.
To reuse existing results, supply the original date and `recover_run_id`.
If every candidate failed before rendering, start a new batch on the
current default branch. For missing files after successful delivery, run
the manual sync with the delivery date. It checks the receipt and recovers
matching copies without rendering again.

## Encrypted transcript archive

The daily Show, Top Videos, and ARK Invest workflows retain the full normalized
transcript for each successfully published, non-duplicate source under:

```text
transcripts/{shows,top-videos,ark-invest}/YYYY-MM-DD/
```

Only authenticated OpenSSL CMS ciphertext is committed. Each source produces a
content-addressed encrypted JSON file and an encrypted readable Markdown file;
plaintext transcripts remain in the ignored runner workspace and are never
staged. The repository contains only the public recipient certificate. The
private key and its passphrase are local operator material and must never be
added to this repository or to GitHub Actions secrets. See
`transcripts/README.md` for the archive format and cryptographic profile.
