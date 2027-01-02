"""Builds the video described in video.toml.

    python make_video.py preview         a picture with two frames of every shot (output/preview.jpg)
    python make_video.py                 everything: checks, MP4, WebM and the credits file
    python make_video.py still 12.5 40   single frames, at these seconds
    python make_video.py mp4             only the MP4 (the WebM is then made from it with "webm")
    python make_video.py webm
    python make_video.py preview ru      any of these in another language, from translation_ru.toml

You should not need to change this file. The captions, places, pictures and camera views are in video.toml, the lines in routes.toml.
"""
import base64, functools, hashlib, html, json, math, multiprocessing, os, re, shutil, subprocess, sys, time, tomllib, urllib.parse, urllib.request
from concurrent.futures import ProcessPoolExecutor
import cv2, numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); OUT = HERE + "/output"
LANG = next((a for a in sys.argv[1:] if re.fullmatch("[a-z-]+", a) and os.path.exists(f"{HERE}/translation_{a}.toml")), ""); SUFFIX = "_" + LANG if LANG else ""      # the language, and the end of every file name made in it
WORK = OUT + "/work" + SUFFIX; LAYERS = WORK + "/layers"; LEVELS = OUT + "/work/maps"      # everything in output/work can be deleted
W, H, FPS, PANEL, PANEL0 = 1920, 1080, 30, 830, 700            # the white caption strip starts at PANEL (PANEL0 under the title)
RED, INK, GREY, LAND, WATER = (36, 36, 179), (34, 33, 32), (93, 89, 84), (230, 240, 244), (216, 203, 178)      # BGR

def stop(text): raise SystemExit("\nPlease check the text files: " + text + "\n")
def ease(x): x = min(1., max(0., x)); return x * x * x * (x * (6 * x - 15) + 10)
def steady(x, e=.12):
    """From 0 to 1 at an even speed, with a gentle start and stop."""
    x = min(1., max(0., x)); k = 1 / (1 - e); return k * x * x / (2 * e) if x < e else 1 - k * (1 - x) ** 2 / (2 * e) if x > 1 - e else k * (x - e / 2)
def fade(t, a, z, i=.4, o=.3): return max(0., min(ease((t - a) / i), 1 - ease((t - z + o) / o)))
def markup(s): return re.sub(r"\*([^*]+)\*", r"<i>\1</i>", html.escape(s, quote=False))      # *words* become italic
def plain(s): return s.replace("*", "")
def r6(x): return round(x, 6)

# ---------------------------------------------------------------- the map: metres east and south of a point in the middle of London
def px(lat, lon): return np.array([(lon + .12) * 69460., (51.5 - lat) * 111250.])
def zoompath(c0, w0, c1, w1, s, rho=1.25):
    """Smooth zoom-and-pan between two views (van Wijk and Nuij, 2003)."""
    d = c1 - c0; u1 = float(np.hypot(*d))
    if u1 < 1e-3: return c0 + d * s, w0 * (w1 / w0) ** s
    b0 = (w1**2 - w0**2 + rho**4 * u1**2) / (2 * w0 * rho**2 * u1); b1 = (w1**2 - w0**2 - rho**4 * u1**2) / (2 * w1 * rho**2 * u1)
    r0, r1 = math.log(-b0 + math.sqrt(b0 * b0 + 1)), math.log(-b1 + math.sqrt(b1 * b1 + 1)); q = (r1 - r0) / rho; z = s * q
    return c0 + d * (w0 / rho**2 * (math.cosh(r0) * math.tanh(rho * z + r0) - math.sinh(r0)) / u1), w0 * math.cosh(r0) / math.cosh(rho * z + r0)
def spline(p, n=12):
    """A smooth line through the points."""
    p = np.asarray(p, float); q = np.vstack([p[:1], p, p[-1:]]); out = []
    for i in range(1, len(q) - 2):
        a, b, c, d = q[i - 1:i + 3]; u = np.linspace(0, 1, n, endpoint=False)[:, None]; out.append(.5 * (2 * b + (c - a) * u + (2 * a - 5 * b + 4 * c - d) * u**2 + (3 * b - a - 3 * c + d) * u**3))
    return np.vstack(out + [p[-1:]])
def chaikin(p, n=2):
    """A closed outline with its corners rounded."""
    for _ in range(n): q = np.roll(p, -1, 0); p = np.stack([.75 * p + .25 * q, .25 * p + .75 * q], 1).reshape(-1, 2)
    return p

class Route:
    """A line on the map. Its parts are solid where the story names the way and dotted where it does not."""
    def __init__(s, r):
        s.id, s.parts, s.names, s.stops, n = r["id"], [], r.get("name", []), [], 0.
        for q in r["part"]:
            p = np.array([px(*x) for x in q["points"]]); at = [(n, x) for x in p] if r.get("stops") else []; p = spline(p) if q.get("smooth") else p; c = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))]); s.parts.append((p, c, n, q.get("dotted", False))); s.stops += [(n + c[np.argmin(np.hypot(*(p - x).T))], x) for _, x in at]; n += c[-1]
        s.length = n
    def at(s, u):
        d = min(max(u, 0), 1) * s.length
        for p, c, n, _ in s.parts:
            if d <= n + c[-1] + 1e-6: return np.array([np.interp(d - n, c, p[:, 0]), np.interp(d - n, c, p[:, 1])])
        return s.parts[-1][0][-1]
    def where(s, xy):
        """How far along the line the nearest point to xy is, from 0 to 1."""
        u = np.linspace(0, 1, 2000); q = np.array([s.at(x) for x in u]); return float(u[np.argmin(np.hypot(*(q - xy).T))])
    def cut(s, u0, u1, gap):
        """What to draw between two points of the line: [(points, dotted)]. Dots are `gap` metres apart."""
        out, a, b = [], u0 * s.length, u1 * s.length
        for p, c, n, dotted in s.parts:
            lo, hi = max(a - n, 0), min(b - n, c[-1])
            if hi <= lo: continue
            if dotted: d = np.arange(math.ceil(lo / gap) * gap, hi, gap)
            else: d = np.concatenate([[lo], c[(c > lo) & (c < hi)], [hi]])
            if len(d): out.append((np.stack([np.interp(d, c, p[:, 0]), np.interp(d, c, p[:, 1])], 1), dotted))
        return out

# ---------------------------------------------------------------- reading video.toml
KEYS = {"the top of the file": ("title subtitle file_name title_seconds title_map title_view closing_seconds shot closing", "title file_name title_seconds title_map title_view closing_seconds shot closing"),
        "a story": ("n title year place lat lon side nudge what why others", "n title year place lat lon"),
        "a shot": ("id seconds caption source map map_changes camera follow dots pale dots_appear dot_style groups others names lines labels marks photo key water", "seconds caption source"),
        "a line": ("route from to stays style", "route"), "a label": ("text below lat lon story side nudge style from to stays gap", "text"), "a mark": ("kind lat lon km from to stays", "kind lat lon"),
        "a photo": ("file commons caption credit crop lat lon story side top width from to stays", "file caption credit"), "[closing]": ("sources map licence", "sources map licence")}
