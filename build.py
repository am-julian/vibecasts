"""Turn a folder of scripts into MP3s plus a private RSS feed.

Usage: python build.py [folder], default examples/. The folder can hold its own pronunciations.json.
Add --check to only validate the scripts.
Without R2 settings it writes to ./out, for a local test. With them it uploads to R2.
Only episodes whose text changed are recorded again.
If a finished MP3 sits next to a script with the same name (episode.md + episode.mp3),
it is used as-is instead of recording: bring your own audio, from any voices or a microphone.
A script with a "wait_until" time is recorded now but stays out of the feed until then, or until its MP3 arrives.
Audio can also be uploaded straight to storage by something else: a <slug>.json there without "made_by": "build"
belongs to someone else, so it always wins, is never overwritten, and keeps its place in the feed without a script.
Episodes older than KEEP_DAYS that are already published are left alone, so their MP3s can be deleted.
"""
import datetime as dt, email.utils, hashlib, html, json, os, pathlib, re, subprocess, sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).parent
CACHE = ROOT / ".cache"
VOICES = {"THEO": "am_michael", "NORA": "af_heart"}
SPEED, RATE = 1.05, 24000
KEEP_DAYS = 30
ARGS = [a for a in sys.argv[1:] if a != "--check"]
SRC = pathlib.Path(ARGS[0] if ARGS else ROOT / "examples")
SAY = {}
for f in (ROOT / "pronunciations.json", SRC / "pronunciations.json"):
    if f.exists():
        SAY |= json.loads(f.read_text())
E = os.environ.get
BASE = (E("PUBLIC_BASE") or "https://example.invalid").rstrip("/")
TOKEN = E("FEED_TOKEN") or "local-test"


def parse(path):
    """Header lines, a blank line, then '## Chapter', 'NAME: line' or '[pause 2]'.

    A last '## Sources' section of '- [Title](https://...)' lines goes in the show notes and is not read aloud."""
    head, body = path.read_text().split("\n\n", 1)
    ep = dict(l.split(": ", 1) for l in head.splitlines())
    ep["slug"], items, sources = path.stem, [], None
    for n, l in enumerate(body.splitlines(), 1):
        l = l.strip()
        if not l:
            continue
        if l == "## Sources":
            sources = []
        elif sources is not None:
            m = re.fullmatch(r"- \[(.+)\]\((https?://\S+)\)", l)
            if not m:
                sys.exit(f"{path.name}: can't read source line {n}: {l[:60]}")
            sources.append(m.groups())
        elif l.startswith("## "):
            items.append(("chapter", l[3:]))
        elif m := re.fullmatch(r"\[pause ([\d.]+)\]", l):
            items.append(("pause", float(m[1])))
        elif (m := re.match(r"([A-Z]+): (.+)", l)) and m[1] in VOICES:
            items.append((m[1], m[2]))
        else:
            sys.exit(f"{path.name}: can't read body line {n}: {l[:60]}")
    for k in ("title", "date", "summary"):
        if k not in ep:
            sys.exit(f"{path.name}: missing {k}")
    for k in ("date", "wait_until"):
        if k in ep and not dt.datetime.fromisoformat(ep[k]).tzinfo:
            sys.exit(f"{path.name}: {k} needs a UTC offset")
    ep["items"], ep["sources"] = items, sources or []
    ep["hash"] = hashlib.sha256(json.dumps([items, VOICES, SPEED, SAY]).encode()).hexdigest()[:12]
    return ep


_model = None
def speak(who, text):
    global _model
    import soundfile as sf
    for a, b in SAY.items():
        text = re.sub(rf"\b{re.escape(a)}\b", b, text)
    f = CACHE / (hashlib.sha256(f"{VOICES[who]}|{SPEED}|{text}".encode()).hexdigest()[:20] + ".wav")
    if not f.exists():
        if _model is None:
            from kokoro_onnx import Kokoro
            m = pathlib.Path(E("MODEL_DIR") or ROOT / "models")
            _model = Kokoro(str(m / "kokoro-v1.0.onnx"), str(m / "voices-v1.0.bin"))
        a, sr = _model.create(text, voice=VOICES[who], speed=SPEED, lang="en-us")
        assert sr == RATE
        sf.write(f, a, sr)
    return sf.read(f, dtype="float32")[0]


