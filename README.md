# Vibecasts

<img src="cover.jpg" width="320" alt="Vibecasts cover art: a waveform on graph paper with one bar highlighted">

Write a two-host script, get a podcast episode in your own private feed.

    script.md  ->  Kokoro (open-source voices)  ->  MP3 with chapters  ->  Cloudflare R2  ->  RSS  ->  Overcast

There is no paid voice service and no server. One Python file does the work, and GitHub Actions can run it on every push.

## The script format

    title: The lemonade stand, explained
    date: 2026-12-27T17:00:00-05:00
    summary: One line for the show notes.

    ## Chapter name
    THEO: A line.
    NORA: Another line.
    [pause 2]

    ## Sources
    - [Where a fact came from](https://example.com)

Sources go in the show notes and are not read aloud. `python build.py --check your-scripts` validates scripts without recording.
Put a square `cover.jpg` in the scripts folder to give the feed its art.

## Bring your own audio

Put a finished MP3 next to the script with the same name (`episode.md` + `episode.mp3`) and it is used as-is instead of
recording, whether it came from other voices or a microphone. The script still provides the title, summary, date and sources.

To give that audio time to arrive, add `wait_until: 2026-12-28T07:30:00-05:00` under the title. The Kokoro version is recorded
as a backup but stays out of the feed until that time, so an episode is never lost. Run the build again after that time.

Another tool can also upload audio straight to the bucket: put the MP3 there, write `<slug>.json` beside it with `hash`, `key`,
`bytes` and `seconds`, and add the item to `feed.xml`. Leave out `made_by`, and the build will never overwrite it.

Published episodes older than 30 days are never recorded again, so their MP3s can be deleted from the scripts folder.

## Try it locally

You need Python 3.10+, ffmpeg, and `kokoro-v1.0.onnx` and `voices-v1.0.bin` from the
[kokoro-onnx releases](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0) in `models/`.

    pip install -r requirements.txt
    python build.py examples

The episode and feed land in `out/`.

## Publish a feed

Set `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`, `PUBLIC_BASE` (the bucket's public address) and
`FEED_TOKEN` (20 or more random letters and digits), then run `python build.py your-scripts`.
Subscribe to `PUBLIC_BASE/FEED_TOKEN/feed.xml` in any app that accepts a feed address.

Keep scripts and keys in a separate private repo.
Only episodes whose text, voices or pronunciations changed are recorded again.

## Lock it with a password

So far the feed is unlisted, not locked: it has no password, so anyone with the address can listen. `feed-lock/` is a small
Cloudflare Worker that puts a username and password in front of the bucket. Overcast supports both. You need Node.js.

1. In `feed-lock/wrangler.toml`, fill in your bucket name and a username.
2. Deploy it and set a long random password. The feed stays closed until the password is set.

       cd feed-lock
       npx wrangler deploy
       npx wrangler secret put FEED_PASSWORD

3. In your podcast app, add the Worker's address followed by `/feed.xml`, with your username and password, and play an episode.
4. Turn off the bucket's public `r2.dev` address in its Cloudflare settings. Until you do, the old address still works
   without a password.

Leave `PUBLIC_BASE` as the bucket's `https://pub-....r2.dev` address. The Worker swaps in its own address as it serves the feed.
The cover art is the one file that loads without a password.