def keys(what, d, where=""):
    known, need = (k.split() for k in KEYS[what])
    for k in d:
        if k not in known: stop(f"{what}{where} has a line “{k}” that the script does not know. It knows: {', '.join(known)}.")
    for k in need:
        if k not in d: stop(f"{what}{where} needs a line “{k}”.")
def read(name):
    try: return tomllib.load(open(f"{HERE}/{name}", "rb"))
    except tomllib.TOMLDecodeError as e: raise SystemExit(f"\n{name} cannot be read: {e}.\nUsually a quote mark, a comma or a bracket is missing on that line or the one before.\n")

OWN = ["Sources", "Maps", "Pictures", "All from Wikimedia Commons.", "Licence of the video", "MAPS", "PICTURES (cropped and resized)", "SOURCES", "PLACES"]      # words that are not in video.toml
BOOTH = [("#c9a227", "wealthy"), ("#c5281c", "middle class"), ("#d98d80", "fairly comfortable"), ("#7f6a78", "mixed"), ("#7d9cb0", "poor"), ("#22386b", "very poor"), ("#151515", "“vicious, semi-criminal”")]      # the key of Charles Booth's map
TRANSLATION = read(f"translation_{LANG}.toml") if LANG else {}
def same(s): return s.translate(str.maketrans("’‘“”", "''\"\""))      # curly and straight quotes count as the same
WORDS = {same(k): x for k, x in TRANSLATION.get("text", {}).items()}
def tr(s): return WORDS.get(same(s), s).replace(" — ", "\u00a0— ")      # everything a viewer reads goes through here
def untranslated(v):
    """Texts without a translation (they are shown in English), and translations of texts that are no longer there."""
    if not LANG: return []
    d = v.d; c = d["closing"]; used = OWN + [n for _, n in BOOTH] + [d["title"], d.get("subtitle", ""), *c["sources"], c["map"]] + [s[k] for s in v.shots for k in ("caption", "source")] + [q[k] for q in v.labels for k in ("text", "below") if k in q] + [q[k] for q in v.cards for k in ("caption", "credit")]
    f = f"translation_{LANG}.toml"; return [f"{f} has no line for “{x}”, so it is shown in English." for x in dict.fromkeys(used) if x and same(x) not in WORDS] + [f"{f} has a line that nothing uses any more: “{x}”." for x in WORDS if x not in map(same, used)]

DOT = {"red": (12, RED, 1., (255, 255, 255), 2.5), "small": (9, RED, 1., (255, 255, 255), 2.5), "pale": (9, RED, .4, (255, 255, 255), 2.), "grey": (5, GREY, .75, (255, 255, 255), 1.2), "booth": (10, (255, 255, 255), 1., (17, 17, 17), 6),
       "person": (10, GREY, 1., (255, 255, 255), 2.5), "home": (10, (255, 255, 255), 1., INK, 5), "station": (6, (255, 255, 255), 1., GREY, 3), "end": (12, RED, 1., (255, 255, 255), 2.5)}      # radius, colour, strength, rim, width of the rim
