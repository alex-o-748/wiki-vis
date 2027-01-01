"""Builds the video described in video.toml.

    python make_video.py preview         a picture with one frame of every shot (output/preview.jpg)
    python make_video.py                 everything: checks, MP4, WebM and the credits file
    python make_video.py still 12.5 40   single frames, at these seconds
    python make_video.py mp4             only the MP4 (the WebM is then made from it with "webm")
    python make_video.py webm
    python make_video.py preview ru      any of these in another language: here Russian, from translation_ru.toml

You should not need to change this file. The places, their order and sizes, the captions and the photos are in video.toml.
"""
import base64, functools, glob, hashlib, html, json, math, multiprocessing, os, re, shutil, subprocess, sys, time, tomllib, urllib.parse, urllib.request
from concurrent.futures import ProcessPoolExecutor
import cv2, numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); OUT = HERE + "/output"
LANG = next((a for a in sys.argv[1:] if re.fullmatch("[a-z-]+", a) and os.path.exists(f"{HERE}/translation_{a}.toml")), ""); SUFFIX = "_" + LANG if LANG else ""      # the language, and the end of every file name made in it
WORK = OUT + "/work" + SUFFIX; LAYERS = WORK + "/layers"      # everything in output/work can be deleted
W, H, FPS, PANEL, PANEL0 = 1920, 1080, 30, 830, 700            # the white caption strip starts at PANEL (PANEL0 under the title)
RED, GREY = (36, 36, 179), (93, 89, 84)                        # BGR
RADIUS = {"long": 82, "medium": 42, "short": 17}; NAME = {"long": 42, "medium": 36, "short": 30}; GROW = {"long": 3.2, "medium": .9, "short": .45}
SIDE = {"left": "l", "right": "r", "above": "t", "below": "b"}
LIST_X, LIST_Y, LIST_W, LIST_H, LIST_SPEED = 1010, 36, 850, 752, 7      # the scrolling list: position, size, pixels per frame

def stop(text): raise SystemExit("\nPlease check video.toml: " + text + "\n")
def ease(x): x = min(1., max(0., x)); return x * x * x * (x * (6 * x - 15) + 10)
def fade(t, a, z, i=.4, o=.3): return max(0., min(ease((t - a) / i), 1 - ease((t - z + o) / o)))
def markup(s): return re.sub(r"\*([^*]+)\*", r"<i>\1</i>", html.escape(s, quote=False))      # *words* become italic
def plain(s): return s.replace("*", "")
def r6(x): return round(x, 6)

# ---------------------------------------------------------------- map: Mercator, 100 units to a degree of longitude
J = json.load(open(HERE + "/map/tiles/tiles.json")); R, W0, N0, TILE, SIZES = J["R"] / 100, J["W0"], J["N0"], J["tile"], J["sizes"]
def merc(la): return math.degrees(math.log(math.tan(math.pi / 4 + math.radians(la) / 2)))
def px(lat, lon): return np.array([(lon - W0) * 100, (merc(N0) - merc(lat)) * 100])
MAPW, MAPH = J["W"] / R, J["H"] / R
WHOLE, WHOLE_W = np.array([2655., 1464.]), 5226                # the view of the whole map: centre and width

# ---------------------------------------------------------------- reading video.toml
KEYS = {"the top of the file": ("title subtitle file_name books title_seconds closing_seconds shot closing", "title file_name title_seconds closing_seconds shot closing"),
        "a shot": ("id book seconds caption source places photo regions marks list view names", "seconds caption source"),
        "a place": ("name below lat lon size passage coordinates", "name lat lon size"), "a photo": ("file commons caption credit crop place", "file caption credit"),
        "a region": ("name lat lon large", "name lat lon"), "a mark": ("name lat lon coordinates", "name lat lon"), "[closing]": ("sources map licence", "sources map licence")}
def keys(what, d, where=""):
    known, need = (k.split() for k in KEYS[what])
    for k in d:
        if k not in known: stop(f"{what}{where} has a line “{k}” that the script does not know. It knows: {', '.join(known)}.")
    for k in need:
        if k not in d: stop(f"{what}{where} needs a line “{k}”.")
def read(name):
    try: return tomllib.load(open(f"{HERE}/{name}", "rb"))
    except tomllib.TOMLDecodeError as e: raise SystemExit(f"\n{name} cannot be read: {e}.\nUsually a quote mark, a comma or a bracket is missing on that line or the one before.\n")

OWN = ["Book", "Length of account", "long", "medium", "short", "Sources", "Map and images", "All from Wikimedia Commons.", "Licence of the video", "MAP", "PHOTOS AND PICTURES (cropped and resized)", "SOURCES", "PLACES, in the order of the video"]      # words that are not in video.toml
TRANSLATION = read(f"translation_{LANG}.toml") if LANG else {}
def same(s): return s.translate(str.maketrans("’‘“”", "''\"\""))      # curly and straight quotes count as the same
WORDS = {same(k): x for k, x in TRANSLATION.get("text", {}).items()}
def moved(what, name, usual): return TRANSLATION.get(what, {}).get(name, usual)      # names that need another position in this language
def tr(s): return WORDS.get(same(s), s).replace(" — ", "\u00a0— ")                              # everything a viewer reads goes through here; names are translated only when they are drawn
def untranslated(d):
    """Texts without a translation (they are shown in English), and translations of texts that are no longer there."""
    if not LANG: return []
    c = d["closing"]; used = OWN + [d["title"], d.get("subtitle", ""), *c["sources"], c["map"]] + [s[k] for s in d["shot"] for k in ("caption", "source")]
    used += [q[k] for s in d["shot"] for what in ("places", "photo", "regions", "marks") for q in s.get(what, []) for k in ("name", "below", "caption", "credit") if k in q]
    f = f"translation_{LANG}.toml"; return [f"{f} has no line for “{x}”, so it is shown in English." for x in dict.fromkeys(used) if x and same(x) not in WORDS] + [f"{f} has a line that nothing uses any more: “{x}”." for x in WORDS if x not in map(same, used)]

