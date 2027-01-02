"""Builds the video described in video.toml.

    python make_video.py preview         a picture with one frame of every shot (output/preview.jpg)
    python make_video.py                 everything: checks, MP4, WebM and the credits file
    python make_video.py still 12.5 40   single frames, at these seconds
    python make_video.py where 9300 8200 the latitude and longitude of a pixel of the plan, and the other way round
    python make_video.py plan file.jpg   cuts the plan of 1868, as downloaded from Commons, into the pictures in map/ (see README.md)
    python make_video.py preview ru      any of these in another language: here Russian, from translation_ru.toml

You should not need to change this file. The places, the walks, the captions and the pictures are in video.toml.
It started as a copy of the script of the On Buildings video, and was rewritten for a city plan and for walks along streets.
"""
import base64, hashlib, html, json, math, multiprocessing, os, re, shutil, subprocess, sys, time, tomllib, urllib.parse, urllib.request
from concurrent.futures import ProcessPoolExecutor
import cv2, numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); OUT = HERE + "/output"
LANG = next((a for a in sys.argv[1:] if re.fullmatch("[a-z-]+", a) and os.path.exists(f"{HERE}/translation_{a}.toml")), "")
SUFFIX = "_" + LANG if LANG else ""                            # the end of every file name made in this language
WORK = OUT + "/work" + SUFFIX; LAYERS = WORK + "/layers"       # everything in output/work can be deleted

W, H, FPS = 1920, 1080, 30
PANEL, PANEL0 = 830, 700                                       # the white caption strip starts here (PANEL0 under the title)
RED, GREY = (36, 36, 179), (88, 74, 62)                        # blue, green, red
TOP, SIDE = 24, 40                                               # the space above and beside a picture
DOT = 13                                                       # radius of the circle that marks a place
NAMES_FROM = 2600                                              # street names show when the view is narrower than this, in metres
PARTS = ["I", "II", "III", "IV", "V", "VI"]

def stop(text): raise SystemExit("\nPlease check video.toml: " + text + "\n")
def ease(x): x = min(1., max(0., x)); return x * x * x * (x * (6 * x - 15) + 10)
def walk_ease(x): x = min(1., max(0., x)); return x - math.sin(2 * math.pi * x) / (2 * math.pi) * .55      # a steady walk with a soft start and end
def fade(t, a, z, i=.4, o=.3): return max(0., min(ease((t - a) / i), 1 - ease((t - z + o) / o)))
def markup(s): return re.sub(r"\*([^*]+)\*", r"<i>\1</i>", html.escape(s, quote=False))                     # *words* become italic
def plain(s): return s.replace("*", "")

# ---------------------------------------------------------------- the plan, and how it fits real coordinates
PLAN = json.load(open(HERE + "/map/plan.json"))
LAT0, LON0 = PLAN["origin"]; FIT = np.array(PLAN["fit"]); METRE = float(np.sqrt(abs(np.linalg.det(FIT[:, :2]))))      # pixels of the full-size plan per metre
def metres(lat, lon): return np.array([(lon - LON0) * 111412 * math.cos(math.radians(LAT0)), (lat - LAT0) * 111440, 1.])
def px(lat, lon): return FIT @ metres(lat, lon)                # a pixel of the full-size plan
def latlon(x, y):
    e, n = np.linalg.solve(FIT[:, :2], np.array([x, y]) - FIT[:, 2]); return LAT0 + n / 111440, LON0 + e / (111412 * math.cos(math.radians(LAT0)))