def record(ep, mp3):
    import numpy as np, soundfile as sf
    gap = lambda s: np.zeros(int(s * RATE), "float32")
    out, n, chapters = [gap(0.3)], int(0.3 * RATE), []
    for kind, v in ep["items"]:
        if kind == "chapter":
            if chapters:
                out.append(gap(0.9)); n += len(out[-1])
            chapters.append((n / RATE, v)); continue
        for a in [gap(v)] if kind == "pause" else [speak(kind, v), gap(0.22)]:
            out.append(a); n += len(a)
    secs = n / RATE
    wav, meta = mp3.with_suffix(".wav"), mp3.with_suffix(".txt")
    sf.write(wav, np.concatenate(out), RATE)
    esc = lambda s: re.sub(r"([=;#\\])", r"\\\1", s)
    t = [";FFMETADATA1", f"title={esc(ep['title'])}", "artist=Theo and Nora"]
    for i, (s, name) in enumerate(chapters):
        end = chapters[i + 1][0] if i + 1 < len(chapters) else secs
        t += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(s*1000)}", f"END={int(end*1000)}", f"title={esc(name)}"]
    meta.write_text("\n".join(t) + "\n")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-i", meta, "-map_metadata", "1", "-map_chapters", "1",
                    "-af", "loudnorm=I=-16:TP=-1.5", "-ar", "44100", "-ac", "1", "-b:a", "64k", "-id3v2_version", "3", mp3], check=True)
    wav.unlink(); meta.unlink()
    return round(secs)


class Local:
    def __init__(s): s.d = ROOT / "out"
    def get(s, k): return (s.d / k).read_bytes() if (s.d / k).exists() else None
    def put(s, k, data, _): (s.d / k).parent.mkdir(parents=True, exist_ok=True); (s.d / k).write_bytes(data)


class R2:
    def __init__(s):
        import boto3
        s.b, s.c = os.environ["R2_BUCKET"], boto3.client(
            "s3", region_name="auto", endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
            aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"], aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"])
    def get(s, k):
        try: return s.c.get_object(Bucket=s.b, Key=k)["Body"].read()
        except s.c.exceptions.NoSuchKey: return None
    def put(s, k, data, kind): s.c.put_object(Bucket=s.b, Key=k, Body=data, ContentType=kind)


def outside(m):
    """True for audio that something other than this tool put in storage."""
    return bool(m) and m.get("made_by") != "build"


def feed(eps, art, extra=()):
    IT = "http://www.itunes.com/dtds/podcast-1.0.dtd"
    ET.register_namespace("itunes", IT)
    rss = ET.Element("rss", version="2.0"); ch = ET.SubElement(rss, "channel")
    def add(p, tag, text=None, **a): e = ET.SubElement(p, tag, a); e.text = text; return e
    add(ch, "title", "Vibecasts"); add(ch, "link", BASE); add(ch, "language", "en-us")
    add(ch, "description", "Company deep dives, written by Claude and read by synthetic voices.")
    add(ch, f"{{{IT}}}author", "Theo and Nora"); add(ch, f"{{{IT}}}block", "Yes"); add(ch, f"{{{IT}}}explicit", "false")
    if art:
        add(ch, f"{{{IT}}}image", href=f"{BASE}/{art}")
    items = [(email.utils.parsedate_to_datetime(i.findtext("pubDate")), i) for i in extra]
    for ep, m in eps:
        i = ET.Element("item")
        add(i, "title", ep["title"])
        notes = f"<p>{html.escape(ep['summary'])}</p>"
        if ep["sources"]:
            notes += "<p>Sources</p><ul>" + "".join(f'<li><a href="{html.escape(u)}">{html.escape(t)}</a></li>' for t, u in ep["sources"]) + "</ul>"
        add(i, "description", notes)
        add(i, "guid", ep["slug"], isPermaLink="false")
        d = dt.datetime.fromisoformat(ep["date"]); add(i, "pubDate", email.utils.format_datetime(d))
        add(i, "enclosure", url=f"{BASE}/{m['key']}", length=str(m["bytes"]), type="audio/mpeg")
        add(i, f"{{{IT}}}duration", str(m["seconds"]))
        items.append((d, i))
    ch.extend(i for _, i in sorted(items, key=lambda x: x[0], reverse=True))
    ET.indent(rss)
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