class Video:
    """Everything in video.toml with its time on the clock. Shots that were not changed keep the positions in fine_tuning.toml."""
    def __init__(v):
        v.d = d = read("video.toml"); tune = read("fine_tuning.toml") if os.path.exists(HERE + "/fine_tuning.toml") else {}
        keys("the top of the file", d); keys("[closing]", d["closing"]); v.books = d.get("books", []); v.shots = d["shot"]; v.ts = ts = d["title_seconds"]; t = ts; seen = set()
        for i, s in enumerate(v.shots):
            s.setdefault("id", f"shot-{i + 1}"); at = f" “{s['id']}”"; keys("a shot", s, at)
            if s["id"] in seen: stop(f"two shots have the id{at}.")
            seen.add(s["id"]); s["start"] = t; t = s["end"] = r6(t + s["seconds"])
            for k, what in (("places", "a place"), ("photo", "a photo"), ("regions", "a region"), ("marks", "a mark")):
                for q in s.setdefault(k, []):
                    keys(what, q, f" in the shot{at}")
                    if "lat" in q and not (lambda p: 0 < p[0] < MAPW and 0 < p[1] < MAPH)(px(q["lat"], q["lon"])): stop(f"{q['name']} in the shot{at} is outside the map. Are lat and lon the right way round?")
            for p in s["places"]:
                if p["size"] not in RADIUS: stop(f"the size of {p['name']} is “{p['size']}”. It can be long, medium or short.")
            if len(s["photo"]) > 2: stop(f"the shot{at} has {len(s['photo'])} photos. There is room for two.")
            if s.get("book") and s["book"] not in v.books: stop(f"the shot{at} is in book “{s['book']}”, which is not in the list of books at the top.")
            if s.get("view", "whole map") != "whole map": stop(f"the view of the shot{at} can only be “whole map”.")
        v.end_map = t; v.end = r6(t + d["closing_seconds"]); v.index = {s["id"]: i for i, s in enumerate(v.shots)}
        whole = [i for i, s in enumerate(v.shots) if s.get("view")]; v.whole = [] if not whole or whole[-1] != len(v.shots) - 1 else [i for i in whole if all(j in whole for j in range(i, len(v.shots)))]
        v.wide = r6(v.shots[v.whole[0]]["start"] - .4) if v.whole else 1e9; v.legend = v.shots[v.whole[-1]]["start"] if len(v.whole) > 1 else r6((v.wide + v.end_map) / 2) if v.whole else 1e9
        v.hand = {}; v.notes = []
        for i, s in enumerate(v.shots):
            q = tune.get(s["id"]); s["follows"] = bool(q) and q["follows"] == (v.shots[i - 1]["id"] if i else "")
            v.hand[s["id"]] = q if q and q["made_for"] == [p["name"] for p in s["places"]] and (s["places"] or s["follows"]) else None
            if not v.hand[s["id"]]: v.notes.append(s["id"])
        for _ in range(len(v.shots)):                          # a place that was moved out of a hand-made view: let the script find the view
            v.build(); lost = [s["id"] for s in v.shots if v.hand[s["id"]] and any(not v.visible(k) for k in s["keys"])]
            if not lost: break
            for k in lost: v.hand[k] = None; v.notes.append(k)
        v.sides()

    def through(v, i, name=None):
        """The end of the shot, or of a later one. Shots without places of their own keep the names of the shot before."""
        if name in v.index and v.index[name] >= i: return v.shots[v.index[name]]["end"]
        while i + 1 < len(v.shots) and not v.shots[i + 1]["places"] and not v.shots[i + 1].get("list") and not v.shots[i + 1].get("view"): i += 1
        return v.shots[i]["end"]

    def build(v):
        v.places, v.order, v.cards, v.regions, v.marks, v.lists, cam = {}, [], [], [], [], [], [(0, WHOLE, WHOLE_W, ""), (r6(v.ts - .7), WHOLE + (6, -6), WHOLE_W - 120, "")]
        for i, s in enumerate(v.shots):
            a, z, sec, q = s["start"], s["end"], s["seconds"], v.hand[s["id"]]; f = sec / q["seconds"] if q else 1; on = lambda x: r6(a + x * f); n = len(s["places"]); s["keys"] = []
            own = v.through(i, q.get("names_stay_through", s["id"])) if q else v.through(i); first = a + min(1.6, .28 * sec); step = min(.9, (z - 1.4 - first) / max(1, n - 1))
            if n > 1 and step < .25: stop(f"the shot “{s['id']}” has {n} places in {sec} seconds. Give it at least {math.ceil(3 + n * .4)} seconds.")
            for j, p in enumerate(s["places"]):
                k = f"p{len(v.order):03d}"; name = p["name"]; before = v.places[v.order[-1]] if v.order else None; tuned = q and (j or s["follows"]); xy = px(p["lat"], p["lon"])
                e = dict(p, key=k, shot=i, xy=xy, t=on(q["line_reaches"][j]) if q else r6(first + step * j), until=r6(own + (q["names_leave"][j] if q else .2)), side=SIDE.get(moved("name_side", name, q["name_side"][j] if q else None)),
                         nudge=moved("name_nudge", name, (q or {}).get("name_nudge", {}).get(name, (0, 0))), grow=(q or {}).get("circle_grows", {}).get(name, GROW[p["size"]]) if p["size"] != "short" else GROW["short"])
                far = float(np.hypot(*(xy - before["xy"]))) if before else 0
                e["leg"] = (q.get("long_legs", {}).get(name) if tuned else min(2.4, 1.1 + far / 1200) if far > 350 else None); e["line"] = on(q["line_arrives_early"]) if tuned and "line_arrives_early" in q else e["t"]
                lf = (q or {}).get("line_fades"); e["line_fades"] = (r6(v.shots[v.index[lf["through"]]]["end"] + lf["offset"]), lf["seconds"]) if lf and v.index.get(lf["through"], -1) >= i else (e["until"], 2.)
                v.places[k] = e; v.order.append(k); s["keys"].append(k)
            if s.get("view"):
                if i in v.whole[:1]: cam.append((r6(a + min(3.6, sec * .6)), WHOLE, WHOLE_W, s["id"]))
            elif q and q.get("camera"): cam += [(on(c[0]), np.array(c[1:3], float), c[3], s["id"]) for c in q["camera"]]
            elif n: c, w = v.view(s); cam += [(r6(a + min(1.5, .25 * sec)), c, w, s["id"]), (r6(z - .7), c, w * .985, s["id"])]
            elif not q: cam.append((r6(z - .7), cam[-1][1], cam[-1][2] * .985, s["id"]))
            hp = (q or {}).get("photo", []); hp = hp if len(hp) == len(s["photo"]) else [None] * len(s["photo"])
            for j, (p, h) in enumerate(zip(s["photo"], hp)):
                at = v.find(p.get("place"), i) or (s["keys"][0] if s["keys"] else v.order[-1] if v.order else stop(f"the photo in “{s['id']}” comes before the first place."))
                t0 = on(h["appears"]) if h else max(r6(a + .25 * sec), r6(v.places[at]["t"] + .3) if v.places[at]["shot"] == i else 0); t1 = r6(v.through(i, h.get("stays_through", s["id"])) + h["leaves"]) if h else z
                v.cards.append(dict(p, key=f"card_{len(v.cards)}", at=at, on=t0, off=max(t1, t0 + 1.5), shot=i, pos=h["position"] if h else None, width=h["width"] if h else None, slot=j, slots=len(s["photo"])))
            for kind, dest in (("regions", v.regions), ("marks", v.marks)):
                h = (q or {}).get(kind, []); h = h if len(h) == len(s[kind]) else None
                for j, r in enumerate(s[kind]): dest.append(dict(r, xy=px(r["lat"], r["lon"]), on=on(h[j][0]) if h else r6(a + min(1.2, .2 * sec)), off=r6((v.through(i, q.get(kind + "_stay_through", s["id"])) if h else z) + (h[j][1] if h else 0)), key=f"{kind[:-1]}{len(dest)}"))
            if s.get("list"): v.lists.append((s["list"], r6(a + .5), r6(z + .1)))
        v.cam = []
        for k, c in enumerate(cam):                            # never drift for long between two views: wait, then go
            if v.cam and c[0] - v.cam[-1][0] > 4.2 and c[3] != v.cam[-1][3] and np.hypot(*(c[1] - v.cam[-1][1])) > .1 * c[2]: v.cam.append((r6(c[0] - 2.6), v.cam[-1][1], v.cam[-1][2] * .985, v.cam[-1][3]))
            if not v.cam or c[0] > v.cam[-1][0]: v.cam.append(c)
        v.cam.append((v.end, v.cam[-1][1], v.cam[-1][2] - 20, "")); e = v.shots[v.whole[0]] if v.whole else {}; v.last = {}
        for name in e.get("names", []):
            k = v.find(name); q = v.hand.get(e["id"]) or {}
            if not k: stop(f"“{name}” is in the names of the shot “{e['id']}”, but no shot has a place with that name.")
            v.last[k] = [SIDE.get(moved("end_name_side", name, q.get("end_name_side", {}).get(name))), moved("end_name_nudge", name, q.get("end_name_nudge", {}).get(name, (0, 0)))]

    def find(v, name, shot=None):
        """The place with this name: the latest one up to this shot, or the first one of all."""
        m = [k for k in v.order if v.places[k]["name"] == name]; return ([k for k in m if shot is not None and v.places[k]["shot"] <= shot][-1:] or m[:1] or [None])[0]
    def view(v, s):
        """A view that holds all places of a shot, with room for the names and for photos on the right."""
        xy = np.array([v.places[k]["xy"] for k in s["keys"]]); lo, hi = xy.min(0), xy.max(0); x0, x1, y0, y1 = 190, 1080 if s["photo"] else 1730, 130, PANEL - 130
        z = min((x1 - x0) / max(1, hi[0] - lo[0]), (y1 - y0) / max(1, hi[1] - lo[1]), W / 600); z = max(z, W / WHOLE_W); return (lo + hi) / 2 + (np.array([W / 2, PANEL / 2]) - ((x0 + x1) / 2, (y0 + y1) / 2)) / z, W / z
    def camera(v, t):
        for (t0, c0, w0, _), (t1, c1, w1, _) in zip(v.cam, v.cam[1:]):
            if t <= t1: c, w = zoompath(c0, w0, c1, w1, ease((t - t0) / (t1 - t0))); break
        else: c, w = v.cam[-1][1], v.cam[-1][2]
        h = w * PANEL / W; return np.array([min(max(c[0], w / 2), MAPW - w / 2), min(max(c[1], h / 2), MAPH - h / 2)]), w       # never look past the edge of the map
    def screen(v, xy, t, pan=PANEL): c, w = v.camera(t); return (xy - c) * W / w + (W / 2, pan / 2)
    def settled(v, k): p = v.places[k]; return min(p["t"] + 1, v.shots[p["shot"]]["end"] - .6)
    def visible(v, k): x, y = v.screen(v.places[k]["xy"], v.settled(k)); return 5 < x < W - 5 and 5 < y < PANEL - 5

    def sides(v):
        """Put each name on the side of its circle where it is clear of other names, circles and photos."""
        def box(k, x, y, r, side):
            p = v.places[k]; f = NAME[p["size"]]; w, h = .58 * f * max(len(tr(p["name"])), .8 * len(tr(p.get("below", "")))) + 8, f * (1.12 + .9 * ("below" in p))
            bx, by = {"r": (x + r + 9, y - h / 2), "l": (x - r - 9 - w, y - h / 2), "t": (x - w / 2, y - r - 7 - h), "b": (x - w / 2, y + r + 7)}[side]; return bx, by, w, h
        def choose(todo, circles, blocks):
            for k, (x, y), r, set_ in todo:
                best = None
                for side in "rltb":
                    bx, by, w, h = box(k, x, y, r, side)
                    cost = sum(max(0, min(bx + w, q[2]) - max(bx, q[0])) * max(0, min(by + h, q[3]) - max(by, q[1])) for q in blocks + [(cx - cr, cy - cr, cx + cr, cy + cr) for c, cx, cy, cr in circles if c != k])
                    cost += 1e3 * (max(0, 12 - bx) + max(0, bx + w - W + 12) + max(0, 12 - by) + max(0, by + h - PANEL + 12)) + "rltb".index(side)
                    if best is None or cost < best[0]: best = (cost, side, (bx, by, bx + w, by + h))
                set_(best[1]); blocks.append(best[2])
        corners = lambda k, xy, r, side: (lambda b: (b[0], b[1], b[0] + b[2], b[1] + b[3]))(box(k, *xy, r, side))
        for i, s in enumerate(v.shots):
            todo = [k for k in s["keys"] if not v.places[k]["side"]]
            if todo:
                t = s["end"] - .7; z = W / v.camera(t)[1]; at = {k: v.screen(v.places[k]["xy"], t) for k in v.order if v.places[k]["shot"] <= i}; rad = {k: radius(v.places[k]["size"], z) for k in at}
                up = [corners(k, at[k] + v.places[k]["nudge"], rad[k], v.places[k]["side"]) for k in at if v.places[k]["shot"] < i and v.places[k]["until"] > s["start"] + 1]      # names still on screen from the shots before
                choose([(k, at[k], rad[k], lambda x, k=k: v.places[k].update(side=x)) for k in todo], [(k, *at[k], rad[k]) for k in at], up + ([(1240, 30, W, PANEL)] if s["photo"] else []))
        todo = [k for k in v.last if not v.last[k][0]]
        if todo:
            t = v.end_map; z = W / v.camera(t)[1]; at = {k: v.screen(v.places[k]["xy"], t) for k in v.order}; rad = {k: radius(v.places[k]["size"], z) for k in at}
            choose([(k, at[k], rad[k], lambda x, k=k: v.last[k].__setitem__(0, x)) for k in todo], [(k, *at[k], rad[k]) for k in at], [corners(k, at[k] + nud, rad[k], side) for k, (side, nud) in v.last.items() if side])