class Video:
    """Everything in video.toml with its time on the clock."""
    def __init__(v):
        v.d = d = read("video.toml"); keys("the top of the file", d); keys("[closing]", d["closing"]); v.shots, v.ts = d["shot"], d["title_seconds"]; v.routes = {r["id"]: Route(r) for r in read("routes.toml")["route"]}
        v.story = {}; t = v.ts
        for s in read("stories.toml")["story"]: keys("a story", s, f" “{s.get('title')}”"); v.story[s["n"]] = dict(s, xy=px(s["lat"], s["lon"]))
        for i, s in enumerate(v.shots): s.setdefault("id", f"shot-{i + 1}"); keys("a shot", s, f" “{s['id']}”"); s["start"] = t; t = s["end"] = r6(t + s["seconds"])
        v.end_map = t; v.end = r6(t + d["closing_seconds"]); v.index = {s["id"]: i for i, s in enumerate(v.shots)}
        if len(v.index) < len(v.shots): stop("two shots have the same id.")
        v.cam, v.follow, v.base, v.lines, v.labels, v.marks, v.cards, v.keytimes, v.water = [(0., px(*d["title_view"][:2]), d["title_view"][2] * 1000.)], [], [(-9., 0., d["title_map"])], [], [], [], [], [], []; v.cam.append((r6(v.ts - .5), v.cam[0][1], v.cam[0][2] * .97)); v.dotkeys = []
        for i, s in enumerate(v.shots): v.add(i, s)
        v.labels.sort(key=lambda q: q["on"]); v.camera_path()

    def add(v, i, s):
        a, sec = s["start"], s["seconds"]; on = lambda x: r6(a + x * sec); what = f" in the shot “{s['id']}”"
        def span(q, usual=0.):      # when something appears and leaves
            if q.get("stays") and q["stays"] not in v.index: stop(f"there is no shot “{q['stays']}” (see stays{what}).")
            return on(q.get("from", usual)), r6(v.shots[v.index[q["stays"]]]["end"]) if q.get("stays") else on(q.get("to", 1.))
        def place(q):
            if "story" in q: return v.story[q["story"]]["xy"]
            if "lat" not in q: stop(f"something{what} needs lat and lon, or the number of a story.")
            return px(q["lat"], q["lon"])
        if s.get("map") and s["map"] != v.base[-1][2]: m = s.get("map_changes", [0., min(1., 1.4 / sec)]); v.base.append((on(m[0]), on(m[1]), s["map"]))
        for c in s.get("camera", []): v.cam.append((on(c[0]), px(c[1], c[2]), c[3] * 1000.))
        for q in s.get("lines", []):
            keys("a line", q, what); t0, t1 = on(q.get("from", 0.)), on(q.get("to", 1.)); r = v.routes.get(q["route"]) or stop(f"there is no line “{q['route']}” in routes.toml (see{what})."); off = r6(v.shots[v.index[q["stays"]]]["end"]) if q.get("stays") else s["end"]
            v.lines.append(dict(route=r, t0=t0, t1=t1, off=off, style=q.get("style", "red")))
            end = next((r6(x["end"]) for x in v.shots if t1 <= x["end"] + .01), v.end_map)
            for n in r.names if q.get("style") != "past" else []:      # names along the line appear when the line gets there, and leave with the shot
                p = px(n["lat"], n["lon"]); u = r.where(p); lo, hi = 0., 1.
                for _ in range(30): m = (lo + hi) / 2; lo, hi = (m, hi) if steady(m) < u else (lo, m)
                v.labels.append(dict(dict(gap=12), **n, xy=p, on=r6(t0 + lo * (t1 - t0) - .1), off=min(end, r6(t0 + lo * (t1 - t0) + n["lasts"])) if "lasts" in n else end, halo=s.get("map", v.base[-1][2])))
        f = s.get("follow")
        if f: q = next((l for l in v.lines if l["route"].id == f["route"] and l["t0"] >= a - 1e-6), None) or stop(f"“follow”{what} needs its line in the same shot."); v.follow.append((on(f["from"]), on(f["to"]), q, f["km"] * 1000.)); v.cam += [(on(f["from"]), None, f["km"] * 1000.), (on(f["to"]), None, f["km"] * 1000.)]
        v.dotkeys.append((s, {n: "pale" for n in s.get("pale", [])} | {n: s.get("dot_style", "red") for n in (v.story if s.get("dots") == "all" else s.get("dots", []))}))
        for n in s.get("names", []): q = v.story[n]; v.labels.append(dict(text=q["place"], xy=q["xy"], side=q.get("side", "right"), nudge=q.get("nudge", [0, 0]), style="name", on=on(s.get("dots_appear", [0, 0])[1]) + .3, off=s["end"], gap=12, halo=s.get("map", v.base[-1][2])))
        for q in s.get("labels", []): keys("a label", q, what); t0, t1 = span(q); v.labels.append(dict(q, xy=place(q), on=t0, off=t1, gap=q.get("gap", 12 if "story" in q else 0), halo=v.base[-1][2]))
        for q in s.get("marks", []): keys("a mark", q, what); t0, t1 = span(q); v.marks.append(dict(q, xy=place(q), on=t0, off=t1))
        for q in s.get("photo", []): keys("a photo", q, what); t0, t1 = span(q, .2); v.cards.append(dict(q, key=f"card_{len(v.cards)}", xy=place(q), on=t0, off=t1, shot=i))
        if s.get("key"): v.keytimes.append((a, s["end"]))
        if s.get("others"): v.water.append((a, s["end"]))      # the grey dots of the other places

    def camera_path(v):
        """The view in every frame. Between two views the camera moves smoothly; along a line it follows the end of the line."""
        n = int(v.end_map * FPS) + 60; ts = np.arange(n) / FPS; C, L = np.zeros((n, 2)), np.zeros(n); pad = 2 * FPS
        for a, z, q, w in v.follow:
            m = np.arange(int(a * FPS), int(z * FPS) + 1); head = np.array([q["route"].at(steady((t / FPS - q["t0"]) / (q["t1"] - q["t0"]))) for t in m]); k = np.exp(-.5 * (np.arange(-pad, pad + 1) / (.9 * FPS)) ** 2); k /= k.sum()
            h = np.pad(head, ((pad, pad), (0, 0)), mode="edge"); h = np.stack([np.convolve(h[:, j], k, "valid") for j in (0, 1)], 1); keep = m < n; C[m[keep]] = h[keep]; L[m[keep]] = math.log(w)
            for j, c in enumerate(v.cam):
                if c[1] is None and abs(c[0] - a) < 1e-6: v.cam[j] = (c[0], h[0], c[2])
                if c[1] is None and abs(c[0] - z) < 1e-6: v.cam[j] = (c[0], h[-1], c[2])
        cam = sorted(v.cam, key=lambda c: c[0]) + [(v.end + 9, v.cam[-1][1], v.cam[-1][2] * .97)]; busy = [(a, z) for a, z, _, _ in v.follow]
        for (t0, c0, w0), (t1, c1, w1) in zip(cam, cam[1:]):
            if t1 - t0 < 1e-3 or any(a - 1e-6 <= t0 and t1 <= z + 1e-6 for a, z in busy): continue
            for k in range(max(0, math.ceil(t0 * FPS)), min(n, math.ceil(t1 * FPS))): c, w = zoompath(c0, w0, c1, w1, ease((k / FPS - t0) / (t1 - t0))); C[k], L[k] = c, math.log(w)
        k = np.exp(-.5 * (np.arange(-FPS, FPS + 1) / (.22 * FPS)) ** 2); k /= k.sum(); f = lambda x: np.convolve(np.pad(x, FPS, mode="edge"), k, "valid"); v.C, v.L = np.stack([f(C[:, 0]), f(C[:, 1])], 1), f(L)
    def camera(v, t): k = min(max(t * FPS, 0), len(v.L) - 1.001); i = int(k); f = k - i; return v.C[i] * (1 - f) + v.C[i + 1] * f, math.exp(v.L[i] * (1 - f) + v.L[i + 1] * f)

    def dots(v, t):
        """The dot of every story at time t: {number: [(style, strength, size)]}."""
        out = {}
        for j, (s, now) in enumerate(v.dotkeys):
            if not (s["start"] - .01 <= t < s["end"] + .01) or (t >= s["end"] and j + 1 < len(v.dotkeys)): continue
            old = v.dotkeys[j - 1][1] if j else {}; r0, r1 = s.get("dots_appear", [0, 0]); new = sorted((n for n in now if n not in old), key=lambda n: np.hypot(*(v.story[n]["xy"] - px(51.5233, -.1583))))
            for n in set(now) | set(old):
                if n in now and n in old: u = ease((t - s["start"]) / .8); out[n] = [(now[n], 1., 1.)] if now[n] == old[n] else [(old[n], 1 - u, 1.), (now[n], u, 1.)]
                elif n in now: k = new.index(n) / max(1, len(new) - 1); g = (t - s["start"] - (r0 + (r1 - r0) * k) * s["seconds"]) / .5; out[n] = [(now[n], ease(g * 1.6), 1 + .9 * (1 - ease(g)))] if g > 0 else []
                else: out[n] = [(old[n], 1 - ease((t - s["start"]) / .6), 1.)]
            for i, (a, b, group) in enumerate(s.get("groups", [])):      # one group after another stands out
                e = fade(t, s["start"] + a * s["seconds"] - (.5 if i else 0), s["start"] + b * s["seconds"] + (1 if b >= 1 else 0), .5, .5)
                for n in out: out[n] = [(st, al * (1 if n in group else 1 - .72 * e), k * (1 + .28 * e if n in group else 1)) for st, al, k in out[n]]
        return out

# ---------------------------------------------------------------- text and photo layers
CSS = """*{margin:0;padding:0;box-sizing:border-box}
html,body{width:1920px;height:1080px;background:transparent;color:#202122;overflow:hidden}
body{font-family:Arimo,Arial,sans-serif}
.abs{position:absolute}
.say{position:absolute;left:120px;top:852px;width:1680px;font-size:50px;line-height:1.3;text-wrap:balance}
.src{position:absolute;left:120px;bottom:30px;color:#54595d;white-space:nowrap}
.h{font-family:'Libertinus Serif',serif;border-bottom:2px solid #a2a9b1;line-height:1.15}
.l{white-space:nowrap;line-height:1.16;paint-order:stroke fill;-webkit-text-stroke:8px var(--halo);stroke-linejoin:round}
.l small{display:block;font-family:Arimo,Arial,sans-serif;font-size:27px;font-weight:400;line-height:1.22}
.l small.q,.quote{font-family:'Libertinus Serif',serif;font-style:italic;font-size:34px}
.key i{display:inline-block;width:38px;height:20px;margin-right:12px;vertical-align:-2px;border:1px solid rgba(0,0,0,.35)}
"""
STYLE = {"bold": "font-size:33px;font-weight:700", "name": "font-size:29px", "pale": "font-size:27px;color:#54595d", "quote": "", "street": "font-size:31px;font-weight:700", "area": "font-family:'Libertinus Serif',serif;font-size:40px;letter-spacing:8px;color:#54595d", "area-dark": "font-family:'Libertinus Serif',serif;font-size:50px;letter-spacing:8px;color:#111",
         "water": "font-family:'Libertinus Serif',serif;font-style:italic;font-size:32px;color:#47707f", "count": "font-family:'Libertinus Serif',serif;font-size:84px;line-height:1"}