def main():
    if "--check" in sys.argv:
        for path in sorted(SRC.glob("*.md")):
            ep = parse(path)
            words = sum(len(v.split()) for k, v in ep["items"] if k in VOICES)
            print(f"{path.name}: ok, {words} words, about {words / 157:.0f} minutes, {len(ep['sources'])} sources")
        return
    CACHE.mkdir(exist_ok=True)
    live = bool(E("R2_ACCOUNT_ID"))
    if live and (BASE.endswith(".invalid") or len(TOKEN) < 20):
        sys.exit("Set PUBLIC_BASE, and a FEED_TOKEN of at least 20 random characters.")
    store, done, now = R2() if live else Local(), [], dt.datetime.now(dt.timezone.utc)
    for path in sorted(SRC.glob("*.md")):
        ep = parse(path); mk = f"{TOKEN}/{ep['slug']}.json"
        read = lambda: json.loads(store.get(mk) or "null")
        m = read()
        audio = path.with_suffix(".mp3")
        if audio.exists():  # bring your own audio: a finished MP3 next to the script wins
            ep["hash"] = hashlib.sha256(audio.read_bytes()).hexdigest()[:12]
        settled = (outside(m) and not audio.exists()) or m and now - dt.datetime.fromisoformat(ep["date"]) > dt.timedelta(days=KEEP_DAYS)
        if not settled and (not m or m["hash"] != ep["hash"]):
            if audio.exists():
                print("Using", audio.name, flush=True)
                data = audio.read_bytes()
                secs = round(float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                    "format=duration", "-of", "csv=p=0", str(audio)])))
            else:
                print("Recording", ep["slug"], flush=True)
                tmp = ROOT / "episode.tmp.mp3"; secs = record(ep, tmp); data = tmp.read_bytes(); tmp.unlink()
            theirs = read()  # recording takes a while, so look again
            if outside(theirs) and not audio.exists():
                done.append((ep, theirs)); continue
            m = {"made_by": "build", "hash": ep["hash"], "key": f"{TOKEN}/{ep['slug']}-{ep['hash']}.mp3", "bytes": len(data), "seconds": secs}
            store.put(m["key"], data, "audio/mpeg"); store.put(mk, json.dumps(m).encode(), "application/json")
        if "wait_until" in ep and not audio.exists() and not outside(m) and now < dt.datetime.fromisoformat(ep["wait_until"]):
            print(f"Holding {ep['slug']} until {ep['wait_until']}, or until {audio.name} arrives.", flush=True)
            continue
        done.append((ep, m))
    art = None
    if (SRC / "cover.jpg").exists():
        data = (SRC / "cover.jpg").read_bytes()
        art = f"{TOKEN}/cover-{hashlib.sha256(data).hexdigest()[:12]}.jpg"
        if store.get(art) is None:
            store.put(art, data, "image/jpeg")
    ours, extra, old = {p.stem for p in SRC.glob("*.md")}, [], store.get(f"{TOKEN}/feed.xml")
    for i in ET.fromstring(old).iter("item") if old else ():
        slug = i.findtext("guid") or ""
        if slug not in ours and outside(json.loads(store.get(f"{TOKEN}/{slug}.json") or "null")):
            extra.append(i)
    store.put(f"{TOKEN}/feed.xml", feed(done, art, extra), "application/rss+xml")
    print(f"Feed updated with {len(done) + len(extra)} episode(s).")


if __name__ == "__main__":
    main()