def zoompath(c0, w0, c1, w1, s, rho=1.25):
    """Smooth zoom-and-pan between two views (van Wijk and Nuij, 2003)."""
    d = c1 - c0; u1 = float(np.hypot(*d))
    if u1 < 1e-3: return c0 + d * s, w0 * (w1 / w0) ** s
    b0 = (w1**2 - w0**2 + rho**4 * u1**2) / (2 * w0 * rho**2 * u1); b1 = (w1**2 - w0**2 - rho**4 * u1**2) / (2 * w1 * rho**2 * u1)
    r0, r1 = math.log(-b0 + math.sqrt(b0 * b0 + 1)), math.log(-b1 + math.sqrt(b1 * b1 + 1)); q = (r1 - r0) / rho; z = s * q
    return c0 + d * (w0 / rho**2 * (math.cosh(r0) * math.tanh(rho * z + r0) - math.sinh(r0)) / u1), w0 * math.cosh(r0) / math.cosh(rho * z + r0)
def radius(size, z): return RADIUS[size] * min(1., z / 2.) ** .5            # constant up close, smaller when the view is wide
def DOT(z): return 5 if z > 1 else 3.2

# ---------------------------------------------------------------- text and photo layers
CSS = """*{margin:0;padding:0;box-sizing:border-box}
html,body{width:1920px;height:1080px;background:transparent;color:#202122;overflow:hidden}
body{font-family:Arimo,Arial,sans-serif}
.abs{position:absolute}
.say{position:absolute;left:120px;top:814px;width:1680px;font-size:52px;line-height:1.3;text-wrap:balance;text-align:left}
.src{position:absolute;left:120px;bottom:40px;font-size:30px;color:#54595d}
.h{font-family:'Libertinus Serif',serif;border-bottom:2px solid #a2a9b1;line-height:1.15}
"""
def font_css():
    """Embed the bundled fonts, so nothing has to be installed."""
    return "".join(f"@font-face{{font-family:'{fam}';font-style:{style};font-weight:{w};src:url(data:font/ttf;base64,{base64.b64encode(open(f'{HERE}/fonts/{f}.ttf', 'rb').read()).decode()})}}\n"
                   for fam, f, style, w in (("Libertinus Serif", "LibertinusSerif-Regular", "normal", "400"), ("Libertinus Serif", "LibertinusSerif-Italic", "italic", "400"), ("Arimo", "Arimo", "normal", "400 700"), ("Arimo", "Arimo-Italic", "italic", "400 700")))