def font_css():
    """Embed the bundled fonts, so nothing has to be installed."""
    return "".join(f"@font-face{{font-family:'{fam}';font-style:{style};font-weight:{w};src:url(data:font/ttf;base64,{base64.b64encode(open(f'{HERE}/fonts/{f}.ttf', 'rb').read()).decode()})}}\n"
                   for fam, f, style, w in (("Libertinus Serif", "LibertinusSerif-Regular", "normal", "400"), ("Libertinus Serif", "LibertinusSerif-Italic", "italic", "400"), ("Arimo", "Arimo", "normal", "400 700"), ("Arimo", "Arimo-Italic", "italic", "400 700")))
def photo(name, commons=None):
    """A picture from the photos folder. If it is not there yet, it is fetched from Wikimedia Commons."""
    path = f"{HERE}/photos/{name}"
    if not os.path.exists(path):
        url = "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote((commons or name).replace(" ", "_")) + "?width=1280"; print("fetching from Commons:", name)
        try: data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "sherlock-holmes-map-video/1.0 (video build script)"}), timeout=60).read()
        except Exception as e: stop(f"the picture “{name}” is not in the photos folder and could not be fetched from Wikimedia Commons ({e}). Is the file name exactly as on Commons?")
        if cv2.imdecode(np.frombuffer(data, np.uint8), 1) is None: stop(f"“{name}” is not a picture that can be used.")
        open(path, "wb").write(data)
    im = cv2.imdecode(np.fromfile(path, np.uint8), 1); return im if im is not None else stop(f"the picture “{name}” cannot be read.")
def closing(d, v):
    cap = lambda s: '<p style="margin-bottom:9px">' + s + "</p>"; head = lambda s, m: f'<div class="h" style="font-size:50px;padding-bottom:5px;margin:{m}px 0 16px">{tr(s)}</div>'
    return ('<div class="abs" id="fit" style="left:120px;top:44px;width:1680px;font-size:28px;line-height:1.34">' + head("Sources", 0) + "".join(cap(markup(tr(s))) for s in d["closing"]["sources"]) + head("Maps", 24) + cap(markup(tr(d["closing"]["map"])))
            + head("Pictures", 24) + cap(". ".join(dict.fromkeys(markup(tr(c["credit"]).rstrip(".")) for c in v.cards)) + ".") + "<p>" + tr("All from Wikimedia Commons.") + "</p></div>")

def layers(v):
    from playwright.sync_api import sync_playwright
    os.makedirs(LAYERS, exist_ok=True); d = v.d; esc = lambda s: markup(s).replace("\n", "<br>")
    full = {"title": f'<div class="abs h" id="fit" style="left:120px;top:734px;width:1680px;font-size:112px;padding-bottom:14px;white-space:nowrap">{markup(tr(d["title"]))}</div>',
            "sub": f'<div class="abs" style="left:120px;top:912px;font-size:46px;color:#54595d">{markup(tr(d.get("subtitle", "")))}&nbsp;</div>' if d.get("subtitle") else "", "credits": closing(d, v),
            "key": '<div class="abs key" style="left:36px;bottom:280px;background:rgba(255,255,255,.93);border:2px solid #a2a9b1;padding:14px 20px;font-size:25px;line-height:36px">' + "".join(f'<div><i style="background:{c}"></i>{tr(n)}</div>' for c, n in BOOTH) + "</div>"}
    for i, s in enumerate(v.shots): note = markup(tr(s["source"])); full[f"cap{i}"] = f'<div class="say">{markup(tr(s["caption"]))}</div>'; full[f"note{i}"] = f'<div class="src" style="font-size:{28 if len(plain(tr(s["source"]))) < 118 else 25}px">{note}</div>'
    small = {}
    for i, q in enumerate(v.labels):
        q["key"] = f"label{i}"; side = q.get("side", "right"); st = q.get("style", "bold"); halo = "#fff" if q["halo"] == "booth" else "#f4f0e6"; b = q.get("below", "")
        small[q["key"]] = f'<div class="l {"quote" if st == "quote" else ""}" style="--halo:{halo};text-align:{dict(left="right", right="left").get(side, "center")};{STYLE[st]}">{esc(tr(q["text"]))}' + (f'<small class="{"q" if re.match("“[a-z]", b) else ""}">{esc(tr(b))}</small>' if b else "") + "</div>"
    for c in v.cards:      # as large as the map allows, or "width"
        im = photo(c["file"], c.get("commons")); h_, w_ = im.shape[:2]; x0, y0, x1, y1 = c.get("crop", (0, 0, 1, 1)); im = im[int(y0 * h_):int(y1 * h_), int(x0 * w_):int(x1 * w_)]
        if not im.size: stop(f"the crop of “{c['file']}” leaves nothing. It is left, top, right, bottom, each between 0 and 1.")
        ar = im.shape[0] / im.shape[1]; w = int(min(c.get("width", 1040), (PANEL - c.get("top", TOP) - 92) / ar)); w = int(min(w, (PANEL - c.get("top", TOP) - 124) / ar)) if len(plain(tr(c["caption"]))) * 12.4 > w else w; im = cv2.resize(im, (w, round(w * ar)), interpolation=cv2.INTER_AREA if w < im.shape[1] else cv2.INTER_CUBIC); b64 = base64.b64encode(cv2.imencode(".png", im)[1].tobytes()).decode()
        small[c["key"]] = f'<div style="padding:10px;background:#f8f9fa;border:2px solid #a2a9b1;width:{w + 24}px"><img src="data:image/png;base64,{b64}" style="display:block;width:{w}px"><div style="font-size:26px;line-height:1.25;padding:8px 2px 0;text-wrap:balance">{markup(tr(c["caption"]))}</div></div>'
    css = font_css() + CSS; known = json.load(open(LAYERS + "/made.json")) if os.path.exists(LAYERS + "/made.json") else {}; made = {k: hashlib.sha1((css + x).encode()).hexdigest() for k, x in (full | small).items() if x}
    todo = [k for k in made if known.get(k) != made[k] or not os.path.exists(f"{LAYERS}/{k}.png")]; say = []      # only what has changed is typeset again
    if todo:
        with sync_playwright() as pw:
            exe = os.environ.get("CHROMIUM"); br = pw.chromium.launch(executable_path=exe) if exe else pw.chromium.launch(); pg = br.new_page(viewport=dict(width=W, height=H)); js = pg.evaluate; ready = "document.fonts.ready.then(()=>1)"
            pg.set_content(f"<style>{css}</style><body><div id='all'></div></body>"); js(ready)
            for k in todo:
                big = k in full; x = full[k] if big else f'<div id="s" style="position:absolute;left:0;top:0;padding:{0 if k.startswith("card") else 10}px">{small[k]}</div>'
                pg.evaluate("x=>{document.getElementById('all').innerHTML=x}", x); js("()=>Promise.all([document.fonts.load('400 20px Arimo'),document.fonts.load('700 20px Arimo'),document.fonts.load('italic 400 20px Arimo'),document.fonts.load('20px \"Libertinus Serif\"'),document.fonts.load('italic 20px \"Libertinus Serif\"'),...[...document.images].map(i=>i.decode())])"); js(ready)
                if k == "title": js("()=>{const e=document.getElementById('fit');let s=112;while(e.scrollWidth>1680)e.style.fontSize=(s-=2)+'px'}")
                if k == "credits" and js("()=>{const e=document.getElementById('fit');let s=28;while(e.getBoundingClientRect().bottom>1050&&s>16)e.style.fontSize=(s-=.5)+'px';return e.getBoundingClientRect().bottom>1050}"): say.append("The closing page is too long to fit.")
                if k.startswith("cap") and js("()=>{const r=document.createRange();r.selectNodeContents(document.querySelector('.say'));return r.getBoundingClientRect().bottom}") > H - 30 - 36: say.append(f"The caption of “{v.shots[int(k[3:])]['id']}” is too long: it takes more than two lines.")
                if k.startswith("note") and js("()=>document.querySelector('.src').getBoundingClientRect().right") > 1800: say.append(f"The source line of “{v.shots[int(k[4:])]['id']}” is too long.")
                if big: pg.screenshot(path=f"{LAYERS}/{k}.png", omit_background=True)
                else: pg.locator("#s").screenshot(path=f"{LAYERS}/{k}.png", omit_background=True)
            br.close()
        json.dump({k: h for k, h in made.items() if not any(k.startswith(("cap", "note", "credits")) for _ in say)}, open(LAYERS + "/made.json", "w"))
    for s in v.shots:
        n = len([w for w in plain(tr(s["caption"])).split() if w != "—"]); need = max(3.2, 1.2 + n / 2.5)
        if s["seconds"] < need - .25: say.append(f"“{s['id']}” lasts {s['seconds']} seconds, which is short for a caption of {n} words. About {need:.1f} would be better.")
    print(f"{len(made)} pieces of text and pictures, {len(todo)} of them new"); return say