class Plan:
    """The plan, as one picture of the whole city and one of the centre at full size. Each is kept in several sizes, so that it never flickers."""
    def __init__(s):
        s.parts = []
        for p in PLAN["pictures"]:
            im = cv2.imread(f"{HERE}/map/{p['file']}") if HERE.isascii() else cv2.imdecode(np.fromfile(f"{HERE}/map/{p['file']}", np.uint8), 1); sizes = [(p["scale"], im)]
            while min(sizes[-1][1].shape[:2]) > 900:
                f = p["scale"] * .5 ** (len(sizes) / 2); k = f / p["scale"]; sizes.append((f, cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)))
            s.parts.append((p["x"], p["y"], im.shape[1] / p["scale"], im.shape[0] / p["scale"], sizes))
    def view(s, c, z, pan):
        """The plan around the point c, with z screen pixels to a pixel of the plan."""
        x0, y0, x1, y1 = c[0] - W / 2 / z, c[1] - pan / 2 / z, c[0] + W / 2 / z, c[1] + pan / 2 / z
        fits = [p for p in s.parts if x0 >= p[0] - 1 and y0 >= p[1] - 1 and x1 <= p[0] + p[2] + 1 and y1 <= p[1] + p[3] + 1] or s.parts[:1]
        enough = [p for p in fits if p[4][0][0] * 1.06 >= z]; px0, py0, _, _, sizes = enough[0] if enough else fits[-1]
        f, im = next((q for q in reversed(sizes) if q[0] >= z * .97), sizes[0]); k = z / f
        return cv2.warpAffine(im, np.array([[k, 0, W / 2 - (c[0] - px0) * z], [0, k, pan / 2 - (c[1] - py0) * z]]), (W, pan), flags=cv2.INTER_LANCZOS4 if k > 1.05 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

PIECES_OF_PLAN = (("whole.jpg", .3, (0, 0, 1, 1)), ("middle.jpg", .5, (.381, .3, .798, .675)), ("centre.jpg", 1., (.4545, .51, .7248, .7125)))      # name, size, and left, top, right, bottom
def make_plan(path):
    """Soften the colours of the plan and save the parts that the video needs: the whole city small, the centre at full size."""
    im = cv2.imdecode(np.fromfile(path, np.uint8), 1) if os.path.exists(path) else None
    if im is None: raise SystemExit(f"\n{path} is not a picture that can be read.\n")
    FW, FH = PLAN["size"]; k = im.shape[1] / FW; pictures = []
    if abs(im.shape[0] / FH - k) > .002: raise SystemExit("\nThis is another picture, or a part of the plan: its shape is not that of the file on Commons.\n")
    def soften(a): a = a.astype(np.float32); g = a.mean(2, keepdims=True); a = g + (a - g) * .8; return np.clip(a + (255 - a) * .26 + .5, 0, 255).astype(np.uint8)
    for name, size, (x0, y0, x1, y1) in PIECES_OF_PLAN:
        x0, x1, y0, y1 = (round(v) for v in (x0 * FW, x1 * FW, y0 * FH, y1 * FH)); a = im[round(y0 * k):round(y1 * k), round(x0 * k):round(x1 * k)]
        if k < .9 and size == 1:                               # a smaller copy has to be enlarged, so take out the noise of its compression first
            size = .6; a = cv2.resize(cv2.fastNlMeansDenoisingColored(a, None, 5, 9, 3, 11), None, fx=size / k, fy=size / k, interpolation=cv2.INTER_CUBIC).astype(np.float32); a = np.clip(a + .8 * (a - cv2.GaussianBlur(a, (0, 0), 2)), 0, 255).astype(np.uint8)
        elif size < k: a = cv2.resize(a, (round((x1 - x0) * size), round((y1 - y0) * size)), interpolation=cv2.INTER_AREA)
        elif size > k and name != "whole.jpg": continue
        save(f"{HERE}/map/{name}", soften(a), 82 if size < 1 else 88); pictures.append({"file": name, "x": x0, "y": y0, "scale": round(a.shape[1] / (x1 - x0), 6)})
    for name, _, _ in PIECES_OF_PLAN:
        if name not in [p["file"] for p in pictures] and os.path.exists(f"{HERE}/map/{name}"): os.remove(f"{HERE}/map/{name}")
    json.dump(PLAN | {"pictures": pictures}, open(HERE + "/map/plan.json", "w"), indent=1); print("the pictures in map/ are ready:", ", ".join(p["file"] for p in pictures))

# ---------------------------------------------------------------- reading video.toml
KNOWN = {"the top of the file": ("title subtitle file_name title_seconds closing_seconds title_view street shot closing", "title file_name title_seconds closing_seconds title_view shot closing"),
         "a shot": ("id part seconds caption source view view_end camera_seconds places walks show photo", "seconds caption source"),
         "a place": ("name was named_in below lat lon side nudge until coordinates quiet", "name lat lon"), "a walk": ("name style points starts seconds until label label_at label_side wide", "name style points"),
         "a picture": ("file commons caption credit crop place side width top until starts", "file caption credit"), "a street": ("name kind lat lon angle shown_from", "name lat lon angle"), "[closing]": ("sources map licence", "sources map licence")}
STYLES = ("walk", "unused", "street")
def keys(what, d, where=""):
    known, need = (k.split() for k in KNOWN[what])
    for k in d:
        if k not in known: stop(f"{what}{where} has a line “{k}” that the script does not know. It knows: {', '.join(known)}.")
    for k in need:
        if k not in d: stop(f"{what}{where} needs a line “{k}”.")
def read(name):
    try: return tomllib.load(open(f"{HERE}/{name}", "rb"))
    except tomllib.TOMLDecodeError as e: raise SystemExit(f"\n{name} cannot be read: {e}.\nUsually a quote mark, a comma or a bracket is missing on that line or the one before.\n")

OWN = ["Part", "Sources", "Map and images", "All from Wikimedia Commons.", "Licence of the video", "MAP", "PICTURES (cropped and resized)", "SOURCES", "PLACES, in the order of the video"]      # words that are not in video.toml
TRANSLATION = read(f"translation_{LANG}.toml") if LANG else {}
def same(s): return s.translate(str.maketrans("’‘“”", "''\"\""))      # curly and straight quotes count as the same
WORDS = {same(k): x for k, x in TRANSLATION.get("text", {}).items()}
def tr(s): return WORDS.get(same(s), s).replace(" — ", "\u00a0— ")      # everything a viewer reads goes through here
def moved(name, usual): return TRANSLATION.get("side", {}).get(name, usual)      # names that need another side in this language
def texts(d):
    c = d["closing"]; used = OWN + [d["title"], d.get("subtitle", ""), *c["sources"], c["map"]] + [q["name"] for q in d.get("street", [])] + [s[k] for s in d["shot"] for k in ("caption", "source")]
    return [x for x in dict.fromkeys(used + [q[k] for s in d["shot"] for what, ks in (("places", ("name", "was", "below")), ("walks", ("label",)), ("photo", ("caption", "credit"))) for q in s.get(what, []) for k in ks if k in q]) if x]
def untranslated(d):
    """Texts without a translation (they are shown in English), and translations of texts that are no longer there."""
    if not LANG: return []
    used = texts(d); f = f"translation_{LANG}.toml"
    return [f"{f} has no line for “{x}”, so it is shown in English." for x in used if same(x) not in WORDS] + [f"{f} has a line that nothing uses any more: “{x}”." for x in WORDS if x not in map(same, used)]

class Video:
    """Everything in video.toml with its time on the clock."""
    def __init__(v):
        v.d = d = read("video.toml"); keys("the top of the file", d); keys("[closing]", d["closing"]); v.shots = d["shot"]; v.ts = t = d["title_seconds"]; seen = set()
        for i, s in enumerate(v.shots):
            s.setdefault("id", f"shot-{i + 1}"); at = f" “{s['id']}”"; keys("a shot", s, at); s["at"] = at
            if s["id"] in seen: stop(f"two shots have the id{at}.")
            if s.get("part", "I") not in PARTS: stop(f"the part of the shot{at} can be {', '.join(PARTS)}.")
            seen.add(s["id"]); s["start"] = t; t = s["end"] = round(t + s["seconds"], 6)
        v.end_map = t; v.end = round(t + d["closing_seconds"], 6); v.index = {s["id"]: i for i, s in enumerate(v.shots)}
        [keys("a street", q) for q in d.get("street", [])]
        v.streets = [dict(q, key=f"street{i}", xy=px(q["lat"], q["lon"]), on=v.shots[v.find(q["shown_from"], {"at": "s of the street " + q["name"]})]["start"] if "shown_from" in q else 0) for i, q in enumerate(d.get("street", []))]
        v.camera_keys(); v.places, v.walks, v.cards = [], [], []
        for i, s in enumerate(v.shots):
            a, z = s["start"], s["end"]
            for j, p in enumerate(s.get("places", [])):
                keys("a place", p, f" in the shot{s['at']}"); on = a + (.9 if i and not s.get("view") else min(2.2, .35 * s["seconds"])) + .5 * j; k = f"place{len(v.places)}"
                v.places.append(dict(p, key=k, xy=px(p["lat"], p["lon"]), on=on, off=v.until(p, s), side=moved(p["name"], p.get("side", "right")), nudge=p.get("nudge", [0, 0]), named=v.shots[v.find(p["named_in"], s)]["start"] + .9 if "named_in" in p else None))
                if v.places[-1]["side"] not in ("left", "right", "above", "below"): stop(f"the side of {p['name']} can be left, right, above or below.")
            for w in s.get("walks", []):
                keys("a walk", w, f" in the shot{s['at']}")
                if w["style"] not in STYLES: stop(f"the style of the walk “{w['name']}” can be {', '.join(STYLES)}.")
                xy = np.array([px(*q) for q in w["points"]]); far = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]; on = a + w.get("starts", min(2.4, .35 * s["seconds"])); sec = w.get("seconds", max(.8, z - on - 1.2))
                v.walks.append(dict(w, key=f"walk{len(v.walks)}", xy=xy, far=far, times=[(on, sec, v.until(w, s))], at=px(*w["label_at"]) if "label_at" in w else None, side=moved(w.get("label", ""), w.get("label_side", "right"))))
            for name in s.get("show", []):
                w = next((w for w in v.walks if w["name"] == name), None) or stop(f"the shot{s['at']} shows the walk “{name}”, but no shot before it has a walk with that name.")
                w["times"].append((a + 1.2, 0, z + (1 if i == len(v.shots) - 1 else 0)))
            if len(s.get("photo", [])) > 2: stop(f"the shot{s['at']} has more than two pictures.")
            for j, p in enumerate(s.get("photo", [])):
                keys("a picture", p, f" in the shot{s['at']}"); frm = next((q["xy"] for q in reversed(v.places) if q["name"] == p.get("place")), None); on = a + p.get("starts", .3 * s["seconds"])
                v.cards.append(dict(p, key=f"card{len(v.cards)}", frm=frm, on=on, off=v.until(p, s), slot=j, shot=i))
    def find(v, name, s):
        if name not in v.index: stop(f"the shot{s['at']} points to a shot “{name}”, which does not exist.")
        return v.index[name]
    def until(v, q, s): return v.shots[v.find(q["until"], s)]["end"] if "until" in q else s["end"]
    def camera_keys(v):
        """A view is [latitude, longitude, metres from left to right]. The camera goes there at the start of the shot, then hardly moves.
        Beside a picture, the middle of the view is the middle of the map that stays free."""
        def as_view(q, s={}):
            p = s.get("photo", [None])[0]; off = (card(p)[1] + 24 + SIDE) / 2 * (-1 if p.get("side") == "left" else 1) if p else 0
            return px(q[0], q[1]) + np.array([off / W * q[2] * METRE, 0]), q[2] * METRE
        c, w = as_view(v.d["title_view"]); v.cam = [(0., c, w), (v.ts - .6, c, w * .975)]
        for s in v.shots:
            if s.get("view"):
                c, w = as_view(s["view"], s); far = zoomlength(v.cam[-1][1], v.cam[-1][2], c, w); sec = s.get("camera_seconds", min(.62 * s["seconds"], max(1.5, 1.1 + .9 * far))); t0 = max(v.cam[-1][0], s["start"] - .25)
                if t0 > v.cam[-1][0] + .01: v.cam.append((t0, v.cam[-1][1], v.cam[-1][2] * .997))
                v.cam.append((t0 + sec, c, w))
            if s.get("view_end"):
                c, w = as_view(s["view_end"], s); v.cam.append((s["end"] - .5, c, w))
        v.cam.append((v.end, v.cam[-1][1], v.cam[-1][2] * .985))
    def camera(v, t):
        for (t0, c0, w0), (t1, c1, w1) in zip(v.cam, v.cam[1:]):
            if t <= t1: return zoompath(c0, w0, c1, w1, ease((t - t0) / max(.01, t1 - t0)))
        return v.cam[-1][1:]