def photo(name, commons=None):
    """A photo from the photos folder. If it is not there yet, it is fetched from Wikimedia Commons."""
    path = f"{HERE}/photos/{name}"
    if not os.path.exists(path):
        url = "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote((commons or name).replace(" ", "_")) + "?width=1600"; print("fetching from Commons:", name)
        try: data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "procopius-map-video/1.0 (video build script)"}), timeout=60).read()
        except Exception as e: stop(f"the photo “{name}” is not in the photos folder and could not be fetched from Wikimedia Commons ({e}). Is the file name exactly as on Commons?")
        if cv2.imdecode(np.frombuffer(data, np.uint8), 1) is None: stop(f"“{name}” is not a picture that can be used.")
        open(path, "wb").write(data)
    im = cv2.imdecode(np.fromfile(path, np.uint8), 1); return im if im is not None else stop(f"the photo “{name}” cannot be read.")
def closing(d, v):
    cap = lambda s: '<p style="margin-bottom:10px">' + s + "</p>"
    return ('<div class="abs" id="fit" style="left:120px;top:54px;width:1680px;font-size:28px;line-height:1.36">\n <div class="h" style="font-size:54px;padding-bottom:6px;margin-bottom:18px">' + tr("Sources") + '</div>\n ' + "\n ".join(cap(markup(tr(s))) for s in d["closing"]["sources"])
            + '\n <div class="h" style="font-size:54px;padding-bottom:6px;margin:30px 0 18px">' + tr("Map and images") + '</div>\n ' + cap(markup(tr(d["closing"]["map"]))) + "\n " + cap(". ".join(markup(tr(c["credit"]).rstrip(".")) for c in v.cards) + ".") + "\n <p>" + tr("All from Wikimedia Commons.") + "</p></div>")
def list_columns(name, t0, t1):
    own = name.replace(".txt", SUFFIX + ".txt"); name = own if os.path.exists(f"{HERE}/{own}") else name; rows, head = [], ""      # list_of_forts_ru.txt, if there is one
    for l in open(f"{HERE}/{name}", encoding="utf8").read().splitlines():
        if l.startswith("=="): head = l.strip("= "); rows.append((head, None))
        elif l.strip() and l[0] != "#": rows.append((head, l.strip()))
    third = math.ceil(len(rows) / 3); need = math.ceil((LIST_H + LIST_SPEED * FPS * (t1 - t0)) / 37) + 2; cols = []
    style = "box-sizing:border-box;height:74px;padding-top:28px;margin-right:18px;font-size:27px;line-height:40px;font-weight:700;color:#202122;border-bottom:2px solid #a2a9b1"      # a heading takes two rows, so the columns stay level
    for c in range(3):
        part_ = rows[c * third:(c + 1) * third][:need]
        if part_ and part_[0][1]: part_ = [(part_[0][0], None)] + part_
        cols.append("".join(f'<div class="row" style="white-space:nowrap;{style if n is None else "height:37px;font-size:27px"}">{html.escape(h if n is None else n, quote=False)}</div>' for h, n in part_))
    return f'<div style="display:flex;width:{LIST_W - 60}px;line-height:37px">' + "".join(f'<div style="flex:0 0 {w}px;overflow:hidden">{c}</div>' for c, w in zip(cols, (222, 275, 293) if LANG else (200, 275, 315))) + "</div>"