# ---------------------------------------------------------------- the maps
TOP, SIDE = 24, 40                                                                # the space above and beside a picture
S = 16                                                                            # sub-pixel precision for lines and circles
MAPS = json.load(open(HERE + "/map/maps.json")); THAMES = json.load(open(HERE + "/map/thames.json"))
SHORE = [chaikin(np.array([px(la, lo) for lo, la in o])) for o in THAMES["water"]]; UPSTREAM = spline([px(la, lo) for lo, la in THAMES["upstream"]], 6)
def levels():
    """Smaller copies of the old maps, each 1.41 times smaller than the one before, so that a wide view does not flicker."""
    os.makedirs(LEVELS, exist_ok=True)
    for name, m in MAPS.items():
        src = f"{HERE}/map/{m['file']}"; done = f"{LEVELS}/{name}.json"; stamp = [os.path.getsize(src), m["levels"]]
        if os.path.exists(done) and json.load(open(done)) == stamp: continue
        a = cv2.imread(src); print(f"preparing the map {m['file']} ({a.shape[1]} x {a.shape[0]})", flush=True); h, w = a.shape[:2]
        for l in range(m["levels"]): k = 2 ** (-l / 2); np.save(f"{LEVELS}/{name}_{l}.npy", a if not l else cv2.resize(a, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA))
        k = cv2.imread(src.rsplit(".", 1)[0] + "-mask.png", 0); k = np.full((h // 8, w // 8), 255, np.uint8) if k is None else cv2.resize(k, (w // 8, h // 8), interpolation=cv2.INTER_LINEAR); e = m.get("edge", 90) / m["metres"] / 8      # where the printed map is, with a soft edge
        d = cv2.distanceTransform(cv2.copyMakeBorder((k > 127).astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT), cv2.DIST_L2, 5)[1:-1, 1:-1]; k = (255 * np.clip((d - 1) / max(1., e), 0, 1)).astype(np.uint8)
        np.save(f"{LEVELS}/{name}_mask.npy", k); json.dump(stamp, open(done, "w"))
@functools.lru_cache(60)
def level(name, l): return np.load(f"{LEVELS}/{name}_{l}.npy", mmap_mode="r")
def cutout(a, c, z, pan, m, k, flags):
    """The part of picture a that is in view. m: metres per pixel; the picture starts at MAPS[k]['x'], ['y']."""
    h, w = a.shape[:2]; s = z * m; x0, y0 = (c[0] - MAPS[k]["x"]) / m - W / 2 / s, (c[1] - MAPS[k]["y"]) / m - pan / 2 / s; i0, j0, i1, j1 = max(0, int(x0) - 2), max(0, int(y0) - 2), min(w, int(x0 + W / s) + 4), min(h, int(y0 + pan / s) + 4)
    if i1 - i0 < 2 or j1 - j0 < 2: return None
    return cv2.warpAffine(np.asarray(a[j0:j1, i0:i1]), np.array([[s, 0, (i0 - x0) * s], [0, s, (j0 - y0) * s]]), (W, pan), flags=flags, borderMode=cv2.BORDER_CONSTANT)
def old_map(name, c, z, pan):
    """An old map in this view, and how much of it covers the frame (1, or a mask). Close views use the sharper copy of the middle, where there is one."""
    d = name + "-centre"; g, k = one_map(name, c, z, pan)
    if g is None or d not in MAPS or z * MAPS[name]["metres"] < .9: return g, k
    m = MAPS[d]; h, w = level(d, 0).shape[:2]; v = np.array([W, pan]) / z / 2; a = np.array([m["x"], m["y"]]); inside = min(*(c - v - a), *(a + np.array([w, h]) * m["metres"] - c - v)) / (.06 * W / z); u = ease(min(inside, (z * MAPS[name]["metres"] - .9) / .35))
    if u <= .003: return g, k
    q, _ = one_map(d, c, z, pan); return (q if u >= .997 else cv2.addWeighted(q, u, g, 1 - u, 0)), k
def one_map(name, c, z, pan):
    m = MAPS[name]; q = min(max(-2 * math.log2(z * m["metres"] * 1.06), 0), m["levels"] - 1); l = int(q); f = q - l; g = None
    for l_, f_ in ((l, 1.), (l + 1, f)):
        if f_ < .04 or l_ >= m["levels"]: continue
        a = level(name, l_); r = MAPS[name]["metres"] * level(name, 0).shape[1] / a.shape[1]; b = cutout(a, c, z, pan, r, name, cv2.INTER_CUBIC if z * r > 1.05 else cv2.INTER_LINEAR)
        if b is None: return None, 0
        g = b if g is None else cv2.addWeighted(g, 1 - f_, b, f_, 0)
    k = level(name, "mask"); mk = cutout(k, c, z, pan, m["metres"] * level(name, 0).shape[1] / k.shape[1], name, cv2.INTER_LINEAR); return (None, 0) if mk is None else (g, 1) if mk.min() > 253 else (g, mk[..., None].astype(np.float32) / 255)
def plain_map(c, z, pan):
    f = np.empty((pan, W, 3), np.uint8); f[:] = LAND; o = np.array([W / 2, pan / 2]) - c * z
    cv2.polylines(f, [np.round((UPSTREAM * z + o) * S).astype(np.int32)], False, WATER, max(1, round(118 * z)), cv2.LINE_AA, 4)
    cv2.fillPoly(f, [np.round((p * z + o) * S).astype(np.int32) for p in SHORE], WATER, cv2.LINE_AA, 4); return f

# ---------------------------------------------------------------- drawing one frame
def pt(p): return tuple(int(x) for x in np.clip(np.round(np.asarray(p) * S), -4e5, 4e5))
@functools.lru_cache(400)
def dot(style, r4):
    """A dot with its rim, drawn large and made small, with premultiplied colour."""
    _, col, al, rim, rw = DOT[style]; r, k = r4 / 4, 8; n = 2 * math.ceil(r + rw / 2 + 2) + 1; m = n * k // 2
    def disc(q): a = np.zeros((n * k, n * k), np.uint8); cv2.circle(a, (m, m), int(round(q * k)), 255, -1); return cv2.resize(a, (n, n), interpolation=cv2.INTER_AREA).astype(np.float32)[..., None] / 255
    o, i = disc(r + rw / 2), disc(r - rw / 2); rgb = np.float32(rim) * (o - i) * (al if style in ("pale", "grey") else 1) + np.float32(col) * i * al; return np.dstack([rgb, (o - i) * (al if style in ("pale", "grey") else 1) + i * al])

class Film:
    def __init__(s, v): s.v, s.im = v, {}
    def get(s, n):
        """A layer cut down to its ink, with premultiplied colour: (pixels, left, top)."""
        if n not in s.im:
            a = cv2.imdecode(np.fromfile(f"{LAYERS}/{n}.png", np.uint8), -1); a = a if a.shape[2] == 4 else np.dstack([a, np.full(a.shape[:2], 255, np.uint8)])      # photo cards have no transparency
            a = a.astype(np.float32); a[..., 3] /= 255; a[..., :3] *= a[..., 3:]; ys, xs = np.where(a[..., 3].max(1) > 0)[0], np.where(a[..., 3].max(0) > 0)[0]; s.im[n] = (a[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1].copy(), int(xs[0]), int(ys[0]))
        return s.im[n]
    def blend(s, f, a, x, y, al, bottom=H):
        if al <= .003: return
        ix, iy = math.floor(x), math.floor(y); fx, fy = x - ix, y - iy
        if fx > .02 or fy > .02: a = cv2.warpAffine(a, np.float32([[1, 0, fx], [0, 1, fy]]), (a.shape[1] + 1, a.shape[0] + 1))      # glide with the map instead of snapping to whole pixels
        h, w = a.shape[:2]; x0, y0, x1, y1 = max(0, ix), max(0, iy), min(W, ix + w), min(bottom, iy + h)
        if x1 <= x0 or y1 <= y0: return
        c = a[y0 - iy:y1 - iy, x0 - ix:x1 - ix]; r = f[y0:y1, x0:x1]; r[:] = np.clip(r * (1 - c[..., 3:] * al) + c[..., :3] * al + .5, 0, 255).astype(np.uint8)
    def page(s, f, n, al):
        if al > .003: a, x, y = s.get(n); s.blend(f, a, x, y, al)
    def layout(s, t):
        """Where everything on the map is at time t, in screen pixels. Names fade near the edge of the frame and under a photo."""
        v = s.v; pan = PANEL0 + (PANEL - PANEL0) * ease((t - r6(v.ts - .7)) / 1.1); c, w = v.camera(t); z = W / w; ctr = np.array([W / 2, pan / 2]); scr = lambda p: (p - c) * z + ctr; labels, cards = [], []
        for q in v.cards:
            a = min(ease((t - q["on"]) / .7), 1 - ease((t - q["off"] + .5) / .5))
            if a > 0: h, w_ = s.get(q["key"])[0].shape[:2]; k = .55 + .45 * a; p = scr(q["xy"]); m = p + (np.array([SIDE if q.get("side") == "left" else W - SIDE - w_, q.get("top", TOP)]) + (w_ / 2, h / 2) - p) * a; cards.append((q["key"], m[0] - w_ * k / 2, m[1] - h * k / 2, w_ * k, h * k, a, k))
        over = [q[1:6] for q in cards] + [(36, 540, 380, 270, fade(t, a, b, .6, .5)) for a, b in v.keytimes if a < t < b]
        for q in v.labels:
            al = fade(t, q["on"], q["off"], .45, .45)
            if al <= 0: continue
            p = scr(q["xy"]); h, w_ = s.get(q["key"])[0].shape[:2]; g = q.get("gap", 0) + 6; first = 22 if q.get("below") or "\n" in q["text"] else h / 2; dx, dy = q.get("nudge", [0, 0])
            x, y = {"right": (p[0] + g, p[1] - first), "left": (p[0] - g - w_, p[1] - first), "above": (p[0] - w_ / 2, p[1] - g - h), "below": (p[0] - w_ / 2, p[1] + g), "centre": (p[0] - w_ / 2, p[1] - h / 2)}[q.get("side", "right")]; x += dx; y += dy
            al *= min(1., max(0., (min(x, W - x - w_, y, pan - y - h) + 4) / 14))
            for cx, cy, cw, ch, a in over:
                if x < cx + cw + 8 and cx < x + w_ + 8 and y < cy + ch + 8 and cy < y + h + 8: al *= 1 - a
            if al > .003: labels.append((q, x, y, w_, h, al))
        return pan, c, z, scr, cards, labels
    def line(s, f, q, t, scr, z, pan):
        al = (1 - ease((t - q["off"] + .1) / .6)) * {"past": .55}.get(q["style"], 1)
        u = steady((t - q["t0"]) / max(.01, q["t1"] - q["t0"])) if q["t1"] > q["t0"] else 1.
        if al <= .005 or u <= 0 or t < q["t0"]: return f
        col, th = {"red": (RED, 9), "grey": ((132, 137, 140), 6), "past": (RED, 6), "rail": ((84, 88, 92), 5), "dark": ((26, 22, 20), 9)}[q["style"]]; cs = (255, 255, 255); rim = 11 if q["style"] == "dark" else 7; g = f[:pan].copy(); parts = q["route"].cut(0, u, 17 / z if z else 1)
        for p, dotted in parts:
            if not dotted: cv2.polylines(g, [np.round(scr(p) * S).astype(np.int32)], False, cs, th + rim, cv2.LINE_AA, 4)
            else: [cv2.circle(g, pt(x), int((th + rim - 1) / 2 * S), cs, -1, cv2.LINE_AA, 4) for x in scr(p)]
        g = cv2.addWeighted(g, .85, f[:pan], .15, 0) if rim == 7 else g
        for p, dotted in parts:
            if not dotted: cv2.polylines(g, [np.round(scr(p) * S).astype(np.int32)], False, col, th, cv2.LINE_AA, 4)
            else: [cv2.circle(g, pt(x), int(th / 2 * S), col, -1, cv2.LINE_AA, 4) for x in scr(p)]
        for d, x in q["route"].stops if q["style"] != "past" else []:      # stations
            if d <= u * q["route"].length + 1: cv2.circle(g, pt(scr(x)), int(7.5 * S), GREY, -1, cv2.LINE_AA, 4); cv2.circle(g, pt(scr(x)), int(4.6 * S), (255, 255, 255), -1, cv2.LINE_AA, 4)
        f[:pan] = g if al >= 1 else cv2.addWeighted(g, al, f[:pan], 1 - al, 0); return f
    def frame(s, t):
        v = s.v
        if t > v.end_map + .9: f = np.full((H, W, 3), 255, np.uint8); s.page(f, "credits", 1); return f
        pan, c, z, scr, cards, labels = s.layout(t); y = int(round(pan)); f = np.full((H, W, 3), 255, np.uint8); now = [(ease((t - a) / max(.01, b - a)), n) for a, b, n in v.base if t >= a]; u, top = now[-1]; low = now[-2][1] if len(now) > 1 else "plain"
        g = None; seq = [(low, 1. if top != "plain" else 1 - u)] if u < 1 else []; seq.append((top, u)); seq = [(n, a) for n, a in seq if n != "plain" and a > .003]
        for n, a in seq:
            m, k = old_map(n, c, z, y)
            if m is None: continue
            if g is None and a >= .997 and isinstance(k, int): g = m; continue
            g = plain_map(c, z, y) if g is None else g; k = k * a; g = cv2.addWeighted(m, k, g, 1 - k, 0) if isinstance(k, float) else (g * (1 - k) + m * k + .5).astype(np.uint8)
        f[:y] = plain_map(c, z, y) if g is None else g
        for m in v.marks:      # circles under everything else
            al = fade(t, m["on"], m["off"], .7, .5)
            if al > 0 and m["kind"] in ("ring", "area"):
                r = m["km"] * 1000 * z; p = scr(m["xy"]); g = f[:y].copy(); n = max(24, int(2 * math.pi * r / 13)); k = np.linspace(0, 2 * math.pi, 361)
                if m["kind"] == "area": cv2.circle(g, pt(p), int(r * S), RED, -1, cv2.LINE_AA, 4); g = cv2.addWeighted(g, .13, f[:y], .87, 0); cv2.circle(g, pt(p), int(r * S), (255, 255, 255), 7, cv2.LINE_AA, 4); cv2.circle(g, pt(p), int(r * S), RED, 3, cv2.LINE_AA, 4)
                else: [cv2.circle(g, pt(p + r * np.array([math.cos(a), math.sin(a)])), int(1.6 * S), GREY, -1, cv2.LINE_AA, 4) for a in np.linspace(0, 2 * math.pi, n, endpoint=False)]
                f[:y] = cv2.addWeighted(g, al, f[:y], 1 - al, 0)
        for q, x, y_, _, _, al in labels:
            if q.get("style", "").startswith(("area", "water")): s.blend(f, s.get(q["key"])[0], x, y_, al, y)
        oth = max([fade(t, a, b, 1.5, .5) for a, b in v.water] or [0])
        if oth > 0:
            for q in v.story.values():
                for o in q.get("others", []): s.spot(f, "grey", scr(px(o[1], o[2])), oth, 1, y)
        for q in v.lines: f = s.line(f, q, t, scr, z, y)
        for m in v.marks:
            if m["kind"] in DOT: s.spot(f, m["kind"], scr(m["xy"]), fade(t, m["on"], m["off"], .5, .5), 1, y)
        for n, st in v.dots(t).items():
            for style, al, k in st: s.spot(f, style, scr(v.story[n]["xy"]), al, k, y)
        for m in v.marks:
            al = fade(t, m["on"], m["off"], .5, .5); p = scr(m["xy"])
            if al <= 0: continue
            if m["kind"] == "house": g = f[:y].copy(); cv2.rectangle(g, pt(p - 15), pt(p + 15), (255, 255, 255), -1, cv2.LINE_AA, 4); cv2.rectangle(g, pt(p - 12), pt(p + 12), INK, -1, cv2.LINE_AA, 4); f[:y] = cv2.addWeighted(g, al, f[:y], 1 - al, 0)
            if m["kind"].startswith("arrow"):
                d = np.array({"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[m["kind"][6:]]); e = d[::-1]; g = f[:y].copy()
                for col, th in (((255, 255, 255), 12), (RED, 5)): cv2.polylines(g, [np.array([pt(p - d * 24), pt(p)]), np.array([pt(p - d * 11 + e * 9), pt(p), pt(p - d * 11 - e * 9)])], False, col, th, cv2.LINE_AA, 4)
                f[:y] = cv2.addWeighted(g, al, f[:y], 1 - al, 0)
        for q, x, y_, _, _, al in labels:
            if not q.get("style", "").startswith(("area", "water")): s.blend(f, s.get(q["key"])[0], x, y_, al, y)
        s.page(f, "key", max([fade(t, a, b, .6, .5) for a, b in v.keytimes] or [0]))
        for n, x, y_, _, _, a, k in cards: im = s.get(n)[0]; s.blend(f, im if k > .999 else cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), x, y_, a, y)
        f[y:] = 255; f[y:y + 2] = (209, 204, 200)
        if t < v.ts + .4:
            s.page(f, "title", fade(t, .4, r6(v.ts - .3), .5))
            if v.d.get("subtitle"): s.page(f, "sub", fade(t, .9, r6(v.ts - .3), .5))
        for i, q in enumerate(v.shots):
            if q["start"] - .1 < t < q["end"] + .1: s.page(f, f"cap{i}", fade(t, q["start"], q["end"])); s.page(f, f"note{i}", fade(t, q["start"], q["end"]))
        if t > v.end_map: g = np.full_like(f, 255); s.page(g, "credits", 1); u = ease((t - v.end_map) / .8); f = cv2.addWeighted(g, u, f, 1 - u, 0)
        return f
    def spot(s, f, style, p, al, k, bottom):
        if al <= .003 or not (-40 < p[0] < W + 40 and -40 < p[1] < bottom + 40): return
        a = dot(style, int(round(DOT[style][0] * k * 4))); n = a.shape[0]; s.blend(f, a, p[0] - n / 2, p[1] - n / 2, al, bottom)

# ---------------------------------------------------------------- checks
def check(v):
    """Go through the whole film, five times a second, for names that run into each other, are hidden or are too short to read."""
    film, found, shown = Film(v), {}, {}; word = lambda q: q["text"].replace("\n", " "); note = lambda a, b, t: found.setdefault((a, b), []).append(t)
    for i in range(int(v.end_map * 5)):
        t = i / 5; pan, c, z, scr, cards, labels = film.layout(t); vis = [(q, x + 9, y + 9, x + w - 9, y + h - 9) for q, x, y, w, h, al in labels if al > .35]
        for q, *_, al in labels: shown[q["key"]] = shown.get(q["key"], 0) + .2 * (al > .8)
        spots = [(v.story[n]["place"], scr(v.story[n]["xy"]), 11) for n, st in v.dots(t).items() if st and max(a for _, a, _ in st) > .5 and st[-1][0] != "pale"]
        for j, a in enumerate(vis):
            for b in vis[j + 1:]:
                if a[1] < b[3] and b[1] < a[3] and a[2] < b[4] and b[2] < a[4]: note(word(a[0]), "the name " + word(b[0]), t)
            for n, p, r in spots:
                if math.hypot(p[0] - min(max(p[0], a[1]), a[3]), p[1] - min(max(p[1], a[2]), a[4])) < r - 4: note(word(a[0]), "the dot of " + n, t)
    say = [f"{a} touches {b} for {len(ts) / 5:.1f} s, from {int(ts[0] // 60)}:{ts[0] % 60:04.1f}." for (a, b), ts in found.items() if len(ts) > 3]
    for q in v.labels:
        if shown.get(q["key"], 0) < .9: say.append(f"The name {word(q)} ({int(q['on'] // 60)}:{q['on'] % 60:04.1f}) is hardly readable: it is hidden, outside the view or shown for under a second.")
    return say
def preview(v, at=(.55, .96)):
    """Two frames of every shot: in the middle and at the end."""
    film = Film(v); w, h, cols = 640, 360, 4; out = []
    for i, s in enumerate(v.shots):
        for a in at:
            t = min(s["start"] + a * s["seconds"], s["end"] - .5); f = cv2.resize(film.frame(t), (w, h), interpolation=cv2.INTER_AREA); f[:, -3:] = f[-3:] = 120; tag = f"{i + 1}. {s['id']}  {int(t // 60)}:{t % 60:04.1f}"
            cv2.rectangle(f, (w - 16 - 10 * len(tag), h - 24), (w - 3, h - 3), (60, 60, 60), -1); cv2.putText(f, tag.encode("ascii", "replace").decode(), (w - 10 - 10 * len(tag), h - 9), cv2.FONT_HERSHEY_SIMPLEX, .5, (255, 255, 255), 1, cv2.LINE_AA); out.append(f)
    out += [np.full((h, w, 3), 255, np.uint8)] * (-len(out) % cols); save(OUT + f"/preview{SUFFIX}.jpg", np.vstack([np.hstack(out[i:i + cols]) for i in range(0, len(out), cols)])); print(f"two frames of every shot: output/preview{SUFFIX}.jpg")
def save(path, im): cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tofile(path)

# ---------------------------------------------------------------- output
PARTS = 8; WORKERS = int(os.environ.get("WORKERS", max(1, min(4, os.cpu_count() or 2))))
def mp4_part(i):
    cv2.setNumThreads(1); v = Video(); [l.update(key=f"label{j}") for j, l in enumerate(v.labels)]; film = Film(v); n = round(v.end * FPS); lo, hi = n * i // PARTS, n * (i + 1) // PARTS
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-an", "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int+full_chroma_inp", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                          "-c:v", "libx264", "-preset", "faster", "-crf", "22", "-pix_fmt", "yuv420p", "-threads", "1", f"{WORK}/part{i}.mp4"], stdin=subprocess.PIPE)
    for k in range(lo, hi): p.stdin.write(film.frame(k / FPS).tobytes())
    p.stdin.close(); return p.wait()
def webm_part(i): return subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", f"{WORK}/part{i}.mp4", "-an", "-c:v", "libvpx-vp9", "-crf", "31", "-b:v", "0", "-row-mt", "1", "-tile-columns", "2", "-cpu-used", "4", "-threads", "2", f"{WORK}/part{i}.webm"]).returncode
def render(v, ext):
    t0 = time.time(); print(f"making the {ext.upper()} ({v.end:.0f} seconds of video), which takes several minutes ...", flush=True)
    fresh = multiprocessing.get_context("spawn")           # Linux would copy this process instead, and OpenCV can then freeze
    with ProcessPoolExecutor(WORKERS, mp_context=fresh) as ex: codes = list(ex.map(mp4_part if ext == "mp4" else webm_part, range(PARTS)))
    if any(codes): raise SystemExit(f"ffmpeg failed: {codes}")
    open(f"{WORK}/list_{ext}.txt", "w").writelines(f"file 'part{i}.{ext}'\n" for i in range(PARTS)); name = f"{v.d['file_name']}{SUFFIX}.{ext}"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", f"{WORK}/list_{ext}.txt", "-c", "copy"] + (["-movflags", "+faststart"] if ext == "mp4" else []) + [f"{OUT}/{name}"], check=True); print(f"output/{name} is ready ({(time.time() - t0) / 60:.1f} minutes)", flush=True)
def credits(v):
    """A text file with every source, picture and place, for the description page on Commons."""
    c = v.d["closing"]; o = [plain(tr(v.d["title"])), "", f"{tr('Licence of the video')}: {c['licence']}", "", tr("MAPS"), plain(tr(c["map"])), "", tr("PICTURES (cropped and resized)")]
    o += list(dict.fromkeys(f"[[:File:{q.get('commons', q['file'])}]]\n  {plain(tr(q['credit']))}" for q in v.cards)) + ["", tr("SOURCES")] + [plain(tr(s)) for s in c["sources"]] + ["", tr("PLACES")]
    o += [f"{s['n']:>2} {s['title']:<32} {s['year']:<8} {s['place']:<30} {s['lat']:>8.4f} {s['lon']:>8.4f}" for s in v.story.values()]
    open(f"{OUT}/{v.d['file_name']}{SUFFIX}_credits.txt", "w", encoding="utf8").write("\n".join(o) + "\n"); print(f"output/{v.d['file_name']}{SUFFIX}_credits.txt is ready")

def main(*args):
    args = [a for a in args if a != LANG] if LANG else list(args); what, rest = args[0] if args else "all", args[1:]
    if rest and what != "still": raise SystemExit(f"\nThere is no translation_{rest[0]}.toml.\n")
    if what not in ("all", "preview", "still", "mp4", "webm", "check"): raise SystemExit(__doc__)
    os.makedirs(WORK, exist_ok=True); sys.stdout.reconfigure(errors="replace"); v = Video()
    if what in ("all", "mp4", "webm") and not shutil.which("ffmpeg"): raise SystemExit("\nffmpeg is needed to make the video. See README.md.\n")
    if what == "webm": return render(v, "webm")
    levels(); print(f"{len(v.shots)} shots, {len(v.story)} stories, {len(v.cards)} pictures, {int(v.end // 60)}:{round(v.end % 60):02d} long"); say = untranslated(v) + layers(v)
    if what == "still":
        for a in rest: save(f"{OUT}/still{SUFFIX}_{a}.jpg", Film(v).frame(float(a)))
        return
    say += check(v)
    if say: print("\nWorth a look (the video is made anyway):\n  - " + "\n  - ".join(say) + "\n")
    if what == "preview": preview(v)
    if what in ("all", "mp4"): render(v, "mp4")
    if what == "all": render(v, "webm"); credits(v)
if __name__ == "__main__": main(*sys.argv[1:])