RHO = 1.25
def zoomparts(c0, w0, c1, w1):
    u = float(np.hypot(*(c1 - c0)))
    if u < 1: return u, 0, abs(math.log(w1 / w0)) / RHO
    b0 = (w1**2 - w0**2 + RHO**4 * u**2) / (2 * w0 * RHO**2 * u); b1 = (w1**2 - w0**2 - RHO**4 * u**2) / (2 * w1 * RHO**2 * u)
    r0, r1 = math.log(-b0 + math.sqrt(b0 * b0 + 1)), math.log(-b1 + math.sqrt(b1 * b1 + 1)); return u, r0, (r1 - r0) / RHO
def zoomlength(*a): return abs(zoomparts(*a)[2])
def zoompath(c0, w0, c1, w1, s):
    """Smooth zoom-and-pan between two views (van Wijk and Nuij, 2003)."""
    u, r0, q = zoomparts(c0, w0, c1, w1)
    if u < 1: return c0 + (c1 - c0) * s, w0 * (w1 / w0) ** s
    z = s * q; return c0 + (c1 - c0) * (w0 / RHO**2 * (math.cosh(r0) * math.tanh(RHO * z + r0) - math.sinh(r0)) / u), w0 * math.cosh(r0) / math.cosh(RHO * z + r0)

# ---------------------------------------------------------------- text and picture layers
CSS = """*{margin:0;padding:0;box-sizing:border-box}
html,body{width:1920px;height:1080px;background:transparent;color:#202122;overflow:hidden}
body{font-family:Arimo,Arial,sans-serif}
.abs{position:absolute}
.say{position:absolute;left:120px;top:852px;width:1680px;font-size:50px;line-height:1.3;text-wrap:balance;text-align:left}
.src{position:absolute;left:120px;bottom:30px;color:#54595d;white-space:nowrap}
.h{font-family:'Libertinus Serif',serif;border-bottom:2px solid #a2a9b1;line-height:1.15}
"""
def font_css():
    """Embed the bundled fonts, so nothing has to be installed."""
    return "".join(f"@font-face{{font-family:'{fam}';font-style:{style};font-weight:{w};src:url(data:font/ttf;base64,{base64.b64encode(open(f'{HERE}/fonts/{f}.ttf', 'rb').read()).decode()})}}\n"
                   for fam, f, style, w in (("Libertinus Serif", "LibertinusSerif-Regular", "normal", "400"), ("Libertinus Serif", "LibertinusSerif-Italic", "italic", "400"), ("Arimo", "Arimo", "normal", "400 700"), ("Arimo", "Arimo-Italic", "italic", "400 700")))