def layers(v):
    from playwright.sync_api import sync_playwright
    os.makedirs(LAYERS, exist_ok=True); halo = "text-shadow:" + ",".join(f"{x}px {y}px 3px #fff" for x in (-2, 0, 2) for y in (-2, 0, 2)) + ";"; d = v.d; esc = lambda s: html.escape(s, quote=False)
    full = {"title": f'<div class="abs h" id="fit" style="left:120px;top:734px;width:1680px;font-size:112px;padding-bottom:14px;white-space:nowrap">{markup(tr(d["title"]))}</div>',
            "sub": f'<div class="abs" style="left:120px;top:912px;font-size:46px;color:#54595d">{markup(tr(d.get("subtitle", "")))}&nbsp;</div>' if d.get("subtitle") else "", "credits": closing(d, v)}
    for i, s in enumerate(v.shots):
        note = markup(tr(s["source"])); full[f"cap{i}"] = f'<div class="say" style="top:{PANEL + 22}px;font-size:50px">{markup(tr(s["caption"]))}</div>'; full[f"note{i}"] = f'<div class="src" style="bottom:30px;font-size:{30 if len(note) < 90 else 26}px">{note}</div>'
    for n in v.books:
        full[f"book{n}"] = '<div class="abs" style="right:120px;bottom:28px;font-size:30px;color:#72777d;white-space:nowrap">' + tr("Book") + "".join(f'<span style="display:inline-block;min-width:46px;text-align:center;{"color:#202122;font-weight:700;border-bottom:3px solid #b32424" if r == n else ""}">{r}</span>' for r in v.books) + '</div>'
    z = W / WHOLE_W; rl, rm, rs = (radius(k, z) for k in ("long", "medium", "short")); more = lambda k: max(0, 17 * len(tr(k)) - dict(long=62, medium=98, short=65)[k]) if k in WORDS else 0      # extra room for words wider than the English
    x1, yc = rl + 4, rl + 4; x2 = rl * 2 + 122 + rm + more("long"); x3 = x2 + rm + 160 + rs + more("medium")
    circ = lambda x, r: f'<circle cx="{x}" cy="{yc}" r="{r}" fill="#b32424" fill-opacity=".34" stroke="#b32424" stroke-width="3"/><circle cx="{x}" cy="{yc}" r="{DOT(z)}" fill="#b32424"/>'
    lab = lambda x, r, s: f'<text x="{x + r + 12}" y="{yc + 10}" font-size="29" fill="#202122">{s}</text>'
    full["legend"] = (f'<div style="position:absolute;left:64px;bottom:{H - PANEL + 32}px;padding:16px 26px 16px 24px;background:rgba(255,255,255,.9);border:2px solid #a2a9b1;font-size:29px"><div style="margin-bottom:10px">{tr("Length of account")}</div>'
                      f'<svg width="{x3 + rs + 88 + more("short")}" height="{2 * rl + 8}" style="display:block;font-family:inherit">{circ(x1, rl)}{lab(x1, rl, tr("long"))}{circ(x2, rm)}{lab(x2, rm, tr("medium"))}{circ(x3, rs)}{lab(x3, rs, tr("short"))}</svg></div>')
    text = lambda p: esc(tr(p["name"])) + (f"<br><span style='font-weight:400;font-size:.8em'>{esc(tr(p['below']))}</span>" if "below" in p else "")
    name = lambda p, align: f'<div style="font-size:{NAME[p["size"]]}px;font-weight:700;line-height:1.12;white-space:nowrap;text-align:{align};{halo}">{text(p)}</div>'
    small = {f"name_{k}": name(p, "right" if p["side"] == "l" else "left") for k, p in v.places.items()} | {f"last_{k}": name(v.places[k], dict(l="right", r="left").get(s, "center")) for k, (s, _) in v.last.items()}
    for m in v.marks: small[m["key"]] = f'<div style="font-size:30px;color:#3a3d41;white-space:nowrap;{halo}">{esc(tr(m["name"]))}</div>'
    for r in v.regions: small[r["key"]] = f"<div style=\"font-family:'Libertinus Serif',serif;font-size:{46 if r.get('large') else 36}px;letter-spacing:9px;color:{'#202122' if r.get('large') else '#54595d'};white-space:nowrap;{halo}\">{esc(tr(r['name']))}</div>"
    for c in v.cards:
        im = photo(c["file"], c.get("commons")); h_, w_ = im.shape[:2]; x0, y0, x1_, y1 = c.get("crop", (0, 0, 1, 1)); im = im[int(y0 * h_):int(y1 * h_), int(x0 * w_):int(x1_ * w_)]
        if not im.size: stop(f"the crop of “{c['file']}” leaves nothing. It is left, top, right, bottom, each between 0 and 1.")
        ar = im.shape[0] / im.shape[1]; room = PANEL - 134 - c["pos"][1] if c["pos"] else (PANEL - 190) / c["slots"] - 80 * (c["slots"] - 1); w = int(min(c["width"] or 560, room / ar))
        im = cv2.resize(im, (w, round(w * ar)), interpolation=cv2.INTER_AREA); b64 = base64.b64encode(cv2.imencode(".png", im)[1].tobytes()).decode()
        small[c["key"]] = f'<div style="padding:10px;background:#f8f9fa;border:2px solid #a2a9b1;width:{w + 24}px;box-sizing:border-box"><img src="data:image/png;base64,{b64}" style="display:block;width:{w}px"><div style="font-size:27px;line-height:1.25;padding:8px 2px 0">{markup(tr(c["caption"]))}</div></div>'
    for i, (f, t0, t1) in enumerate(v.lists): small[f"list{i}"] = list_columns(f, t0, t1)
    css = font_css() + CSS; known = json.load(open(LAYERS + "/made.json")) if os.path.exists(LAYERS + "/made.json") else {}; made = {k: hashlib.sha1((css + x).encode()).hexdigest() for k, x in (full | small).items() if x}
    todo = [k for k in made if known.get(k) != made[k] or not os.path.exists(f"{LAYERS}/{k}.png")]; say = []      # only what has changed is typeset again
    if todo:
        with sync_playwright() as pw:
            br = pw.chromium.launch(); pg = br.new_page(viewport=dict(width=W, height=H)); js = pg.evaluate; ready = "document.fonts.ready.then(()=>1)"
            pg.set_content(f"<style>{css}</style><body><div id='all'></div></body>"); js(ready)
            for k in todo:
                big = k in full; x = full[k] if big else f'<div id="s" style="position:absolute;left:0;top:0;padding:{0 if k.startswith(("card", "list")) else 8}px">{small[k]}</div>'
                pg.evaluate("([x,tall])=>{document.getElementById('all').innerHTML=x;for(const e of [document.documentElement,document.body]){e.style.height=tall?'auto':'';e.style.overflow=tall?'visible':''}}", [x, k.startswith("list")]); js("()=>Promise.all([document.fonts.load('400 20px Arimo'),document.fonts.load('700 20px Arimo'),document.fonts.load('italic 400 20px Arimo'),document.fonts.load('20px \"Libertinus Serif\"'),document.fonts.load('italic 20px \"Libertinus Serif\"'),...[...document.images].map(i=>i.decode())])"); js(ready)
                if k == "title": js("()=>{const e=document.getElementById('fit');let s=112;while(e.scrollWidth>1680)e.style.fontSize=(s-=2)+'px'}")
                if k == "credits" and js("()=>{const e=document.getElementById('fit');let s=28;while(e.getBoundingClientRect().bottom>1050&&s>16)e.style.fontSize=(s-=.5)+'px';return e.getBoundingClientRect().bottom>1050}"): say.append("The closing page is too long to fit.")
                if k.startswith("cap") and js("()=>{const r=document.createRange();r.selectNodeContents(document.querySelector('.say'));return r.getBoundingClientRect().bottom}") > H - 30 - 36: say.append(f"The caption of “{v.shots[int(k[3:])]['id']}” is too long: it takes more than two lines.")
                if k.startswith("note") and js("()=>document.querySelector('.src').getBoundingClientRect().right") > (1440 if v.shots[int(k[4:])].get("book") else 1800): say.append(f"The source line of “{v.shots[int(k[4:])]['id']}” is too long.")
                if big: pg.screenshot(path=f"{LAYERS}/{k}.png", omit_background=True)
                else: pg.locator("#s").screenshot(path=f"{LAYERS}/{k}.png", omit_background=True)
            br.close()
        json.dump({k: h for k, h in made.items() if not any(k.startswith(("cap", "note", "credits")) for _ in say)}, open(LAYERS + "/made.json", "w"))
    for s in v.shots:
        n = len([w for w in plain(tr(s["caption"])).split() if w != "—"]); need = max(3.2, 1.2 + n / 2.5)
        if s["seconds"] < need - .25: say.append(f"“{s['id']}” lasts {s['seconds']} seconds, which is short for a caption of {n} words. About {need:.1f} would be better.")
    print(f"{len(made)} pieces of text and pictures, {len(todo)} of them new"); return say

