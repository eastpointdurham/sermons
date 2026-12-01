# Sermon pipeline setup

Four GitHub Actions workflows run the pipeline. Each Sunday recording in the Drive
"Sermons" folder becomes:

1. **Upload Sermons to YouTube** (`upload_sermon.py`): a *private* YouTube draft and a
   podcast MP3 in Drive. Nothing is published.
2. **Update Sermon Archive** (`build_site.py`, hourly): the draft is transcribed and a
   transcript doc is filed. Its YouTube description is rewritten from the transcript.
3. **Make Social Reels** (`social_clips.py`): 2 to 3 draft vertical reels, each in two looks, plus a
   content plan, saved to Drive › Social Drafts › `<date> <title>`. Nothing is posted.

## One-time setup

### 1. Pushing from this Mac

GitHub no longer accepts account passwords for `git push`. Create a token once at
GitHub › Settings › Developer settings › Personal access tokens › Tokens (classic) ›
Generate new token, with the **repo** and **workflow** scopes. Paste it at the
`Password:` prompt; macOS Keychain remembers it.

### 2. Mint the two refresh tokens (on your Mac, signed in as the channel owner)

```
pip3 install google-auth-oauthlib
python3 get_refresh_token.py drive     # -> GOOGLE_DRIVE_REFRESH_TOKEN
python3 get_refresh_token.py youtube   # -> GOOGLE_YOUTUBE_REFRESH_TOKEN
```