def photo(name, commons=None):
    """A picture from the photos folder. If it is not there yet, it is fetched from Wikimedia Commons."""
    path = f"{HERE}/photos/{name}"
    if not os.path.exists(path):
        url = "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote((commons or name).replace(" ", "_")) + "?width=1280"; print("fetching from Commons:", name)
        try: data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "map-video/1.0 (video build script)"}), timeout=60).read()
        except Exception as e: stop(f"the picture “{name}” is not in the photos folder and could not be fetched from Wikimedia Commons ({e}). Is the file name exactly as on Commons?")
        if cv2.imdecode(np.frombuffer(data, np.uint8), 1) is None: stop(f"“{name}” is not a picture that can be used.")
        open(path, "wb").write(data)
    im = cv2.imdecode(np.fromfile(path, np.uint8), 1); return im if im is not None else stop(f"the picture “{name}” cannot be read.")
def card(c):
    """A picture cut to its crop, and the width it gets in the video: as large as the map allows, or "width"."""
    im = photo(c["file"], c.get("commons")); h_, w_ = im.shape[:2]; x0, y0, x1, y1 = c.get("crop", (0, 0, 1, 1)); im = im[int(y0 * h_):int(y1 * h_), int(x0 * w_):int(x1 * w_)]
    if not im.size: stop(f"the crop of “{c['file']}” leaves nothing. It is left, top, right, bottom, each between 0 and 1.")
    return im, int(min(c.get("width", 1040), (PANEL - c.get("top", TOP) - 92) * im.shape[1] / im.shape[0]))
def closing(d, v):
    cap = lambda s: '<p style="margin-bottom:10px">' + s + "</p>"; credits_ = dict.fromkeys(markup(tr(c["credit"]).rstrip(".")) for c in v.cards)
    return ('<div class="abs" id="fit" style="left:120px;top:54px;width:1680px;font-size:28px;line-height:1.36">\n <div class="h" style="font-size:54px;padding-bottom:6px;margin-bottom:18px">' + tr("Sources") + '</div>\n ' + "\n ".join(cap(markup(tr(s))) for s in d["closing"]["sources"])
            + '\n <div class="h" style="font-size:54px;padding-bottom:6px;margin:30px 0 18px">' + tr("Map and images") + '</div>\n ' + cap(markup(tr(d["closing"]["map"]))) + "\n " + cap(". ".join(credits_) + ".") + "\n <p>" + tr("All from Wikimedia Commons.") + "</p></div>")

