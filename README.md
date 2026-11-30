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
workflow checks the current Weekend episode first, then drains older unprocessed
episodes. A committed terminal-state ledger prevents a rendered or intentionally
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
layout. Bilingual subtitles and KC commentary occupy 1,284 pixels of the
height, including 976 pixels for the commentary. The black-and-gold layout
centers the headline below an 84-pixel black top margin and keeps the guest
in a separate byline. Each commentary card uses a single regular-weight paragraph
at 48 pixels on the 1080p canvas with two or three phrases highlighted in gold. The centered KC slogan follows the last commentary line and sits above the gray
footer, which credits the footage and cited research alongside the
disclaimer and production note. Both China Show and Bloomberg Weekend use the
same crop for widescreen Bloomberg footage. At 1080p it starts 116 pixels
below the top and keeps 72% of the source height. The remaining image fits
inside the interview window with its original proportions. Each commentary card stays
on screen across several lines of dialogue. The planner uses
`DEEPSEEK_API_KEY` to search for background material and stores the source
URL and supporting excerpt with each cited card in `highlight_plan.json`.

The first line and the closing seconds stay on the speaker. Between them,
the renderer looks for subtitle boundaries roughly five to six seconds apart
for 2.6–3-second cutaways. It selects a matching original illustration or
composes a figure from the passage’s comparisons, amounts and questions.
An image or figure can reappear after at least a minute. The footer identifies
AI-generated material. [Original image library](tools/assets/kc_cutaways/SOURCES.md)

To choose the image for a cutaway, add an entry such as
`{"slot": 1, "path": "art/cinema.jpg"}` to the clip's `cutaway_images` array.
Slot numbers start at one, and paths are relative to the plan.
Existing entries with a numeric `start` keep that exact time when the full
cutaway fits between the opening and closing shots.

To replay one published clip on GitHub Actions, open **Test China Show Overlay**,
select the branch containing the layout, and enter `published_plan_date`,
`published_ref` (the commit containing the archived plan), and the one-based
`clip_index`. The workflow reads the show type and source identity from that
archive for both China Show and Bloomberg Weekend. An optional
`preview_headline` accepts an editor’s exact wording. With an empty headline,
the archived daily title is used. For a layout-only comparison, enter a successful
preview ID in `reviewed_run` to reuse its Chinese subtitles and KC copy. Both paths keep the original programme audio,
English dialogue and cue timings. They check Chinese subtitles in context, using the official timed English captions
when available. They then research and write the KC cards and select the cutaways. The artifact holds the MP4, editorial
plan, and receipt for 14 days. Web results and generated commentary can change
between runs. Pin both the code commit and the archive commit when comparing
revisions.

If a previously published show has a recorded speaker-planning failure, set
`repair_failed_speakers=true` with its explicit `show_date`. This retries only
the failed speakers and appends eligible clips while preserving existing MP4s.
New runs fail on actual speaker-planning errors instead of publishing an
incomplete show as successful; intentional content exclusions remain valid.

## Daily Bloomberg Top Videos

`.github/workflows/daily-top-videos.yml` runs at 06:00 Beijing time every day.
It opens `https://www.bloomberg.com/videos`, extracts up to nine current Top
Videos, and appends up to three fresh, eligible backup candidates from Bloomberg
Television's official YouTube feed. Shorts, live/full episodes, duplicates, and
sensitive-topic items are excluded. Each source is downloaded, transcribed, and
rendered as a KC Desktop vertical clip. If at least one candidate succeeds, all
successful clips are committed and individual failures are reported as warnings;
the batch fails only when every processable candidate fails. Generated files go to:

```text
rendered-clips/top-videos/YYYY-MM-DD/
```

Manual dispatch accepts optional `run_date`, `page_url`, `max_videos`, and
`font_preset` inputs. `run_date` defaults to today in `Asia/Shanghai`.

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