# ---------------------------------------------------------------- drawing one frame
S = 16                                                                            # sub-pixel precision for lines and circles
@functools.lru_cache(40)
def tile(l, y, x): return cv2.imread(f"{HERE}/map/tiles/{l}_{y}_{x}.jpg") if HERE.isascii() else cv2.imdecode(np.fromfile(f"{HERE}/map/tiles/{l}_{y}_{x}.jpg", np.uint8), 1)
def ground(c, z, pan):
    """The part of the map in view, from the tiles closest to the scale needed."""
    k, lv = z / R, 0
    while lv < len(SIZES) - 1 and k * 2 ** ((lv + 1) / 2) < 1.05: lv += 1
    w, h = SIZES[lv]; s = w / MAPW; k = z / s; x0, y0 = c[0] * s - W / 2 / k, c[1] * s - pan / 2 / k; a, b_ = max(0, int(x0) - 2), max(0, int(y0) - 2); e, g = min(w, int(x0 + W / k) + 4), min(h, int(y0 + pan / k) + 4)
    p = np.empty((g - b_, e - a, 3), np.uint8)
    for ty in range(b_ // TILE, (g - 1) // TILE + 1):
        for tx in range(a // TILE, (e - 1) // TILE + 1):
            t = tile(lv, ty, tx); u0, v0, u1, v1 = max(a, tx * TILE), max(b_, ty * TILE), min(e, tx * TILE + t.shape[1]), min(g, ty * TILE + t.shape[0]); p[v0 - b_:v1 - b_, u0 - a:u1 - a] = t[v0 - ty * TILE:v1 - ty * TILE, u0 - tx * TILE:u1 - tx * TILE]
    return cv2.warpAffine(p, np.array([[k, 0, (a - x0) * k], [0, k, (b_ - y0) * k]]), (W, pan), flags=cv2.INTER_CUBIC if k > 1.05 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
def pt(p): return tuple(int(v) for v in np.clip(np.round(np.asarray(p) * S), -4e5, 4e5))

class Film:
    def __init__(s, v): s.v, s.im = v, {}
    def get(s, n):
        """A layer cut down to its ink, with premultiplied colour: (pixels, left, top)."""
        if n not in s.im:
            a = cv2.imdecode(np.fromfile(f"{LAYERS}/{n}.png", np.uint8), -1); a = a if a.shape[2] == 4 else np.dstack([a, np.full(a.shape[:2], 255, np.uint8)])      # photo cards have no transparency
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
    def card_at(s, c, w, h):
        """Where a photo goes: as set by hand, or on the right, one below the other."""
        if c["pos"]: x, y = c["pos"]
        else: x, y = W - 64 - w, 50 if c["slot"] == 0 else 50 + 26 + max(s.get(o["key"])[0].shape[0] for o in s.v.cards if o["shot"] == c["shot"] and o["slot"] == 0)
        return np.array([x, max(14, min(y, PANEL - 14 - h))], float)
    def layout(s, t):
        """Where everything on the map is at time t, in screen pixels. Names fade near the edge of the frame and under a photo."""
        v = s.v; pan = PANEL0 + (PANEL - PANEL0) * ease((t - r6(v.ts - .7)) / 1.1); c, w = v.camera(t); z = W / w; ctr = np.array([W / 2, pan / 2]); scr = lambda p: (p - c) * z + ctr
        wide = ease((t - v.wide) / 2.4); live, cards, labels = [], [], []
        for n in v.order:
            p = v.places[n]; g = min(1., (t - p["t"]) / p["grow"])
            if g > 0: live.append((n, scr(p["xy"]), radius(p["size"], z) * math.sqrt(ease(g) * .2 + g * .8 if p["grow"] > 1.3 else 1 - (1 - g) ** 3)))
        for q in v.cards:
            a = min(ease((t - q["on"]) / .7), 1 - ease((t - q["off"] + .5) / .5))
            if a > 0: h, w_ = s.get(q["key"])[0].shape[:2]; k = .55 + .45 * a; p = scr(v.places[q["at"]]["xy"]); m = p + (s.card_at(q, w_, h) + (w_ / 2, h / 2) - p) * a; cards.append((q["key"], m[0] - w_ * k / 2, m[1] - h * k / 2, w_ * k, h * k, a, k))
        over = [q[1:6] for q in cards] + [(LIST_X, LIST_Y, LIST_W, LIST_H, fade(t, a, b, .6, .5)) for _, a, b in v.lists if a < t < b]
        def label(n, p, side, al, r=0, dx=0, dy=0):
            h, w_ = s.get(n)[0].shape[:2]
            x, y = {"r": (p[0] + r + 9, p[1] - h / 2), "l": (p[0] - r - 9 - w_, p[1] - h / 2), "t": (p[0] - w_ / 2, p[1] - r - 7 - h), "b": (p[0] - w_ / 2, p[1] + r + 7), "c": (p[0] - w_ / 2, p[1] - h / 2)}[side]; x += dx; y += dy
            al *= min(1., max(0., (min(x, W - x - w_, y, pan - y - h) - 2) / 14))
            for cx, cy, cw, ch, a in over:
                if x < cx + cw + 8 and cx < x + w_ + 8 and y < cy + ch + 8 and cy < y + h + 8: al *= 1 - a
            if al > .003: labels.append((n, x, y, w_, h, al))
        for r in v.regions: label(r["key"], scr(r["xy"]), "c", .95 * fade(t, r["on"], r["off"], .8, .8))
        for m in v.marks: label(m["key"], scr(m["xy"]), "r", fade(t, m["on"], m["off"], .6, .6), 7)
        for n, p, r in live:
            q = v.places[n]; al = min(1., (t - q["t"]) / .35) * (1 - ease((t - q["until"]) / .6))
            if al > 0: label("name_" + n, p, q["side"], al, r, *q["nudge"])
            if n in v.last and wide > 0: label("last_" + n, p, v.last[n][0], ease((t - v.wide - 2.2) / .9), r, *v.last[n][1])
        return pan, c, z, ctr, scr, wide, live, cards, labels
    def frame(s, t):
        v = s.v
        if t > v.end_map + .9: f = np.full((H, W, 3), 255, np.uint8); s.page(f, "credits", 1); return f
        pan, c, z, ctr, scr, wide, live, cards, labels = s.layout(t); y = int(round(pan)); f = np.full((H, W, 3), 255, np.uint8); f[:y] = ground(c, z, y)
        # the line that follows the text: each leg is drawn, then fades back; the whole route shows once more in the last view
        legs, back = {}, .5 * ease((t - v.wide - .6) / 2.) * (1 - ease((t - v.legend + .2) / 1.4)); thin = z < 1
        for a, b_ in zip(v.order, v.order[1:]):
            a, b_ = v.places[a], v.places[b_]; dep = max(a["line"] + .1, b_["line"] - (b_["leg"] or .8)); u = ease((t - dep) / max(.1, b_["line"] - dep)); off, sec = b_["line_fades"]
            al = max((1 - .84 * ease((t - b_["line"] - (1.8 if b_["leg"] else .8)) / 1.4)) * (1 - wide) * (1 - ease((t - off) / sec)), back)
            if u > 0 and al > .005: legs.setdefault(round(al, 2), []).append(np.array([pt(scr(a["xy"])), pt(scr(a["xy"] + (b_["xy"] - a["xy"]) * u))], np.int32).reshape(-1, 1, 2))
        for al, ls in sorted(legs.items()):
            g = f.copy()
            for col, th in (((255, 255, 255), 6 if thin else 9), (RED, 3 if thin else 4)): cv2.polylines(g, ls, False, col, th, cv2.LINE_AA, 4)
            f = g if al >= 1 else cv2.addWeighted(g, al, f, 1 - al, 0)
        for n, x, y_, _, _, al in labels:
            if n.startswith("region"): s.blend(f, s.get(n)[0], x, y_, al)
        for m in v.marks:
            al = fade(t, m["on"], m["off"], .6, .6)
            if al > 0: p = pt(scr(m["xy"])); g = f.copy(); cv2.circle(g, p, 9 * S, (255, 255, 255), -1, cv2.LINE_AA, 4); cv2.circle(g, p, 7 * S, GREY, -1, cv2.LINE_AA, 4); f = cv2.addWeighted(g, al, f, 1 - al, 0)
        seen = [(n, p, r) for n, p, r in live if -r < p[0] < W + r and -r < p[1] < y + r]
        if seen:
            g = f.copy(); d = int(DOT(z) * S)
            for n, p, r in seen: cv2.circle(g, pt(p), int(r * S), RED, -1, cv2.LINE_AA, 4)
            f = cv2.addWeighted(g, .34, f, .66, 0)
            for n, p, r in seen: cv2.circle(f, pt(p), int(r * S), RED, 2 if thin else 3, cv2.LINE_AA, 4); cv2.circle(f, pt(p), d, RED, -1, cv2.LINE_AA, 4)
        for n, x, y_, _, _, al in labels:
            if not n.startswith("region"): s.blend(f, s.get(n)[0], x, y_, al)
        for n, x, y_, _, _, a, k in cards: im = s.get(n)[0]; s.blend(f, im if k > .999 else cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), x, y_, a)
        for i, (_, t0, t1) in enumerate(v.lists):                                 # a scrolling list of names
            al = fade(t, t0, t1, .6, .5)
            if al > .003:
                a = s.get(f"list{i}")[0]; o = max(0, round((t - t0) * FPS)) * LIST_SPEED; g = f.copy(); q0, q1 = (LIST_X, LIST_Y), (LIST_X + LIST_W, LIST_Y + LIST_H); cv2.rectangle(g, q0, q1, (255, 255, 255), -1); g = cv2.addWeighted(g, .93, f, .07, 0); cv2.rectangle(g, q0, q1, (177, 169, 162), 2)
                c_ = a[o:o + LIST_H - 8].copy(); m = np.clip(np.minimum(np.arange(len(c_)), LIST_H - 9 - np.arange(len(c_))) / 56., 0, 1)[:, None, None].astype(np.float32); s.blend(g, c_ * m, LIST_X + 34, LIST_Y + 4, 1); f = cv2.addWeighted(g, al, f, 1 - al, 0)
        s.page(f, "legend", fade(t, v.legend - .2, v.end_map + 2, .6))
        f[y:] = 255; f[y:y + 2] = (209, 204, 200)
        if t < v.ts + .4:
            s.page(f, "title", fade(t, .4, r6(v.ts - .3), .5))
            if v.d.get("subtitle"): s.page(f, "sub", fade(t, .9, r6(v.ts - .3), .5))
        for i, q in enumerate(v.shots):
            if q["start"] - .1 < t < q["end"] + .1: s.page(f, f"cap{i}", fade(t, q["start"], q["end"])); s.page(f, f"note{i}", fade(t, q["start"], q["end"]))
        for j, n in enumerate(v.books):
            q = [x for x in v.shots if x.get("book") == n]
            if q: s.page(f, f"book{n}", fade(t, min(x["start"] for x in q) - (.15 if j else 0), max(x["end"] for x in q) + .15, .3, .3))
        if t > v.end_map: g = np.full_like(f, 255); s.page(g, "credits", 1); u = ease((t - v.end_map) / .8); f = cv2.addWeighted(g, u, f, 1 - u, 0)
        return f

# ---------------------------------------------------------------- checks
def check(v):
    """Go through the whole film, ten times a second, for names that run into each other, are hidden or are too short to read."""
    film, found, shown = Film(v), {}, {}; pl = lambda n: v.places[n.split("_")[1]]["name"] if "_p" in n else n; word = {r["key"]: r["name"] for r in v.regions + v.marks} | {c["key"]: f"the photo “{c['caption']}”" for c in v.cards}
    note = lambda a, b_, t: found.setdefault((word.get(a) or pl(a), b_), []).append(t)
    for i in range(int(v.end_map * 10)):
        t = i / 10; *_, live, cards, labels = film.layout(t); vis = [(n, x + 5, y + 5, x + w - 5, y + h - 5) for n, x, y, w, h, al in labels if al > .35]
        for n, *_, al in labels: shown[n] = shown.get(n, 0) + .1 * (al > .8)
        for j, a in enumerate(vis):
            for b_ in vis[j + 1:]:
                if a[1] < b_[3] and b_[1] < a[3] and a[2] < b_[4] and b_[2] < a[4]: note(a[0], "the name " + (word.get(b_[0]) or pl(b_[0])), t)
            for n, p, r in live:
                if a[0][5:] != n and math.hypot(p[0] - min(max(p[0], a[1]), a[3]), p[1] - min(max(p[1], a[2]), a[4])) < r * .9: note(a[0], "the circle of " + v.places[n]["name"], t)
        for n, cx, cy, cw, ch, al, _ in cards:
            for m, p, r in live:
                if al > .99 and v.places[m]["shot"] == next(c["shot"] for c in v.cards if c["key"] == n) and math.hypot(p[0] - min(max(p[0], cx), cx + cw), p[1] - min(max(p[1], cy), cy + ch)) < r: note(n, "the circle of " + v.places[m]["name"], t)
    say = [f"{a} touches {b_} for {len(ts) / 10:.1f} s, from {int(ts[0] // 60)}:{ts[0] % 60:04.1f}." for (a, b_), ts in found.items() if len(ts) > 4]
    for k, p in v.places.items():
        if shown.get("name_" + k, 0) < .5: say.append(f"The name {p['name']} (“{v.shots[p['shot']]['id']}”) is not readable: it is hidden, outside the view or shown for under half a second.")
    return say
def preview(v):
    """One frame of every shot, when everything in it has arrived."""
    film = Film(v); w, h, cols = 640, 360, 4; out = []
    for i, s in enumerate(v.shots):
        t = s["end"] - .75; f = cv2.resize(film.frame(t), (w, h), interpolation=cv2.INTER_AREA); f[:, -3:] = f[-3:] = 120; tag = f"{i + 1}. {s['id']}  {int(s['start'] // 60)}:{int(s['start'] % 60):02d}"
        cv2.rectangle(f, (0, h - 24), (12 + 10 * len(tag), h - 3), (60, 60, 60), -1); cv2.putText(f, tag.encode("ascii", "replace").decode(), (6, h - 9), cv2.FONT_HERSHEY_SIMPLEX, .5, (255, 255, 255), 1, cv2.LINE_AA); out.append(f)
    out += [np.full((h, w, 3), 255, np.uint8)] * (-len(out) % cols); save(OUT + f"/preview{SUFFIX}.jpg", np.vstack([np.hstack(out[i:i + cols]) for i in range(0, len(out), cols)])); print(f"one frame of every shot: output/preview{SUFFIX}.jpg")
def save(path, im): cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tofile(path)

# ---------------------------------------------------------------- output
PARTS = 4; WORKERS = int(os.environ.get("WORKERS", max(1, min(4, (os.cpu_count() or 2) // 2))))
def mp4_part(i):
    cv2.setNumThreads(1); v = Video(); film = Film(v); n = round(v.end * FPS); lo, hi = n * i // PARTS, n * (i + 1) // PARTS
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-an", "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int+full_chroma_inp", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                          "-c:v", "libx264", "-preset", "faster", "-crf", "18", "-pix_fmt", "yuv420p", "-threads", "2", f"{WORK}/part{i}.mp4"], stdin=subprocess.PIPE)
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
    """A text file with every source, photo and place, for the description page on Commons."""
    c = v.d["closing"]; o = [plain(tr(v.d["title"])), "", f"{tr('Licence of the video')}: {c['licence']}", "", tr("MAP"), plain(tr(c["map"])), "", tr("PHOTOS AND PICTURES (cropped and resized)")]
    o += [f"[[:File:{q.get('commons', q['file'])}]]\n  {plain(tr(q['credit']))}" for q in v.cards] + ["", tr("SOURCES")] + [plain(tr(s)) for s in c["sources"]] + ["", tr("PLACES, in the order of the video")]
    o += [f"{tr(p['name']):<20} {p['lat']:>9.4f} {p['lon']:>9.4f}   {tr(p['size']):<7} {p.get('passage', ''):<14} {p.get('coordinates', '')}" for p in v.places.values()] + [f"{tr(m['name']):<20} {m['lat']:>9.4f} {m['lon']:>9.4f}   {'':<7} {'':<14} {m.get('coordinates', '')}" for m in v.marks]
    open(f"{OUT}/{v.d['file_name']}{SUFFIX}_credits.txt", "w", encoding="utf8").write("\n".join(o) + "\n"); print(f"output/{v.d['file_name']}{SUFFIX}_credits.txt is ready")

def main(*args):
    args = [a for a in args if a != LANG] if LANG else list(args); what, rest = args[0] if args else "all", args[1:]
    if rest and what != "still": raise SystemExit(f"\nThere is no translation_{rest[0]}.toml.\n")
    if what not in ("all", "preview", "still", "mp4", "webm", "check"): raise SystemExit(__doc__)
    os.makedirs(WORK, exist_ok=True); sys.stdout.reconfigure(errors="replace"); v = Video()
    if what in ("all", "mp4", "webm") and not shutil.which("ffmpeg"): raise SystemExit("\nffmpeg is needed to make the video. See README.md.\n")
    if what == "webm": return render(v, "webm")
    print(f"{len(v.shots)} shots, {len(v.places)} places, {len(v.cards)} photos, {int(v.end // 60)}:{round(v.end % 60):02d} long"); say = untranslated(v.d) + layers(v)
    if v.notes: print("positions worked out by the script:", ", ".join(dict.fromkeys(v.notes)))
    if what == "still":
        for a in rest: save(f"{OUT}/still{SUFFIX}_{a}.jpg", Film(v).frame(float(a)))
        return
    say += check(v)
    if say: print("\nWorth a look (the video is made anyway):\n  - " + "\n  - ".join(say) + "\n")
    if what == "preview": preview(v)
    if what in ("all", "mp4"): render(v, "mp4")
    if what == "all": render(v, "webm"); credits(v)
if __name__ == "__main__": main(*sys.argv[1:])