def layers(v):
    """Typeset every text once, as a transparent picture, with a browser."""
    from playwright.sync_api import sync_playwright
    os.makedirs(LAYERS, exist_ok=True); d = v.d; halo = lambda c="#fff", r=2: "text-shadow:" + ",".join(f"{x}px {y}px 3px {c}" for x in (-r, 0, r) for y in (-r, 0, r)) + ";"
    full = {"title": f'<div class="abs h" id="fit" style="left:120px;top:734px;width:1680px;font-size:104px;padding-bottom:14px;white-space:nowrap">{markup(tr(d["title"]))}</div>',
            "sub": f'<div class="abs" style="left:120px;top:908px;font-size:46px;color:#54595d">{markup(tr(d.get("subtitle", "")))}&nbsp;</div>' if d.get("subtitle") else "", "credits": closing(d, v)}
    for i, s in enumerate(v.shots):
        note = markup(tr(s["source"])); full[f"cap{i}"] = f'<div class="say">{markup(tr(s["caption"]))}</div>'; full[f"note{i}"] = f'<div class="src" style="font-size:{30 if len(note) < 84 else 26}px">{note}</div>'
    for n in PARTS:
        full[f"part{n}"] = '<div class="abs" style="right:120px;bottom:28px;font-size:30px;color:#72777d;white-space:nowrap">' + tr("Part") + "".join(f'<span style="display:inline-block;min-width:46px;text-align:center;{"color:#202122;font-weight:700;border-bottom:3px solid #b32424" if r == n else ""}">{r}</span>' for r in PARTS) + '</div>'
    small = {}
    for p in v.places:
        al = {"left": "right", "right": "left"}.get(p["side"], "center"); below = f"<br><span style='font-weight:400;font-size:.78em'>{markup(tr(p['below']))}</span>" if "below" in p else ""
        name = lambda x, b: f'<div style="font-size:{30 if p.get("quiet") else 36}px;font-weight:{400 if p.get("quiet") else 700};line-height:1.12;white-space:nowrap;text-align:{al};{halo()}">{markup(tr(x))}{b}</div>'
        small[p["key"]] = name(p["name"], below)
        if "was" in p: small[p["key"] + "was"] = name(p["was"], "")
    for w in v.walks:
        if "label" in w: small[w["key"]] = f'<div style="font-size:30px;font-weight:700;line-height:1.15;white-space:nowrap;color:{"#3e4a58" if w["style"] == "unused" else "#a01c1c"};{halo()}">{markup(tr(w["label"]))}</div>'
    look = {"street": "font-size:25px;color:#303336;letter-spacing:.3px", "water": "font-family:'Libertinus Serif',serif;font-style:italic;font-size:30px;color:#1f5673;letter-spacing:1px", "green": "font-family:'Libertinus Serif',serif;font-style:italic;font-size:28px;color:#40572a", "area": "font-family:'Libertinus Serif',serif;font-size:34px;color:#202122;letter-spacing:4px"}
    for q in v.streets:
        if q.get("kind", "street") not in look: stop(f"the kind of “{q['name']}” can be {', '.join(look)}.")
        small[q["key"]] = f'<div class="turn" style="display:inline-block;transform:rotate({-q["angle"]}deg);white-space:nowrap;line-height:1.1;{look[q.get("kind", "street")]};{halo("rgba(255,255,255,.95)")}">{markup(tr(q["name"]))}</div>'
    for c in v.cards:
        im, w = card(c); ar = im.shape[0] / im.shape[1]; im = cv2.resize(im, (w, round(w * ar)), interpolation=cv2.INTER_AREA if w < im.shape[1] else cv2.INTER_CUBIC)
        b64 = base64.b64encode(cv2.imencode(".png", im)[1].tobytes()).decode()
        small[c["key"]] = f'<div style="padding:10px;background:#f8f9fa;border:2px solid #a2a9b1;width:{w + 24}px"><img src="data:image/png;base64,{b64}" style="display:block;width:{w}px"><div style="font-size:27px;line-height:1.25;padding:8px 2px 0">{markup(tr(c["caption"]))}</div></div>'
    css = font_css() + CSS; known = json.load(open(LAYERS + "/made.json")) if os.path.exists(LAYERS + "/made.json") else {}; made = {k: hashlib.sha1((css + x).encode()).hexdigest() for k, x in (full | small).items() if x}
    todo = [k for k in made if known.get(k) != made[k] or not os.path.exists(f"{LAYERS}/{k}.png")]; say = []      # only what has changed is typeset again
    if todo:
        with sync_playwright() as pw:
            br = pw.chromium.launch(); pg = br.new_page(viewport=dict(width=W, height=H)); js = pg.evaluate
            pg.set_content(f"<style>{css}</style><body><div id='all'></div></body>"); js("document.fonts.ready.then(()=>1)")
            for k in todo:
                big = k in full; x = full[k] if big else f'<div id="s" style="position:absolute;left:0;top:0;padding:{0 if k.startswith("card") else 8}px">{small[k]}</div>'
                js("x=>{document.getElementById('all').innerHTML=x}", x); js("()=>Promise.all([...['400 20px Arimo','700 20px Arimo','italic 400 20px Arimo','italic 700 20px Arimo','20px \"Libertinus Serif\"','italic 20px \"Libertinus Serif\"'].map(f=>document.fonts.load(f)),...[...document.images].map(i=>i.decode())]).then(()=>document.fonts.ready).then(()=>1)")
                if k == "title": js("()=>{const e=document.getElementById('fit');let s=104;while(e.scrollWidth>1680)e.style.fontSize=(s-=2)+'px'}")
                if k == "credits" and js("()=>{const e=document.getElementById('fit');let s=28;while(e.getBoundingClientRect().bottom>1050&&s>17)e.style.fontSize=(s-=.5)+'px';return e.getBoundingClientRect().bottom>1050}"): say.append("The closing page is too long to fit.")
                if k.startswith("cap") and js("()=>{const r=document.createRange();r.selectNodeContents(document.querySelector('.say'));return r.getBoundingClientRect().bottom}") > H - 30 - 36: say.append(f"The caption of “{v.shots[int(k[3:])]['id']}” is too long: it takes more than two lines.")
                if k.startswith("note") and js("()=>document.querySelector('.src').getBoundingClientRect().right") > (1390 if v.shots[int(k[4:])].get("part") else 1800): say.append(f"The source line of “{v.shots[int(k[4:])]['id']}” is too long.")
                if k.startswith("street"): js("()=>{const e=document.querySelector('.turn'),r=e.getBoundingClientRect(),s=document.getElementById('s');s.style.padding='0';s.style.width=Math.ceil(r.width+24)+'px';s.style.height=Math.ceil(r.height+24)+'px';const q=e.getBoundingClientRect();e.style.position='relative';e.style.left=(12-q.left)+'px';e.style.top=(12-q.top)+'px'}")
                if big: pg.screenshot(path=f"{LAYERS}/{k}.png", omit_background=True)
                else: pg.locator("#s").screenshot(path=f"{LAYERS}/{k}.png", omit_background=True)
            br.close()
        json.dump({k: h for k, h in made.items() if not any(k.startswith(("cap", "note", "credits")) for _ in say)}, open(LAYERS + "/made.json", "w"))
    for s in v.shots:
        n = len([w for w in plain(tr(s["caption"])).split() if w != "—"]); need = max(3.2, 1.2 + n / 2.5)
        if s["seconds"] < need - .25: say.append(f"“{s['id']}” lasts {s['seconds']} seconds, which is short for a caption of {n} words. About {need:.1f} would be better.")
    print(f"{len(made)} pieces of text and pictures, {len(todo)} of them new"); return say

# ---------------------------------------------------------------- drawing one frame
S = 16                                                         # sub-pixel precision for lines and circles
def pt(p): return tuple(int(v) for v in np.clip(np.round(np.asarray(p) * S), -4e5, 4e5))