Add both at GitHub › eastpointdurham/sermons › Settings › Secrets and variables ›
Actions › **New repository secret**. `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and
`ANTHROPIC_API_KEY` are already there.

### 3. Optional repository variables (same page, Variables tab)

| Variable | Default | What it does |
| --- | --- | --- |
| `UPLOAD_SINCE` | `2026-10-04` | Uploader ignores recordings dated earlier, so sermons already on YouTube are not duplicated |
| `SOCIAL_DRAFTS_FOLDER_ID` | a "Social Drafts" folder created next to the Sermons folder | Where draft reels land |

### 4. First runs

- Actions › **Upload Sermons to YouTube** › Run workflow with `dry_run = true`. Check
  the printed title and description.
- Actions › **Make Social Reels** › Run workflow (leave inputs blank) to make reels
  for the most recent sermon, or paste a Drive file id to redo a specific one.

## What each Sunday produces

Drive › Social Drafts › `<date> <title>`:
- `<date> reel N - <hook>.mp4`: finished drafts, 1080×1920, cut tight (long pauses,
  ums and stumbles out, a punch-in zoom at some cuts) in the bold brand look: the hook
  on screen for the first 2.5 s (below Instagram's top bar; left out when his opening
  words already say it), live captions with the spoken word on a sage highlight, and a
  soft music bed ducked under the voice. No end card: a reel loops, so it ends on the
  last word. Encoded high (CRF 16) so Instagram's recompression has the most to work with.
- `Social plan <date>`: each reel as an option, with ready-to-use copy for Instagram,
  Facebook and YouTube Shorts. No posting schedule: post whichever fit, whenever suits.

With the repo secret `ELEVENLABS_API_KEY` (a paid ElevenLabs plan), ElevenLabs
transcribes the sermon (Scribe), cleans each reel's voice (Voice Isolator) and makes
the music bed. Without it, if a call fails, or if it would take the month
past `ELEVENLABS_BUDGET` (default 0.85) of the plan's credits, the free fallbacks
stand in: Whisper, the local audio clean-up, a generated pad. Licensed
tracks dropped in a Drive folder named by the `SOCIAL_MUSIC_FOLDER_ID` variable take
priority for music.

## Tuning the reels

- `social/strategy.md` is what the clip picker reads. Keep it in step with the
  strategy doc.
- `social/brand.json` holds the colours and the end-card text; `reel_design.py` draws
  every graphic.
- Brand fonts: the Oakes Grotesk files are downloaded at run time from the private
  Drive font folder (never committed; this repo is public). Point the
  `SOCIAL_FONTS_FOLDER_ID` variable elsewhere if the folder moves.
- Looks: `"style"` in `social/brand.json` is `both` (every reel rendered as
  "(editorial)" and "(bold)"; post whichever fits), or `editorial` / `bold` for one.
  When picking: word-highlighted captions like (bold)'s keep muted viewers watching
  longer than a static caption line, so (bold) is the default. Reach for the calmer
  (editorial) look on a quiet or reflective moment, or a clip used as an invitation.
- Camera: `reframe.py` works like a camera operator. It follows the speaker's face,
  holds still for small moves, glides when he walks, and zooms in only as far as the
  source allows (`SOCIAL_MAX_UPSCALE`, default 2.1x for 1080p recordings). Run the
  workflow with `layout = framed` to show the full wide shot instead.
- Colour: `grade.py` measures each clip once (the speaker's face, neutral surfaces,
  the brightness spread) and applies one LUT: white balance anchored on neutrals and
  the face (hue only, so skin tones are never lightened or darkened), cleaner blacks,
  a capped exposure lift, a soft filmic curve and skin-protected vibrance. Set the
  `SOCIAL_GRADE` environment variable to `off` to skip it.
- Audio: `audio.py` measures each clip's noise floor, then removes rumble (75 Hz
  high-pass) and hiss (RNNoise, a small speech-trained neural denoiser that also
  clears hiss under the voice, then a light FFT pass set from that floor; the model
  is fetched at run time, `AUDIO_RNN_MODEL` picks it) and softens the pauses,
  before the loudness step, so normalising no longer swells the hiss between
  sentences. The podcast MP3 gets the same clean-up plus podcast loudness (-16 LUFS).
  Set `AUDIO_CLEAN` to `off` to skip it. The YouTube upload is the original file.
- Re-rendering a week after a design change: Actions › **Make Social Reels** › Run
  workflow with the sermon's Drive file id and `reuse_plan = true`. The same clips are
  rebuilt and replace the files in the same folder (Drive keeps the old versions).
  To make one reel longer, also set `extend_clip` (the reel number) and `extend_to`
  (seconds, at most 88 for Facebook): whole sentences are added, it ends on a full
  stop, and it never runs into another reel. Or set `start_at` and/or `end_at` to words from the
  sermon (e.g. "the whole church") to start or end that reel exactly there.
- Wide shots: when the speaker sits low in the crop, the camera zooms a little closer
  (up to 2.4x) and the captions move into the space above the head.
- Sharpest results come from 4K recordings: the vertical crop then needs no enlarging.

## Soundboard audio

Drop the board recording (WAV, MP3, M4A, AIFF or FLAC) in the Drive "Sermons"
folder with the service date in its name, like the video, e.g. `Board 10-11-26.wav`.
It may be the whole service. `board_audio.py` lines it up with the camera's own
sound (to the sample, correcting the small clock drift between the two), mixes a
little camera audio underneath for the room (`BOARD_ROOM_MIX`, default 0.2), and
uses it for the YouTube draft, the podcast MP3, the transcript and the reels. The
picture is copied, not re-encoded. A new recording waits up to `BOARD_WAIT_HOURS`
(default 2) for its board audio, then goes ahead with camera sound. If the files do
not clearly match, the camera audio is kept and the run log says why.
`BOARD_AUDIO=off` switches it off.

No board recording this week? Actions › **Upload Sermons to YouTube** › Run workflow
with `skip_board_wait = true` uploads straight away with camera sound.

## Trimming

Every upload is cut to the sermon itself (`trim_start.py`): it opens on the reading
("Now hear from the Gospel of Mark…", the book taken from the planning doc's
scripture) and ends just after the "Amen" of the prayer that closes the message.
The opening 20 and closing 12 minutes are transcribed and Claude picks the two
sentences; the YouTube draft and the podcast MP3 both use the cut. Each end is judged
on its own: when unsure, that end is left whole and the run log says why. The log's
`trim:` line shows where both cuts landed. `TRIM_TO_SCRIPTURE=0` switches it off.

## Colour and sound (YouTube)

After the trim, the YouTube video gets the same finishing as the reels, in one
encode: the reels' colour grade (`grade.py`, measured once over the whole sermon)
and the podcast's sound cleanup (`audio.py`), levelled to YouTube's -14 LUFS. The
podcast MP3 is made from that cleaned sound (only its loudness changes, to -16
LUFS). Grading re-encodes the picture and takes about real time on the runner (a
40-minute sermon adds ~40 minutes); the run log's `colour:` and `sound:` lines show
what was done. Quality: same size and frame rate as shot, picture at CRF 12 (visually
lossless; YouTube re-encodes everything to 8-bit for viewers anyway), sound as
uncompressed 24-bit PCM. When there is a soundboard recording it is synced in first,
so it is the board sound that gets cleaned and levelled. `SERMON_GRADE=off` / `SERMON_AUDIO=off` (repository variables)
switch either off; if finishing fails, the sermon goes up as shot.

To re-make a Sunday after a fix (or a new recording), run **Upload Sermons to
YouTube** with `replace_date = YYYY-MM-DD`: the new draft and MP3 go up first, then
the old draft is deleted and the old MP3 moved to Drive's trash.

## Thumbnails

On (the `AUTO_THUMBNAILS` repository variable is `1`; set it to anything else to
pause). `thumbnail.py` makes each draft's 1280×720 thumbnail, led by the series art
and in its colours: a full-bleed photo shaded into the series' ground on the left,
the series lockup top left, the sermon title and scripture bottom left. The photo
is the week's preacher; two community versions are saved next to it in Drive ›
Thumbnails as "(community option 1/2)", ready to swap in by hand in YouTube Studio.

It reads three Drive folders next to "Sermons":

- **Series Graphics**: when a series starts, save its key art from Canva
  (Share › Google Drive), named after the series (e.g. `ALL IN.png`).
- **Thumbnail Photos**: `Peter Frey` (one folder per preacher, named as in the
  planning doc) and `Community`. Only photos in these folders are ever used, so put
  in approved shots only: people who are happy to be on YouTube, no children as the
  focus. A guest with no folder gets a community photo.
- **Thumbnails**: a copy of every thumbnail made.

YouTube only accepts custom thumbnails from a phone-verified channel. To remake one:
Actions › **Make Sermon Thumbnail** › Run workflow with the Sunday's date.

## Men's & women's Slack channels

`slack_groups.yml` runs daily and keeps the Planning Center People lists **Eastpoint
Men** and **Eastpoint Women** in step with **#men-at-eastpoint** and
**#women-at-eastpoint** (mapping in `slack_groups.json`).

- People are matched by any email on their Planning Center profile, then by phone
  number (the phone on their Slack profile). A phone match only counts if the first
  name or nickname also agrees, because households share numbers. Otherwise it is listed
  in the report as a possible match, and nobody is added. Only people who **already
  have a Slack account** are added to the channel. Nobody is invited to the workspace.
- Nobody is ever removed. Every Monday, `SLACK_REPORT_USER` gets a private Slack
  message listing who was added, channel members no longer on the list, and list
  members with no Slack account.
- The Actions log shows counts only, never names, because this repo is public.

One-time setup:
1. api.slack.com/apps › Create New App › From scratch, "Eastpoint Sync". Under OAuth &
   Permissions, add these bot scopes: `channels:read`, `channels:manage`, `groups:read`,
   `groups:write`, `users:read`, `users:read.email`, `chat:write`, `im:write`.
   Install it to the workspace and copy the Bot User OAuth Token (`xoxb-…`).
2. Add it as the repo secret `SLACK_BOT_TOKEN`. `PCO_APP_ID`/`PCO_SECRET` are already set.
3. Add the repo variable `SLACK_REPORT_USER` with your Slack member ID (profile ›
   ⋮ › Copy member ID).
4. In each channel, type `/invite @Eastpoint Sync`. The bot can only add people to
   channels it is in.
5. Actions › **Sync Men's & Women's Slack Channels** › Run workflow, with "dry run"
   ticked first, then for real.

## Tests

```
python3 test_upload_sermon.py
python3 test_privacy_handling.py
python3 test_enrich_descriptions.py
python3 test_social_clips.py
python3 test_slack_groups_sync.py
```