class Film:
    def __init__(s, v): s.v, s.im, s.plan = v, {}, Plan()
    def get(s, n):
        """A layer cut down to its ink, with premultiplied colour: (pixels, left, top)."""
        if n not in s.im:
            a = cv2.imdecode(np.fromfile(f"{LAYERS}/{n}.png", np.uint8), -1); a = a if a.shape[2] == 4 else np.dstack([a, np.full(a.shape[:2], 255, np.uint8)])
            a = a.astype(np.float32); a[..., 3] /= 255; a[..., :3] *= a[..., 3:]; ys, xs = np.where(a[..., 3].max(1) > 0)[0], np.where(a[..., 3].max(0) > 0)[0]
            s.im[n] = (a[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1].copy(), int(xs[0]), int(ys[0]))
        return s.im[n]
    def blend(s, f, a, x, y, al):
        if al <= .003: return
        ix, iy = math.floor(x), math.floor(y); fx, fy = x - ix, y - iy
        if fx > .02 or fy > .02: a = cv2.warpAffine(a, np.float32([[1, 0, fx], [0, 1, fy]]), (a.shape[1] + 1, a.shape[0] + 1))      # glide with the map instead of snapping to whole pixels
        h, w = a.shape[:2]; x0, y0, x1, y1 = max(0, ix), max(0, iy), min(W, ix + w), min(H, iy + h)
        if x1 <= x0 or y1 <= y0: return
        c = a[y0 - iy:y1 - iy, x0 - ix:x1 - ix]; r = f[y0:y1, x0:x1]; r[:] = np.clip(r * (1 - c[..., 3:] * al) + c[..., :3] * al + .5, 0, 255).astype(np.uint8)
    def page(s, f, n, al):
        if al > .003: a, x, y = s.get(n); s.blend(f, a, x, y, al)
    def layout(s, t):
        """Where everything on the map is at time t, in screen pixels."""
        v = s.v; pan = PANEL0 + (PANEL - PANEL0) * ease((t - v.ts + .7) / 1.1); c, w = v.camera(t); z = W / w; ctr = np.array([W / 2, pan / 2])
        h = w * pan / W; c = np.array([min(max(c[0], w / 2), PLAN["size"][0] - w / 2), min(max(c[1], h / 2), PLAN["size"][1] - h / 2)]); scr = lambda p: (p - c) * z + ctr      # never look past the edge of the plan
        dots, lines, cards, labels = [], [], [], []
        for p in v.places:
            a = fade(t, p["on"], p["off"] + .3, .45, .45)
            if a > 0: dots.append((p, scr(p["xy"]), a))
        for q in v.walks:
            for on, sec, off in q["times"]:
                if on <= t < off + .6: lines.append((q, [scr(x) for x in q["xy"]], walk_ease((t - on) / sec) if sec else 1., (ease((t - on) / .8) if not sec else 1.) * (1 - ease((t - off) / .6))))
        for q in v.cards:
            a = min(ease((t - q["on"]) / .7), 1 - ease((t - q["off"] + .1) / .5))
            if a > 0:
                h_, w_ = s.get(q["key"])[0].shape[:2]; k = .6 + .4 * a if q["frm"] is not None else 1; x = SIDE if q.get("side") == "left" else W - SIDE - w_
                y = q.get("top", TOP) if q["slot"] == 0 else TOP + 24 + max(s.get(o["key"])[0].shape[0] for o in v.cards if o["shot"] == q["shot"] and o["slot"] == 0); m = np.array([x + w_ / 2, min(y, PANEL - 14 - h_) + h_ / 2])
                m = scr(q["frm"]) + (m - scr(q["frm"])) * a if q["frm"] is not None else m; cards.append((q["key"], m[0] - w_ * k / 2, m[1] - h_ * k / 2, w_ * k, h_ * k, a, k))
        def label(n, p, side, al, r=0, d=(0, 0), always=False):
            h_, w_ = s.get(n)[0].shape[:2]
            x, y = {"right": (p[0] + r + 9, p[1] - h_ / 2), "left": (p[0] - r - 9 - w_, p[1] - h_ / 2), "above": (p[0] - w_ / 2, p[1] - r - 6 - h_), "below": (p[0] - w_ / 2, p[1] + r + 6), "centre": (p[0] - w_ / 2, p[1] - h_ / 2)}[side]; x += d[0]; y += d[1]
            if always: al *= min(1., max(0., (min(x, W - x - w_, y, pan - y - h_) + 20) / 20))
            for _, cx, cy, cw, ch, a, _ in cards:                                                      # names fade under a picture
                if x < cx + cw + 8 and cx < x + w_ + 8 and y < cy + ch + 8 and cy < y + h_ + 8: al *= 1 - a
            if al > .003: labels.append((n, x, y, w_, h_, al))
        near = ease((NAMES_FROM * 1.25 - w / METRE) / (NAMES_FROM * .35)) * ease((t - v.ts) / 1.)
        named = {p["name"]: a for p, _, a in dots}              # a name on the plan goes while a place of the same name is pointed out
        for q in v.streets: label(q["key"], scr(q["xy"]), "centre", (1 - named.get(q["name"], 0)) * near * (ease((t - q["on"]) / 1.) if q["on"] else 1), always=True)
        for q, xy, u, a in lines:
            if q["at"] is not None and "label" in q: label(q["key"], scr(q["at"]), q["side"], a * ease((u - .55) / .3), 6)
        for p, xy, a in dots:
            n = ease((t - p["named"]) / .8) if p["named"] else 1.
            if "was" in p and n < 1: label(p["key"] + "was", xy, p["side"], a * (1 - ease(n * 2)), DOT, p["nudge"])
            label(p["key"], xy, p["side"], a * (ease(n * 2 - 1) if p["named"] else 1), DOT, p["nudge"])
        busy = [(x, y, x + w_, y + h_) for n, x, y, w_, h_, al in labels if not n.startswith("street") and al > .02]
        def room(l):                                                                                    # street names give way to the names of places
            n, x, y, w_, h_, al = l
            return (n, x, y, w_, h_, 0) if n.startswith("street") and any(x < b[2] - 4 and b[0] + 4 < x + w_ and y < b[3] - 4 and b[1] + 4 < y + h_ for b in busy) else l
        level = {q["key"] for q in v.streets if min(q["angle"] % 90, -q["angle"] % 90) < 4}; kept = []; out = []
        for n, x, y, w_, h_, al in map(room, labels):                                                   # and a level or upright street name gives way to one listed before it
            if n in level:
                for b in kept: al *= min(1., max(0., (max(b[0] - x - w_, x - b[2], b[1] - y - h_, y - b[3]) + 2) / 12))
                if al > .003: kept.append((x, y, x + w_, y + h_))
            out.append((n, x, y, w_, h_, al))
        return int(round(pan)), c, z, dots, lines, cards, out
    def draw_line(s, f, q, pts, u, al):
        """A walk up to the point it has reached. Red: a walk in the novel. Dashed: a way he does not take. Wide and pale: a street that is pointed out."""
        far = q["far"]; reach = far[-1] * u; n = int(np.searchsorted(far, reach, side="right")); path = [np.asarray(p, float) for p in pts[:n]]
        if n < len(pts): k = (reach - far[n - 1]) / max(1e-6, far[n] - far[n - 1]); path.append(path[-1] + (np.asarray(pts[n]) - path[-1]) * k)
        if len(path) < 2 or reach <= 0: return f
        g = f.copy(); one = lambda p: np.array([pt(x) for x in p], np.int32).reshape(-1, 1, 2)
        if q["style"] == "street": cv2.polylines(g, [one(path)], False, RED, int(q.get("wide", 26)), cv2.LINE_AA, 4); return cv2.addWeighted(g, .36 * al, f, 1 - .36 * al, 0)
        if q["style"] == "walk": cv2.polylines(g, [one(path)], False, (255, 255, 255), 13, cv2.LINE_AA, 4); cv2.polylines(g, [one(path)], False, RED, 7, cv2.LINE_AA, 4)
        else:
            full = np.array(pts, float); seg = np.hypot(*np.diff(full, axis=0).T); cum = np.r_[0, np.cumsum(seg)]; end = cum[-1] * u; at = lambda d: np.array([np.interp(d, cum, full[:, 0]), np.interp(d, cum, full[:, 1])]); parts = []
            for d in np.arange(0, end, 30.): stop_ = min(d + 18, end); parts.append([at(d)] + [full[i] for i in range(len(cum)) if d < cum[i] < stop_] + [at(stop_)])
            for col, th in (((255, 255, 255), 13), (GREY, 7)): cv2.polylines(g, [one(p) for p in parts], False, col, th, cv2.LINE_AA, 4)
        if u < 1 and q["style"] == "walk": cv2.circle(g, pt(path[-1]), 15 * S, (255, 255, 255), -1, cv2.LINE_AA, 4); cv2.circle(g, pt(path[-1]), 11 * S, RED, -1, cv2.LINE_AA, 4)      # the walker
        return g if al >= 1 else cv2.addWeighted(g, al, f, 1 - al, 0)
    def frame(s, t):
        v = s.v
        if t > v.end_map + .9: f = np.full((H, W, 3), 255, np.uint8); s.page(f, "credits", 1); return f
        y, c, z, dots, lines, cards, labels = s.layout(t); f = np.full((H, W, 3), 255, np.uint8); f[:y] = s.plan.view(c, z, y)
        for n, x, y_, _, _, al in labels:
            if n.startswith("street"): s.blend(f, s.get(n)[0], x, y_, al)
        for style in ("street", "unused", "walk"):
            for q, pts, u, al in lines:
                if q["style"] == style and al > .003: f = s.draw_line(f, q, pts, u, al)
        for p, xy, a in dots:
            g = f.copy(); r = DOT * (.4 + .6 * a); cv2.circle(g, pt(xy), int((r + 3) * S), (255, 255, 255), -1, cv2.LINE_AA, 4); cv2.circle(g, pt(xy), int(r * S), GREY if p.get("quiet") else RED, -1, cv2.LINE_AA, 4); f = cv2.addWeighted(g, a, f, 1 - a, 0)
        for n, x, y_, _, _, al in labels:
            if not n.startswith("street"): s.blend(f, s.get(n)[0], x, y_, al)
        for n, x, y_, _, _, a, k in cards: im = s.get(n)[0]; s.blend(f, im if k > .999 else cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), x, y_, a)
        f[y:] = 255; f[y:y + 2] = (209, 204, 200)
        if t < v.ts + .4:
            s.page(f, "title", fade(t, .4, v.ts - .3, .5))
            if v.d.get("subtitle"): s.page(f, "sub", fade(t, .9, v.ts - .3, .5))
        for i, q in enumerate(v.shots):
            if q["start"] - .1 < t < q["end"] + .1: s.page(f, f"cap{i}", fade(t, q["start"], q["end"])); s.page(f, f"note{i}", fade(t, q["start"], q["end"]))
        for i, q in enumerate(v.shots):                                                               # which part of the novel: stays while the part stays
            if q.get("part") and q["start"] - .3 < t < q["end"] + .3:
                before = i and v.shots[i - 1].get("part") == q["part"]; after = i + 1 < len(v.shots) and v.shots[i + 1].get("part") == q["part"]
                if before and t < q["start"]: continue
                if after and t >= q["end"]: continue
                s.page(f, f"part{q['part']}", fade(t, q["start"] - (9 if before else 0), q["end"] + (9 if after else 0), .3, .3))
        if t > v.end_map: g = np.full_like(f, 255); s.page(g, "credits", 1); u = ease((t - v.end_map) / .8); f = cv2.addWeighted(g, u, f, 1 - u, 0)
        return f

# ---------------------------------------------------------------- checks
def check(v):
    """Go through the whole film for names that run into each other, are hidden or are too short to read."""
    film, found, shown = Film(v), {}, {}; word = {p["key"]: p["name"] for p in v.places} | {p["key"] + "was": p["was"] for p in v.places if "was" in p} | {w["key"]: w.get("label", "") for w in v.walks}
    for i in range(int(v.ts * 5), int(v.end_map * 5)):
        t = i / 5; y, _, _, dots, _, cards, labels = film.layout(t); vis = [l for l in labels if not l[0].startswith("street")]
        for n, x, y_, w, h, al in vis:
            if al > .8 and x > -2 and y_ > -2 and x + w < W + 2 and y_ + h < y + 2: shown[n] = shown.get(n, 0) + .2
        big = [(n, x + 6, y_ + 6, x + w - 6, y_ + h - 6) for n, x, y_, w, h, al in vis if al > .5]
        for j, a in enumerate(big):
            for b in big[j + 1:]:
                if a[1] < b[3] and b[1] < a[3] and a[2] < b[4] and b[2] < a[4] and a[0].replace("was", "") != b[0].replace("was", ""): found.setdefault((word[a[0]], "the name " + word[b[0]]), []).append(t)
            for p, xy, al in dots:
                if p["key"] != a[0].replace("was", "") and al > .5 and math.hypot(xy[0] - min(max(xy[0], a[1]), a[3]), xy[1] - min(max(xy[1], a[2]), a[4])) < DOT: found.setdefault((word[a[0]], "the circle of " + p["name"]), []).append(t)
        for n, x, y_, w, h, al, _ in cards:
            for p, xy, a in dots:
                if al > .99 and a > .5 and x < xy[0] < x + w and y_ < xy[1] < y_ + h: found.setdefault(("The picture " + next(c["file"] for c in v.cards if c["key"] == n), "the circle of " + p["name"]), []).append(t)
    say = [f"{a} touches {b} for {len(ts) / 5:.1f} s, from {int(ts[0] // 60)}:{ts[0] % 60:04.1f}." for (a, b), ts in found.items() if len(ts) > 2]
    return say + [f"The name {word[k]} is not readable: it is hidden, outside the view or shown for under a second." for k in word if word[k] and shown.get(k, 0) < 1]
def preview(v):
    """One frame of every shot, when everything in it has arrived."""
    film = Film(v); w, h, cols = 640, 360, 4; out = []
    for i, s in enumerate(v.shots):
        t = s["end"] - .75; f = cv2.resize(film.frame(t), (w, h), interpolation=cv2.INTER_AREA); f[:, -3:] = f[-3:] = 120; tag = f"{i + 1}. {s['id']}  {int(s['start'] // 60)}:{int(s['start'] % 60):02d}"
        cv2.rectangle(f, (0, h - 24), (12 + 10 * len(tag), h - 3), (60, 60, 60), -1); cv2.putText(f, tag.encode("ascii", "replace").decode(), (6, h - 9), cv2.FONT_HERSHEY_SIMPLEX, .5, (255, 255, 255), 1, cv2.LINE_AA); out.append(f)
    out += [np.full((h, w, 3), 255, np.uint8)] * (-len(out) % cols); save(OUT + f"/preview{SUFFIX}.jpg", np.vstack([np.hstack(out[i:i + cols]) for i in range(0, len(out), cols)])); print(f"one frame of every shot: output/preview{SUFFIX}.jpg")
def save(path, im, quality=90): cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tofile(path)

# ---------------------------------------------------------------- output
PIECES = 4; WORKERS = int(os.environ.get("WORKERS", max(1, min(4, (os.cpu_count() or 2) // 2))))
def cuts(v):
    """The frames where the pieces start, and the full frames (key frames) in each piece. Both are put where a shot changes, because a full frame in a still view shows as a faint pulse."""
    n = round(v.end * FPS); new = [round((s["start"] + .35) * FPS) for s in v.shots]; ends = [0] + [min(new, key=lambda f: abs(f - n * i / PIECES)) for i in range(1, PIECES)] + [n]
    return ends, [",".join(f"{(f - a) / FPS:.4f}" for f in new if a < f < b) or "0" for a, b in zip(ends, ends[1:])]
def mp4_piece(i):
    cv2.setNumThreads(1); v = Video(); film = Film(v); ends, full = cuts(v); lo, hi = ends[i], ends[i + 1]
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-an", "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int+full_chroma_inp", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                          "-c:v", "libx264", "-preset", "faster", "-crf", "18", "-g", "9999", "-force_key_frames", full[i], "-pix_fmt", "yuv420p", "-threads", "2", f"{WORK}/piece{i}.mp4"], stdin=subprocess.PIPE)
    for k in range(lo, hi): p.stdin.write(film.frame(k / FPS).tobytes())
    p.stdin.close(); return p.wait()
def webm_piece(i): return subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", f"{WORK}/piece{i}.mp4", "-an", "-c:v", "libvpx-vp9", "-g", "9999", "-force_key_frames", cuts(Video())[1][i], "-crf", "31", "-b:v", "0", "-row-mt", "1", "-tile-columns", "2", "-cpu-used", "4", "-threads", "2", f"{WORK}/piece{i}.webm"]).returncode
def render(v, ext):
    t0 = time.time(); print(f"making the {ext.upper()} ({v.end:.0f} seconds of video), which takes several minutes ...", flush=True)
    fresh = multiprocessing.get_context("spawn")               # Linux would copy this process instead, and OpenCV can then freeze
    with ProcessPoolExecutor(WORKERS, mp_context=fresh) as ex: codes = list(ex.map(mp4_piece if ext == "mp4" else webm_piece, range(PIECES)))
    if any(codes): raise SystemExit(f"ffmpeg failed: {codes}")
    open(f"{WORK}/list_{ext}.txt", "w").writelines(f"file 'piece{i}.{ext}'\n" for i in range(PIECES)); name = f"{v.d['file_name']}{SUFFIX}.{ext}"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", f"{WORK}/list_{ext}.txt", "-c", "copy"] + (["-movflags", "+faststart"] if ext == "mp4" else []) + [f"{OUT}/{name}"], check=True); print(f"output/{name} is ready ({(time.time() - t0) / 60:.1f} minutes)", flush=True)
def credits(v):
    """A text file with every source, picture and place, for the description page on Commons."""
    c = v.d["closing"]; o = [plain(tr(v.d["title"])), "", f"{tr('Licence of the video')}: {c['licence']}", "", tr("MAP"), "[[:File:Plan of Saint-Petersburg by Musnitsky, 1868.jpg]]", "  " + plain(tr(c["map"])), "", tr("PICTURES (cropped and resized)")]
    o += list(dict.fromkeys(f"[[:File:{q.get('commons', q['file'])}]]\n  {plain(tr(q['credit']))}" for q in v.cards)) + ["", tr("SOURCES")] + [plain(tr(s)) for s in c["sources"]] + [""] + [f"{plain(tr(s['caption']))}\n  {plain(tr(s['source']))}" for s in v.shots]
    o += ["", tr("PLACES, in the order of the video")] + list(dict.fromkeys(f"{tr(p['name']):<44} {p['lat']:>9.4f} {p['lon']:>9.4f}   {p.get('coordinates', '')}" for p in v.places))
    open(f"{OUT}/{v.d['file_name']}{SUFFIX}_credits.txt", "w", encoding="utf8").write("\n".join(o) + "\n"); print(f"output/{v.d['file_name']}{SUFFIX}_credits.txt is ready")

def main(*args):
    args = [a for a in args if a != LANG] if LANG else list(args); what, rest = args[0] if args else "all", args[1:]
    if what == "where": a, b = map(float, rest); print("latitude %.5f, longitude %.5f" % latlon(a, b) if a > 90 else "pixel %.0f, %.0f" % tuple(px(a, b))); return
    if what == "plan" and rest: return make_plan(rest[0])
    if rest and what != "still": raise SystemExit(f"\nThere is no translation_{rest[0]}.toml.\n")
    if what not in ("all", "preview", "still", "mp4", "webm", "check"): raise SystemExit(__doc__)
    os.makedirs(WORK, exist_ok=True); sys.stdout.reconfigure(errors="replace"); v = Video()
    if what in ("all", "mp4", "webm") and not shutil.which("ffmpeg"): raise SystemExit("\nffmpeg is needed to make the video. See README.md.\n")
    if what == "webm": return render(v, "webm")
    print(f"{len(v.shots)} shots, {len(v.places)} places, {len(v.walks)} walks, {len(v.cards)} pictures, {int(v.end // 60)}:{round(v.end % 60):02d} long"); say = untranslated(v.d) + layers(v)
    if what == "still":
        film = Film(v)
        for a in rest: save(f"{OUT}/still{SUFFIX}_{a}.jpg", film.frame(float(a)))
        return
    say += check(v)
    if say: print("\nWorth a look (the video is made anyway):\n  - " + "\n  - ".join(say) + "\n")
    if what == "preview": preview(v)
    if what in ("all", "mp4"): render(v, "mp4")
    if what == "all": render(v, "webm"); credits(v)
if __name__ == "__main__": main(*sys.argv[1:])
