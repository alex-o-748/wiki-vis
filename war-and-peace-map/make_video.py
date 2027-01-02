"""Builds the video described in video.toml.

    python make_video.py preview            a picture with one frame of every shot (output/preview.jpg)
    python make_video.py                    everything: checks, MP4, WebM and the credits file
    python make_video.py still 12.5 40      single frames, at these seconds
    python make_video.py where moscow 5421 6576     the latitude and longitude of a pixel of a city plan
    python make_video.py where 55.7508 37.6181      the other way round
    python make_video.py plan moscow file.jpg       cuts a city plan, as downloaded from Commons, into the pictures in map/ (see README.md)
    python make_video.py preview ru         any of these in another language: here Russian, from translation_ru.toml

You should not need to change this file. The places, the journeys, the captions and the pictures are in video.toml.
It started as a copy of the script of the Crime and Punishment video. New here: the camera goes from a map of Europe down to old plans of two cities and back.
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
RED, GREY, ARMY, RETREAT = (36, 36, 179), (88, 74, 62), (154, 96, 53), (72, 54, 44)      # blue, green, red
DOT = 13                                                       # radius of the circle that marks a place

def stop(text): raise SystemExit("\nPlease check video.toml: " + text + "\n")
def ease(x): x = min(1., max(0., x)); return x * x * x * (x * (6 * x - 15) + 10)
def walk_ease(x): x = min(1., max(0., x)); return x - math.sin(2 * math.pi * x) / (2 * math.pi) * .55      # a steady walk with a soft start and end
def fade(t, a, z, i=.4, o=.3): return max(0., min(ease((t - a) / i), 1 - ease((t - z + o) / o)))
def markup(s): return re.sub(r"\*([^*]+)\*", r"<i>\1</i>", html.escape(s, quote=False))                     # *words* become italic
def plain(s): return s.replace("*", "")
def picture(path): return cv2.imread(path) if path.isascii() else cv2.imdecode(np.fromfile(path, np.uint8), 1)
def save(path, im, quality=90): cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tofile(path)

# ---------------------------------------------------------------- the maps, and how they fit real coordinates
# One flat world holds everything: x is the longitude, y is minus the latitude on Mercator's scale, both in degrees.
MAPS = json.load(open(HERE + "/map/maps.json"))
def mercator(lat): return np.degrees(np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)))
def unmercator(y): return np.degrees(2 * np.arctan(np.exp(np.radians(y))) - np.pi / 2)
def degrees(km, lat): return km / (111.32 * math.cos(math.radians(lat)))      # a distance on the ground as a length in the flat world

class Warp:
    """A smooth stretch from one set of points to another: the best straight fit, and a thin-plate spline for what is left."""
    def __init__(s, a, b, stiff=0.):
        a, b = np.asarray(a, float), np.asarray(b, float); n = len(a); s.mid, s.size = a.mean(0), np.abs(a - a.mean(0)).max(); s.a = (a - s.mid) / s.size
        s.line = np.linalg.lstsq(np.c_[s.a, np.ones(n)], b, rcond=None)[0]; P = np.c_[s.a, np.ones(n)]; K = s.bend(s.a) + stiff * np.eye(n)
        s.w = np.linalg.solve(np.block([[K, P], [P.T, np.zeros((3, 3))]]), np.r_[b - P @ s.line, np.zeros((3, 2))])
    def bend(s, q): r = ((q[:, None] - s.a[None]) ** 2).sum(-1); return r * np.log(r + 1e-12)
    def straight(s, q): q = (np.atleast_2d(q) - s.mid) / s.size; return np.c_[q, np.ones(len(q))] @ s.line
    def __call__(s, q): p = (np.atleast_2d(q) - s.mid) / s.size; return s.straight(q) + s.bend(p) @ s.w[:-3] + np.c_[p, np.ones(len(p))] @ s.w[-3:]

def sizes(im, scale):
    """A picture in several sizes, so that it never flickers."""
    out = [(scale, im)]
    while min(out[-1][1].shape[:2]) > 700: k = .5 ** (len(out) / 2); out.append((scale * k, cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)))
    return out

class Sheet:
    """An old city plan. It lies on the map as one flat sheet, turned and sized by its best straight fit; a place on it is moved a little further, to where this plan draws it."""
    def __init__(s, name):
        s.name, s.d = name, MAPS["plans"][name]; P = np.array([p[:4] for p in s.d["points"]], float); w = np.stack([P[:, 1], -mercator(P[:, 0])], 1)
        s.fit = Warp(w, P[:, 2:], .002); o, x, y = s.fit.straight([[0, 0], [1, 0], [0, 1]]); s.M = np.c_[x - o, y - o, o]; s.back = np.linalg.inv(np.r_[s.M, [[0, 0, 1]]])[:2]
        W_, H_ = s.d["size"]; x0, y0, x1, y1 = s.edge = [f * q for f, q in zip(s.d.get("edge", (0, 0, 1, 1)), (W_, H_, W_, H_))]; s.corners = (s.back @ np.array([[x0, x1, x1, x0], [y0, y0, y1, y1], [1, 1, 1, 1.]])).T; s.width = float(np.hypot(*(s.corners[1] - s.corners[0]))); s.im = {}
    def holds(s, p): q = s.M @ [*p, 1]; return s.edge[0] <= q[0] <= s.edge[2] and s.edge[1] <= q[1] <= s.edge[3]
    def place(s, p): return s.back @ [*s.fit([p])[0], 1]
    def real(s, xy):
        """The true position of a pixel of the plan."""
        to = s.back @ [*xy, 1]; p = to.copy()
        for _ in range(12): p += to - s.place(p)
        return p
    def pictures(s, version):
        if version not in s.im: s.im[version] = [(p["x"], p["y"], sizes(picture(f"{HERE}/map/{p['file']}"), p["scale"])) for p in s.d["pictures"][version]]
        return s.im[version]
SHEETS = {n: Sheet(n) for n in MAPS["plans"]}
def world(lat, lon):
    p = np.array([lon, -float(mercator(lat))]); s = next((s for s in SHEETS.values() if s.holds(p)), None); return s.place(p) if s else p

class Maps:
    """What the camera sees: the relief map of Europe, a sharper one of the area of the wars, and the plans of the two cities."""
    def __init__(s):
        s.relief = [(p["left"], -float(mercator(p["top"])), sizes(picture(f"{HERE}/map/{p['file']}"), p["scale"])) for p in MAPS["relief"]]; s.rivers = []
        for size, q in json.load(open(HERE + "/map/rivers.json")).values(): a = np.array(q); s.rivers.append((size, np.stack([a[1::2], -mercator(a[::2])], 1)))
    def warp(s, sz, M, z, pan, border):
        """Draw a picture: M takes a pixel of its full size to the screen."""
        f0 = sz[0][0]; f, im = next((q for q in reversed(sz) if q[0] / f0 >= z * .97), sz[0]); k = f0 / f
        return cv2.warpAffine(im, np.c_[M[:, :2] * k, M[:, 2]], (W, pan), flags=cv2.INTER_CUBIC if z * k > 1.05 else cv2.INTER_LINEAR, borderMode=border, borderValue=(255, 255, 255))
    def draw_rivers(s, f, c, z, mid):
        """The rivers are lines, so they stay sharp at every size."""
        m = np.zeros(f.shape[:2], np.uint8); wide = float(np.interp(math.log2(z), [5, 6, 7.3, 11, 14], [.6, .8, 1.5, 2.8, 4.5]))
        for size, p in s.rivers:
            q = (p - c) * z + mid; lo, hi = np.minimum(q[:-1], q[1:]), np.maximum(q[:-1], q[1:]); near = (lo[:, 0] < W + 20) & (hi[:, 0] > -20) & (lo[:, 1] < len(f) + 20) & (hi[:, 1] > -20)
            if not near.any(): continue
            i = np.flatnonzero(near); runs = [np.round(q[r[0]:r[-1] + 2] * 16).astype(np.int32) for r in np.split(i, np.flatnonzero(np.diff(i) > 1) + 1)]; th = max(1., size * wide + .4); n = int(th); x0, y0 = np.clip(np.min([r.min(0) for r in runs], 0) // 16 - n - 3, 0, None); x1, y1 = np.max([r.max(0) for r in runs], 0) // 16 + n + 4
            part = m[y0:y1, x0:x1]
            if not part.size: continue
            a, b = np.zeros_like(part), np.zeros_like(part); off = (-int(x0) * 16, -int(y0) * 16); runs = [r + off for r in runs]; cv2.polylines(a, runs, False, 255, n, cv2.LINE_AA, 4); cv2.polylines(b, runs, False, 255, n + 1, cv2.LINE_AA, 4); np.maximum(part, cv2.addWeighted(a, 1 - th + n, b, th - n, 0), out=part)
        y, x = np.nonzero(m); a = m[y, x][:, None].astype(np.float32) * (.95 / 255); f[y, x] = (f[y, x] * (1 - a) + np.float32([201, 172, 133]) * a + .5).astype(np.uint8)
    def view(s, c, z, pan, versions):
        """The map around the point c, with z screen pixels to a degree. versions: for every plan, which one is shown, and how far the next one has come in."""
        mid = np.array([W / 2, pan / 2]); scr = lambda p: (np.asarray(p) - c) * z + mid; frame = np.array([[0, 0], [W, 0], [W, pan], [0, pan]], np.float32); over, hidden = [], False
        for n, sh in SHEETS.items():
            q = scr(sh.corners).astype(np.float32); big = sh.width * z
            if big < 14 or q[:, 0].max() < 0 or q[:, 1].max() < 0 or q[:, 0].min() > W or q[:, 1].min() > pan: continue
            over.append((sh, q, ease((big - 14) / 40), versions[n])); hidden |= all(cv2.pointPolygonTest(q.reshape(-1, 1, 2), (float(x), float(y)), True) > 1 for x, y in frame)
        f = np.zeros((pan, W, 3), np.uint8)
        if not hidden:
            for i, (x, y, sz) in enumerate(s.relief):
                k = z / sz[0][0]; (x0, y0), (h, w) = scr((x, y)), sz[0][1].shape[:2]; a = ease((k - .55) / .5) if i else 1
                if a <= 0 or x0 > W or y0 > pan or x0 + w * k < 0 or y0 + h * k < 0: continue
                g = s.warp(sz, np.array([[k, 0, x0], [0, k, y0]]), k, pan, cv2.BORDER_REPLICATE)
                if not i: f = g; continue
                e = 60 * k; ax = np.clip(np.minimum(np.arange(W) - x0, x0 + w * k - np.arange(W)) / e, 0, 1); ay = np.clip(np.minimum(np.arange(pan) - y0, y0 + h * k - np.arange(pan)) / e, 0, 1)      # soft edges
                if a >= 1 and ax.min() >= 1 and ay.min() >= 1: f = g
                else: m = (a * ay[:, None] * ax[None]).astype(np.float32)[..., None]; f = (f * (1 - m) + g * m + .5).astype(np.uint8)
            s.draw_rivers(f, c, z, mid)
        for sh, q, a, (now, then, u) in over:
            g = np.full_like(f, 255); m = np.zeros((pan, W), np.uint8); cv2.fillConvexPoly(m, np.round(q * 16).astype(np.int32), 255, cv2.LINE_AA, 4)
            for ver, b in ((now, 1.), (then, u)):
                if b <= 0: continue
                l = np.full_like(f, 255) if b < 1 else g
                for px0, py0, sz in sh.pictures(ver):
                    B = np.c_[sh.back[:, :2] * z, (sh.back @ [px0, py0, 1] - c) * z + mid] @ np.diag([1 / sz[0][0], 1 / sz[0][0], 1]); k = float(np.sqrt(abs(np.linalg.det(B[:, :2])))); p = s.warp(sz, B, k, pan, cv2.BORDER_CONSTANT)
                    if (px0, py0) == (0, 0): l[:] = p; continue
                    h, w = sz[0][1].shape[:2]; r = np.round((B @ np.array([[2, w - 2, w - 2, 2], [2, 2, h - 2, h - 2], [1, 1, 1, 1.]])).T * 16).astype(np.int32); mm = np.zeros((pan, W), np.uint8); cv2.fillConvexPoly(mm, r, 255, cv2.LINE_8, 4); l[mm > 0] = p[mm > 0]
                if b < 1: cv2.addWeighted(l, b, g, 1 - b, 0, g)
            if hidden: f = g; continue
            sh_ = cv2.GaussianBlur(cv2.resize(np.roll(m, (7, 5), (0, 1)), (W // 4, pan // 4), interpolation=cv2.INTER_AREA), (0, 0), 4); sh_ = cv2.resize(sh_, (W, pan)).astype(np.float32)[..., None] / 255 * .42 * a; m = m.astype(np.float32)[..., None] / 255 * a      # a soft shadow under the sheet
            f = (f * (1 - sh_) * (1 - m) + g * m + .5).astype(np.uint8); cv2.polylines(f, [np.round(q * 16).astype(np.int32)], True, (120, 130, 140), 1, cv2.LINE_AA, 4)
        return f

def soften(a, paper, colour, light):
    """Paper of this colour (red, green, blue) becomes nearly white; then the colours are made stronger or weaker, and everything lighter."""
    a = np.minimum(a.astype(np.float32) * (255 / np.array(paper[::-1], np.float32)), 255); g = a.mean(2, keepdims=True); a = g + (a - g) * colour; return np.clip((a + (255 - a) * light) * np.float32([.955, .985, .995]), 0, 255)
def make_plan(name, path):
    """Soften the colours of a plan and save the parts that the video needs: all of it small, the middle larger. A plan that is laid over another one is stretched to fit it."""
    jobs = {v: (n, v, q) for n, d in MAPS["plans"].items() for v, q in d["cut"].items()} | {n: (n, v, q) for n, d in MAPS["plans"].items() for v, q in list(d["cut"].items())[:1]}
    if name not in jobs: raise SystemExit(f"\nThe plan can be {', '.join(jobs)}.\n")
    city, version, q = jobs[name]; im = cv2.imdecode(np.fromfile(path, np.uint8), 1) if os.path.exists(path) else None; d = MAPS["plans"][city]; W_, H_ = d["size"]; w, h = q.get("size", d["size"])
    if im is None: raise SystemExit(f"\n{path} is not a picture that can be read.\n")
    k = im.shape[1] / w; out = []
    if abs(im.shape[0] / h - k) > .003: raise SystemExit("\nThis is another picture, or a part of the plan: its shape is not that of the file on Commons.\n")
    for file, scale, (x0, y0, x1, y1) in q["parts"]:
        x0, x1, y0, y1 = (round(v) for v in (x0 * W_, x1 * W_, y0 * H_, y1 * H_)); n, m = round((x1 - x0) * scale), round((y1 - y0) * scale)
        if "fits" in q:                                        # [x, y on the plan below, x, y on this one] of points that both show
            P = np.array(q["fits"], float); t = Warp(P[:, :2], P[:, 2:], q.get("stiff", .001)); gx, gy = np.meshgrid(np.linspace(x0, x1, n // 16 + 2), np.linspace(y0, y1, m // 16 + 2)); u = (t(np.c_[gx.ravel(), gy.ravel()]) * k).reshape(*gx.shape, 2).astype(np.float32)
            g = cv2.resize(u, (n, m), interpolation=cv2.INTER_LINEAR); s_ = k / scale; src = cv2.GaussianBlur(im, (0, 0), .4 * s_) if s_ > 1.3 else im; a = cv2.remap(src, g[..., 0], g[..., 1], cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=(232, 240, 245))
        else: a = im[round(y0 * k):round(y1 * k), round(x0 * k):round(x1 * k)]; a = cv2.resize(a, (n, m), interpolation=cv2.INTER_AREA if scale < k else cv2.INTER_CUBIC)
        a = soften(a, q["paper"], *q["soften"]); blue = np.zeros(a.shape[:2], np.uint8)
        cv2.fillPoly(blue, [np.round((np.array(r).reshape(-1, 2) - (x0, y0)) * scale * 16).astype(np.int32) for r in json.load(open(HERE + "/map/water.json")).get(version, [])], 255, cv2.LINE_AA, 4); blue = blue[..., None] / np.float32(255); a = a * (1 - blue) + (a * .6 + 102) * np.float32([.97, .865, .735]) * blue      # the rivers are tinted
        save(f"{HERE}/map/{file}", (a + .5).astype(np.uint8), 86); out.append({"file": file, "x": x0, "y": y0, "scale": round(a.shape[1] / (x1 - x0), 6)})
    d["pictures"][version] = out; text = json.dumps(MAPS, indent=1, ensure_ascii=False); text = re.sub(r"\[\s+([^\[\]{}]*?)\s+\]", lambda m: "[" + re.sub(r"\s*\n\s*", " ", m[1]) + "]", text); open(HERE + "/map/maps.json", "w", encoding="utf8").write(text + "\n"); print("the pictures in map/ are ready:", ", ".join(p["file"] for p in out))

# ---------------------------------------------------------------- reading video.toml
KNOWN = {"the top of the file": ("title subtitle file_name title_seconds closing_seconds title_view years name shot closing", "title file_name title_seconds closing_seconds title_view years shot closing"),
         "a shot": ("id year seconds caption source view view_end camera_seconds plan places routes show photo", "seconds caption source"),
         "a place": ("name below lat lon side nudge until starts coordinates quiet army chapters hidden", "name lat lon"), "a route": ("name style points starts seconds until label label_at label_side men straight wide", "name style points"),
         "a picture": ("file commons caption credit crop place side width top until starts", "file caption credit"), "a name on the map": ("name kind lat lon angle views shown_from", "name lat lon views"), "[closing]": ("sources map licence", "sources map licence")}
STYLES = ("journey", "walk", "army", "retreat", "dashes", "street")
def keys(what, d, where=""):
    known, need = (k.split() for k in KNOWN[what])
    for k in d:
        if k not in known: stop(f"{what}{where} has a line “{k}” that the script does not know. It knows: {', '.join(known)}.")
    for k in need:
        if k not in d: stop(f"{what}{where} needs a line “{k}”.")
def read(name):
    try: return tomllib.load(open(f"{HERE}/{name}", "rb"))
    except tomllib.TOMLDecodeError as e: raise SystemExit(f"\n{name} cannot be read: {e}.\nUsually a quote mark, a comma or a bracket is missing on that line or the one before.\n")

OWN = ["Sources", "Maps and images", "All from Wikimedia Commons.", "Licence of the video", "MAPS", "PICTURES (cropped and resized)", "SOURCES", "PLACES, in the order of the video"]      # words that are not in video.toml
TRANSLATION = read(f"translation_{LANG}.toml") if LANG else {}
def same(s): return s.translate(str.maketrans("’‘“”", "''\"\""))      # curly and straight quotes count as the same
WORDS = {same(k): x for k, x in TRANSLATION.get("text", {}).items()}
def tr(s): return WORDS.get(same(s), s).replace(" — ", "\u00a0— ")      # everything a viewer reads goes through here
def moved(name, usual): return TRANSLATION.get("side", {}).get(name, usual)      # names that need another side in this language
def texts(d):
    c = d["closing"]; used = OWN + [d["title"], d.get("subtitle", ""), *c["sources"], c["map"]] + [q["name"] for q in d.get("name", [])] + [s[k] for s in d["shot"] for k in ("caption", "source")]
    return [x for x in dict.fromkeys(used + [q[k] for s in d["shot"] for what, ks in (("places", ("name", "below")), ("routes", ("label",)), ("photo", ("caption", "credit"))) for q in s.get(what, []) for k in ks if k in q]) if x]
def untranslated(d):
    """Texts without a translation (they are shown in English), and translations of texts that are no longer there."""
    if not LANG: return []
    used = texts(d); f = f"translation_{LANG}.toml"
    return [f"{f} has no line for “{x}”, so it is shown in English." for x in used if same(x) not in WORDS] + [f"{f} has a line that nothing uses any more: “{x}”." for x in WORDS if x not in map(same, used)]

def curve(p, n=14):
    """A soft line through all the points (a Catmull-Rom spline), for journeys across Europe."""
    if len(p) < 3: return p, np.arange(len(p))
    q = np.r_[[2 * p[0] - p[1]], p, [2 * p[-1] - p[-2]]]; out = []
    for a, b, c, d in zip(q, q[1:], q[2:], q[3:]):
        k = np.cumsum([0] + [max(1e-9, np.hypot(*(y - x))) ** .5 for x, y in ((a, b), (b, c), (c, d))]); u = np.linspace(k[1], k[2], n, endpoint=False)[:, None]; mix = lambda x, y, i, j: (x * (k[j] - u) + y * (u - k[i])) / (k[j] - k[i])
        A, B, C = mix(a, b, 0, 1), mix(b, c, 1, 2), mix(c, d, 2, 3); out.append(mix(mix(A, B, 0, 2), mix(B, C, 1, 3), 1, 2))
    return np.r_[np.concatenate(out), p[-1:]], np.arange(len(p)) * n

class Video:
    """Everything in video.toml with its time on the clock."""
    def __init__(v):
        v.d = d = read("video.toml"); keys("the top of the file", d); keys("[closing]", d["closing"]); v.shots = d["shot"]; v.ts = t = d["title_seconds"]; seen = set()
        for i, s in enumerate(v.shots):
            s.setdefault("id", f"shot-{i + 1}"); at = f" “{s['id']}”"; keys("a shot", s, at); s["at"] = at
            if s["id"] in seen: stop(f"two shots have the id{at}.")
            if s.get("year", d["years"][0]) not in d["years"]: stop(f"the year of the shot{at} can be {', '.join(d['years'])}.")
            seen.add(s["id"]); s["start"] = t; t = s["end"] = round(t + s["seconds"], 6)
        v.end_map = t; v.end = round(t + d["closing_seconds"], 6); v.index = {s["id"]: i for i, s in enumerate(v.shots)}
        [keys("a name on the map", q) for q in d.get("name", [])]
        v.names = [dict(q, key=f"name{i}", xy=world(q["lat"], q["lon"]), on=v.shots[v.find(q["shown_from"], {"at": "s of the name " + q["name"]})]["start"] if "shown_from" in q else 0) for i, q in enumerate(d.get("name", []))]
        v.camera_keys(); v.places, v.routes, v.cards, v.plans = [], [], [], {n: [(-1., next(iter(q.d["pictures"])))] for n, q in SHEETS.items()}
        for i, s in enumerate(v.shots):
            a, z, there = s["start"], s["end"], s["there"]
            if "plan" in s:
                n = next((n for n, q in SHEETS.items() if s["plan"] in q.d["pictures"]), None) or stop(f"the plan of the shot{s['at']} can be {', '.join(x for q in SHEETS.values() for x in q.d['pictures'])}."); v.plans[n].append((a + .9 if s.get("year") else a, s["plan"]))
            for j, p in enumerate(s.get("places", [])):
                keys("a place", p, f" in the shot{s['at']}"); on = a + p["starts"] if "starts" in p else max(a + .9, there - .7) + min(.5, .4 * s["seconds"] / len(s["places"])) * j      # one after another, faster when there are many
                v.places.append(dict(p, key=f"place{len(v.places)}", xy=world(p["lat"], p["lon"]), on=on, off=v.until(p, s), side=moved(p["name"], p.get("side", "right")), nudge=p.get("nudge", [0, 0]), r=DOT if "chapters" not in p else max(DOT, 5.4 * p["chapters"] ** .5)))
                if v.places[-1]["side"] not in ("left", "right", "above", "below"): stop(f"the side of {p['name']} can be left, right, above or below.")
            for w in s.get("routes", []):
                keys("a route", w, f" in the shot{s['at']}")
                if w["style"] not in STYLES: stop(f"the style of the route “{w['name']}” can be {', '.join(STYLES)}.")
                xy = np.array([world(*q[:2]) for q in w["points"]]); men = w.get("men"); at = np.arange(len(xy))
                if men and len(men) != len(xy): stop(f"the route “{w['name']}” has {len(xy)} points but {len(men)} numbers of men.")
                if w["style"] not in ("walk", "street") and not w.get("straight"): xy, at = curve(xy)
                far = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]; on = a + w["starts"] if "starts" in w else max(a + .8, there - .5); sec = w.get("seconds", max(.8, z - on - 1.2))
                v.routes.append(dict(w, key=f"route{len(v.routes)}", xy=xy, far=far, wide_at=np.interp(np.arange(len(xy)), at, men) if men else None, times=[(on, sec, v.until(w, s))], at=world(*w["label_at"]) if "label_at" in w else None, side=moved(w.get("label", ""), w.get("label_side", "right"))))
            for name in s.get("show", []):
                w = next((w for w in v.routes if w["name"] == name), None) or stop(f"the shot{s['at']} shows the route “{name}”, but no shot before it has a route with that name.")
                w["times"].append((a + 1.2, 0, z + (1 if i == len(v.shots) - 1 else 0)))
            if len(s.get("photo", [])) > 2: stop(f"the shot{s['at']} has more than two pictures.")
            for j, p in enumerate(s.get("photo", [])):
                keys("a picture", p, f" in the shot{s['at']}"); frm = next((q["xy"] for q in reversed(v.places) if q["name"] == p.get("place")), None); on = a + p["starts"] if "starts" in p else max(a + .3 * s["seconds"], there)
                v.cards.append(dict(p, key=f"card{len(v.cards)}", frm=frm, on=on, off=v.until(p, s), slot=j, shot=i))
    def find(v, name, s):
        if name not in v.index: stop(f"the shot{s['at']} points to a shot “{name}”, which does not exist.")
        return v.index[name]
    def until(v, q, s): return v.shots[v.find(q["until"], s)]["end"] if "until" in q else s["end"]
    def camera_keys(v):
        """A view is [latitude, longitude, kilometres from left to right]. The camera goes there at the start of the shot, then hardly moves."""
        as_view = lambda q: (world(q[0], q[1]), degrees(q[2], q[0])); c, w = as_view(v.d["title_view"]); v.cam = [(0., c, w), (v.ts - .6, c, w * .975)]
        for s in v.shots:
            s["there"] = s["start"]
            if s.get("view"):
                c, w = as_view(s["view"]); far = zoomlength(v.cam[-1][1], v.cam[-1][2], c, w); sec = s.get("camera_seconds", min(.5 * s["seconds"], max(1.5, 1.2 + .52 * far))); t0 = max(v.cam[-1][0], s["start"] - .25); s["there"] = t0 + sec
                if t0 > v.cam[-1][0] + .01: v.cam.append((t0, v.cam[-1][1], v.cam[-1][2] * .997))
                v.cam.append((t0 + sec, c, w))
            if s.get("view_end"):
                c, w = as_view(s["view_end"]); v.cam.append((s["end"] - .5, c, w))
        v.cam.append((v.end, v.cam[-1][1], v.cam[-1][2] * .985))
    def camera(v, t):
        for (t0, c0, w0), (t1, c1, w1) in zip(v.cam, v.cam[1:]):
            if t <= t1: return zoompath(c0, w0, c1, w1, ease((t - t0) / max(.01, t1 - t0)))
        return v.cam[-1][1:]
    def versions(v, t):
        """Which version of every plan is shown at time t, the next one, and how far that has come in."""
        out = {}
        for n, q in v.plans.items(): i = max(i for i, (a, _) in enumerate(q) if a <= t); out[n] = (q[max(0, i - 1)][1], q[i][1], ease((t - q[i][0]) / 4)) if i else (q[0][1], q[0][1], 0)
        return out

RHO = 1.25
def zoomparts(c0, w0, c1, w1):
    u = float(np.hypot(*(c1 - c0)))
    if u < 1e-3 * min(w0, w1): return u, 0, abs(math.log(w1 / w0)) / RHO
    b0 = (w1**2 - w0**2 + RHO**4 * u**2) / (2 * w0 * RHO**2 * u); b1 = (w1**2 - w0**2 - RHO**4 * u**2) / (2 * w1 * RHO**2 * u)
    r0, r1 = -math.asinh(b0), -math.asinh(b1); return u, r0, (r1 - r0) / RHO
def zoomlength(*a): return abs(zoomparts(*a)[2])
def zoompath(c0, w0, c1, w1, s):
    """Smooth zoom-and-pan between two views (van Wijk and Nuij, 2003)."""
    u, r0, q = zoomparts(c0, w0, c1, w1)
    if s >= 1: return c1, w1
    if u < 1e-3 * min(w0, w1): return c0 + (c1 - c0) * s, w0 * (w1 / w0) ** s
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
def closing(d, v):
    cap = lambda s: '<p style="margin-bottom:10px">' + s + "</p>"; credits_ = dict.fromkeys(markup(tr(c["credit"]).rstrip(".")) for c in v.cards)
    return ('<div class="abs" id="fit" style="left:120px;top:54px;width:1680px;font-size:28px;line-height:1.36">\n <div class="h" style="font-size:54px;padding-bottom:6px;margin-bottom:18px">' + tr("Sources") + '</div>\n ' + "\n ".join(cap(markup(tr(s))) for s in d["closing"]["sources"])
            + '\n <div class="h" style="font-size:54px;padding-bottom:6px;margin:30px 0 18px">' + tr("Maps and images") + '</div>\n ' + cap(markup(tr(d["closing"]["map"]))) + "\n " + cap(". ".join(credits_) + ".") + "\n <p>" + tr("All from Wikimedia Commons.") + "</p></div>")

def layers(v):
    """Typeset every text once, as a transparent picture, with a browser."""
    from playwright.sync_api import sync_playwright
    os.makedirs(LAYERS, exist_ok=True); d = v.d; halo = lambda c="#fff", r=2, glow="": "text-shadow:" + ",".join([f"{x}px {y}px 3px {c}" for x in (-r, 0, r) for y in (-r, 0, r)] + [f"0 0 {g}px {c}" for g in glow.split()]) + ";"
    full = {"title": f'<div class="abs h" id="fit" style="left:120px;top:734px;width:1680px;font-size:104px;padding-bottom:14px;white-space:nowrap">{markup(tr(d["title"]))}</div>',
            "sub": f'<div class="abs" style="left:120px;top:908px;font-size:46px;color:#54595d">{markup(tr(d.get("subtitle", "")))}&nbsp;</div>' if d.get("subtitle") else "", "credits": closing(d, v)}
    for i, s in enumerate(v.shots):
        note = markup(tr(s["source"])); full[f"cap{i}"] = f'<div class="say">{markup(tr(s["caption"]))}</div>'; full[f"note{i}"] = f'<div class="src" style="font-size:{30 if len(note) < 84 else 26}px">{note}</div>'
    for n in d["years"]:
        full[f"year{n}"] = '<div class="abs" style="right:120px;bottom:28px;font-size:30px;color:#72777d;white-space:nowrap">' + "".join(f'<span style="display:inline-block;margin-left:26px;{"color:#202122;font-weight:700;border-bottom:3px solid #b32424" if r == n else ""}">{r}</span>' for r in d["years"]) + '</div>'
    small = {}
    for p in v.places:
        al = {"left": "right", "right": "left"}.get(p["side"], "center"); q = p.get("quiet"); below = f"<br><span style='font-weight:400;font-size:.78em'>{markup(tr(p['below']))}</span>" if "below" in p else ""
        if not p.get("hidden"): small[p["key"]] = f'<div style="font-size:{30 if q else 36}px;font-weight:{400 if q else 700};line-height:1.12;white-space:nowrap;text-align:{al};{halo(r=3, glow="7 7 10")}">{markup(tr(p["name"]))}{below}</div>'
        if "chapters" in p: small[p["key"] + "number"] = f'<div style="font-size:{max(22, min(64, round(p["r"] * .95)))}px;font-weight:700;color:#fff;line-height:1">{p["chapters"]}</div>'
    for w in v.routes:
        if "label" in w: small[w["key"]] = f'<div style="font-size:30px;font-weight:700;line-height:1.15;white-space:nowrap;color:{"#a01c1c" if w["style"] in ("journey", "walk", "street") else "#2f3d4e"};{halo(r=3, glow="7 7 10")}">{markup(tr(w["label"]))}</div>'
    look = {"street": "font-size:25px;color:#303336;letter-spacing:.3px", "water": "font-family:'Libertinus Serif',serif;font-style:italic;font-size:30px;color:#1f5673;letter-spacing:1px", "sea": "font-family:'Libertinus Serif',serif;font-style:italic;font-size:36px;color:#3b678c;letter-spacing:4px", "country": "font-family:'Libertinus Serif',serif;font-size:38px;color:#4c5045;letter-spacing:7px", "area": "font-family:'Libertinus Serif',serif;font-size:34px;color:#202122;letter-spacing:4px"}
    for q in v.names:
        if q.get("kind", "street") not in look: stop(f"the kind of “{q['name']}” can be {', '.join(look)}.")
        small[q["key"]] = f'<div class="turn" style="display:inline-block;transform:rotate({-q.get("angle", 0)}deg);white-space:nowrap;line-height:1.1;{look[q.get("kind", "street")]};{halo("rgba(255,255,255,.95)" if q.get("kind", "street") in ("street", "area") else "rgba(255,255,255,.55)")}">{markup(tr(q["name"]))}</div>'
    for c in v.cards:
        im = photo(c["file"], c.get("commons")); h_, w_ = im.shape[:2]; x0, y0, x1, y1 = c.get("crop", (0, 0, 1, 1)); im = im[int(y0 * h_):int(y1 * h_), int(x0 * w_):int(x1 * w_)]
        if not im.size: stop(f"the crop of “{c['file']}” leaves nothing. It is left, top, right, bottom, each between 0 and 1.")
        ar = im.shape[0] / im.shape[1]; w = int(min(c.get("width", 620), (PANEL - c.get("top", 48) - 130) / ar)); im = cv2.resize(im, (w, round(w * ar)), interpolation=cv2.INTER_AREA if w < im.shape[1] else cv2.INTER_CUBIC)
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
                if k.startswith("note") and js("()=>document.querySelector('.src').getBoundingClientRect().right") > (1780 - 104 * len(d["years"]) if v.shots[int(k[4:])].get("year") else 1800): say.append(f"The source line of “{v.shots[int(k[4:])]['id']}” is too long.")
                if k.startswith("name"): js("()=>{const e=document.querySelector('.turn'),r=e.getBoundingClientRect(),s=document.getElementById('s');s.style.padding='0';s.style.width=Math.ceil(r.width+24)+'px';s.style.height=Math.ceil(r.height+24)+'px';const q=e.getBoundingClientRect();e.style.position='relative';e.style.left=(12-q.left)+'px';e.style.top=(12-q.top)+'px'}")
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
def many(p): return np.clip(np.round(np.asarray(p) * S), -4e5, 4e5).astype(np.int32).reshape(-1, 1, 2)

class Film:
    def __init__(s, v): s.v, s.im, s.maps = v, {}, Maps()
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
        v = s.v; pan = PANEL0 + (PANEL - PANEL0) * ease((t - v.ts + .7) / 1.1); c, w = v.camera(t); z = W / w; mid = np.array([W / 2, pan / 2]); h = w * pan / W; km = w * 111.32 * math.cos(math.radians(float(unmercator(-c[1]))))
        x0, y0, sz = s.maps.relief[0]; hh, ww = (q / sz[0][0] for q in sz[0][1].shape[:2]); c = np.array([min(max(c[0], x0 + w / 2), x0 + ww - w / 2), min(max(c[1], y0 + h / 2), y0 + hh - h / 2)]); scr = lambda p: (p - c) * z + mid      # never look past the edge of the map
        dots, lines, cards, labels = [], [], [], []; s.lost = []
        for p in v.places:
            a = fade(t, p["on"], p["off"] + .3, .45, .45)
            if a > 0: dots.append((p, scr(p["xy"]), a))
        for q in v.routes:
            for on, sec, off in q["times"]:
                if on <= t < off + .6: lines.append((q, scr(q["xy"]), walk_ease((t - on) / sec) if sec else 1., (ease((t - on) / .8) if not sec else 1.) * (1 - ease((t - off) / .6))))
        for q in v.cards:
            a = min(ease((t - q["on"]) / .7), 1 - ease((t - q["off"] + .1) / .5))
            if a > 0:
                h_, w_ = s.get(q["key"])[0].shape[:2]; k = .6 + .4 * a if q["frm"] is not None else 1; x = 56 if q.get("side") == "left" else W - 56 - w_
                first = next((o for o in v.cards if o["shot"] == q["shot"] and o["slot"] < q["slot"] and o.get("side") == q.get("side")), None); y = q.get("top", 48) if first is None else first.get("top", 48) + 24 + s.get(first["key"])[0].shape[0]; m = np.array([x + w_ / 2, min(y, PANEL - 14 - h_) + h_ / 2])
                m = scr(q["frm"]) + (m - scr(q["frm"])) * a if q["frm"] is not None else m; cards.append((q["key"], m[0] - w_ * k / 2, m[1] - h_ * k / 2, w_ * k, h_ * k, a, k))
        def label(n, p, side, al, r=0, d=(0, 0)):
            h_, w_ = s.get(n)[0].shape[:2]
            x, y = {"right": (p[0] + r + 9, p[1] - h_ / 2), "left": (p[0] - r - 9 - w_, p[1] - h_ / 2), "above": (p[0] - w_ / 2, p[1] - r - 6 - h_), "below": (p[0] - w_ / 2, p[1] + r + 6), "centre": (p[0] - w_ / 2, p[1] - h_ / 2)}[side]; x += d[0]; y += d[1]
            inside = min(x, W - x - w_, y, pan - y - h_); lost = ["edge"] if inside < 0 and 0 < p[0] < W and 0 < p[1] < pan else []
            for key, cx, cy, cw, ch, a, _ in cards:
                if x < cx + cw + 8 and cx < x + w_ + 8 and y < cy + ch + 8 and cy < y + h_ + 8: lost += [key] if a > .99 else []; inside = min(inside, -20 * a)
            if al > .5: s.lost += [(n, by) for by in lost]                                              # for the check
            al *= min(1., max(0., 1 + inside / 20))                                                     # names fade at the edge of the map and under a picture
            if al > .003: labels.append((n, x, y, w_, h_, al))
        named = {p["name"]: a for p, _, a in dots}              # a name on the map goes while a place of the same name is pointed out
        for q in v.names:
            lo, hi = q["views"]; near = ease((km / lo - .85) / .15) * ease((1.18 - km / hi) / .18) * ease((t - v.ts) / 1.)
            if near > 0: label(q["key"], scr(q["xy"]), "centre", (1 - named.get(q["name"], 0)) * near * (ease((t - q["on"]) / 1.) if q["on"] else 1))
        for q, xy, u, a in lines:
            if q["at"] is not None and "label" in q: label(q["key"], scr(q["at"]), q["side"], a * ease((u - .35) / .3), 6)
        for p, xy, a in dots:
            if not p.get("hidden"): label(p["key"], xy, p["side"], a, p["r"], p["nudge"])
            if "chapters" in p: label(p["key"] + "number", xy, "centre", a)
        busy = [(x, y, x + w_, y + h_) for n, x, y, w_, h_, al in labels if not n.startswith("name") and al > .02] + [(xy[0] - p["r"], xy[1] - p["r"], xy[0] + p["r"], xy[1] + p["r"]) for p, xy, a in dots]
        def room(l):                                                                                    # names on the map give way to the names of places
            n, x, y, w_, h_, al = l
            return (n, x, y, w_, h_, 0) if n.startswith("name") and any(x < b[2] - 4 and b[0] + 4 < x + w_ and y < b[3] - 4 and b[1] + 4 < y + h_ for b in busy) else l
        return int(round(pan)), c, z, dots, lines, cards, [room(l) for l in labels]
    def draw_line(s, f, q, pts, u, al):
        """A route up to the point it has reached. Red: a journey or a walk in the novel. Blue-grey bands: armies. Dashed: a distance, or what the novel passes over. Wide and pale: a street that is pointed out."""
        far = q["far"]; reach = far[-1] * u; n = int(np.searchsorted(far, reach, side="right")); path = pts[:n]; kind = q["style"]
        if n < len(pts): k = (reach - far[n - 1]) / max(1e-12, far[n] - far[n - 1]); path = np.r_[path, [path[-1] + (pts[n] - path[-1]) * k]]
        if len(path) < 2 or reach <= 0: return f
        g = f.copy()
        if kind == "street": cv2.polylines(g, [many(path)], False, RED, int(q.get("wide", 26)), cv2.LINE_AA, 4); return cv2.addWeighted(g, .36 * al, f, 1 - .36 * al, 0)
        if kind in ("army", "retreat"):
            men = np.interp(np.r_[far[:n], reach][:len(path)], far, q["wide_at"]) if q["wide_at"] is not None else np.full(len(path), 90.); r = np.maximum(2.2, men * .078); d = np.gradient(path, axis=0); d = np.stack([-d[:, 1], d[:, 0]], 1) / np.maximum(1e-6, np.hypot(*d.T))[:, None]      # the band is as wide as the army is large
            for more, col in ((2.5, (255, 255, 255)), (0, ARMY if kind == "army" else RETREAT)):
                for i in range(len(path) - 1): cv2.fillConvexPoly(g, many([path[i] + d[i] * (r[i] + more), path[i + 1] + d[i + 1] * (r[i + 1] + more), path[i + 1] - d[i + 1] * (r[i + 1] + more), path[i] - d[i] * (r[i] + more)]), col, cv2.LINE_AA, 4); cv2.circle(g, pt(path[i + 1]), int((r[i + 1] + more) * S), col, -1, cv2.LINE_AA, 4)
            return cv2.addWeighted(g, .8 * al, f, 1 - .8 * al, 0)
        if kind == "dashes":
            seg = np.hypot(*np.diff(pts, axis=0).T); cum = np.r_[0, np.cumsum(seg)]; end = cum[-1] * u; at = lambda d: np.array([np.interp(d, cum, pts[:, 0]), np.interp(d, cum, pts[:, 1])]); parts = []
            for d in np.arange(0, end, 30.): stop_ = min(d + 18, end); parts.append([at(d)] + [pts[i] for i in np.where((cum > d) & (cum < stop_))[0]] + [at(stop_)])
            for col, th in (((255, 255, 255), 13), (GREY, 7)): cv2.polylines(g, [many(p) for p in parts], False, col, th, cv2.LINE_AA, 4)
        else: cv2.polylines(g, [many(path)], False, (255, 255, 255), 13, cv2.LINE_AA, 4); cv2.polylines(g, [many(path)], False, RED, 7, cv2.LINE_AA, 4)
        if u < 1 and kind != "dashes": cv2.circle(g, pt(path[-1]), 15 * S, (255, 255, 255), -1, cv2.LINE_AA, 4); cv2.circle(g, pt(path[-1]), 11 * S, RED, -1, cv2.LINE_AA, 4)      # the traveller
        return g if al >= 1 else cv2.addWeighted(g, al, f, 1 - al, 0)
    def frame(s, t):
        v = s.v
        if t > v.end_map + .9: f = np.full((H, W, 3), 255, np.uint8); s.page(f, "credits", 1); return f
        y, c, z, dots, lines, cards, labels = s.layout(t); f = np.full((H, W, 3), 255, np.uint8); f[:y] = s.maps.view(c, z, y, v.versions(t))
        for style in ("street", "", "army", "retreat", "dashes", "journey", "walk"):
            for q, pts, u, al in lines:
                if q["style"] == style and al > .003: f = s.draw_line(f, q, pts, u, al)
            if not style:                                                                               # the names on the map lie over the streets that are pointed out, and under the journeys
                for n, x, y_, _, _, al in labels:
                    if n.startswith("name"): s.blend(f, s.get(n)[0], x, y_, al)
        for p, xy, a in sorted(dots, key=lambda q: -q[0]["r"]):
            g = f.copy(); big = "chapters" in p; r = p["r"] * (.4 + .6 * a); cv2.circle(g, pt(xy), int((r + 3) * S), (255, 255, 255), -1, cv2.LINE_AA, 4); cv2.circle(g, pt(xy), int(r * S), ARMY if p.get("army") else GREY if p.get("quiet") and not big else RED, -1, cv2.LINE_AA, 4); a = a * (.86 if big else 1); f = cv2.addWeighted(g, a, f, 1 - a, 0)
        for n, x, y_, _, _, al in labels:
            if not n.startswith("name"): s.blend(f, s.get(n)[0], x, y_, al)
        for n, x, y_, _, _, a, k in cards: im = s.get(n)[0]; s.blend(f, im if k > .999 else cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), x, y_, a)
        f[y:] = 255; f[y:y + 2] = (209, 204, 200)
        if t < v.ts + .4:
            s.page(f, "title", fade(t, .4, v.ts - .3, .5))
            if v.d.get("subtitle"): s.page(f, "sub", fade(t, .9, v.ts - .3, .5))
        for i, q in enumerate(v.shots):
            if q["start"] - .1 < t < q["end"] + .1: s.page(f, f"cap{i}", fade(t, q["start"], q["end"])); s.page(f, f"note{i}", fade(t, q["start"], q["end"]))
        for i, q in enumerate(v.shots):                                                               # the year: stays while the year stays
            if q.get("year") and q["start"] - .3 < t < q["end"] + .3:
                before = i and v.shots[i - 1].get("year") == q["year"]; after = i + 1 < len(v.shots) and v.shots[i + 1].get("year") == q["year"]
                if before and t < q["start"]: continue
                if after and t >= q["end"]: continue
                s.page(f, f"year{q['year']}", fade(t, q["start"] - (9 if before else 0), q["end"] + (9 if after else 0), .3, .3))
        if t > v.end_map: g = np.full_like(f, 255); s.page(g, "credits", 1); u = ease((t - v.end_map) / .8); f = cv2.addWeighted(g, u, f, 1 - u, 0)
        return f

# ---------------------------------------------------------------- checks
def check(v):
    """Go through the whole film for names that run into each other, are hidden or are too short to read."""
    film, found, shown = Film(v), {}, {}; word = {p["key"]: p["name"] for p in v.places if not p.get("hidden")} | {w["key"]: w.get("label", "") for w in v.routes}
    for i in range(int(v.ts * 5), int(v.end_map * 5)):
        t = i / 5; y, _, _, dots, _, cards, labels = film.layout(t); vis = [l for l in labels if not l[0].startswith("name") and not l[0].endswith("number")]
        for n, x, y_, w, h, al in vis:
            if al > .8 and x > -2 and y_ > -2 and x + w < W + 2 and y_ + h < y + 2: shown[n] = shown.get(n, 0) + .2
        big = [(n, x + 6, y_ + 6, x + w - 6, y_ + h - 6) for n, x, y_, w, h, al in vis if al > .5]
        for j, a in enumerate(big):
            for b in big[j + 1:]:
                if a[1] < b[3] and b[1] < a[3] and a[2] < b[4] and b[2] < a[4]: found.setdefault((word[a[0]], "the name " + word[b[0]]), []).append(t)
            for p, xy, al in dots:
                if p["key"] != a[0] and al > .5 and math.hypot(xy[0] - min(max(xy[0], a[1]), a[3]), xy[1] - min(max(xy[1], a[2]), a[4])) < p["r"]: found.setdefault((word[a[0]], "the circle of " + p["name"]), []).append(t)
        for n, x, y_, w, h, al, _ in cards:
            for p, xy, a in dots:
                if al > .99 and a > .5 and x < xy[0] < x + w and y_ < xy[1] < y_ + h: found.setdefault(("The picture " + next(c["file"] for c in v.cards if c["key"] == n), "the circle of " + p["name"]), []).append(t)
        for n, by in film.lost:
            if n in word: found.setdefault(("The edge of the map" if by == "edge" else "The picture " + next(c["file"] for c in v.cards if c["key"] == by), "the name " + word[n]), []).append(t)
    say = [f"{a} touches {b} for {len(ts) / 5:.1f} s, from {int(ts[0] // 60)}:{ts[0] % 60:04.1f}." for (a, b), ts in found.items() if len(ts) > 2]
    return say + [f"The name {word[k]} is not readable: it is hidden, outside the view or shown for under a second." for k in word if word[k] and shown.get(k, 0) < 1]
def preview(v):
    """One frame of every shot, when everything in it has arrived."""
    film = Film(v); w, h, cols = 640, 360, 4; out = []
    for i, s in enumerate(v.shots):
        t = s["end"] - .75; f = cv2.resize(film.frame(t), (w, h), interpolation=cv2.INTER_AREA); f[:, -3:] = f[-3:] = 120; tag = f"{i + 1}. {s['id']}  {int(s['start'] // 60)}:{int(s['start'] % 60):02d}"
        cv2.rectangle(f, (0, h - 24), (12 + 10 * len(tag), h - 3), (60, 60, 60), -1); cv2.putText(f, tag.encode("ascii", "replace").decode(), (6, h - 9), cv2.FONT_HERSHEY_SIMPLEX, .5, (255, 255, 255), 1, cv2.LINE_AA); out.append(f)
    out += [np.full((h, w, 3), 255, np.uint8)] * (-len(out) % cols); save(OUT + f"/preview{SUFFIX}.jpg", np.vstack([np.hstack(out[i:i + cols]) for i in range(0, len(out), cols)])); print(f"one frame of every shot: output/preview{SUFFIX}.jpg")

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
    c = v.d["closing"]; files = [q["commons"] for p in MAPS["plans"].values() for q in p["cut"].values()] + MAPS["relief_from"] + MAPS["rivers_from"]
    o = [plain(tr(v.d["title"])), "", f"{tr('Licence of the video')}: {c['licence']}", "", tr("MAPS")] + [f"[[:File:{f}]]" for f in files] + ["  " + plain(tr(c["map"])), "", tr("PICTURES (cropped and resized)")]
    o += list(dict.fromkeys(f"[[:File:{q.get('commons', q['file'])}]]\n  {plain(tr(q['credit']))}" for q in v.cards)) + ["", tr("SOURCES")] + [plain(tr(s)) for s in c["sources"]] + [""] + [f"{plain(tr(s['caption']))}\n  {plain(tr(s['source']))}" for s in v.shots]
    o += ["", tr("PLACES, in the order of the video")] + list(dict.fromkeys(f"{tr(p['name']):<44} {p['lat']:>9.4f} {p['lon']:>9.4f}   {p.get('coordinates', '')}" for p in v.places))
    open(f"{OUT}/{v.d['file_name']}{SUFFIX}_credits.txt", "w", encoding="utf8").write("\n".join(o) + "\n"); print(f"output/{v.d['file_name']}{SUFFIX}_credits.txt is ready")

def where(a):
    """From a pixel of a plan, as it is on Commons, to a latitude and longitude, or the other way round."""
    if a[0] in SHEETS: p = SHEETS[a[0]].real((float(a[1]), float(a[2]))); print("latitude %.5f, longitude %.5f" % (unmercator(-p[1]), p[0])); return
    p = np.array([float(a[1]), -float(mercator(float(a[0])))]); s = next((s for s in SHEETS.values() if s.holds(p)), None); print("%s, pixel %.0f, %.0f" % (s.name, *s.fit([p])[0]) if s else "This place is on neither of the city plans.")

def main(*args):
    args = [a for a in args if a != LANG] if LANG else list(args); what, rest = args[0] if args else "all", args[1:]
    if what == "where" and len(rest) > 1: return where(rest)
    if what == "plan" and len(rest) == 2: return make_plan(*rest)
    if rest and what != "still": raise SystemExit(f"\nThere is no translation_{rest[0]}.toml.\n")
    if what not in ("all", "preview", "still", "mp4", "webm", "check"): raise SystemExit(__doc__)
    os.makedirs(WORK, exist_ok=True); sys.stdout.reconfigure(errors="replace"); v = Video()
    if what in ("all", "mp4", "webm") and not shutil.which("ffmpeg"): raise SystemExit("\nffmpeg is needed to make the video. See README.md.\n")
    if what == "webm": return render(v, "webm")
    print(f"{len(v.shots)} shots, {len(v.places)} places, {len(v.routes)} routes, {len(v.cards)} pictures, {int(v.end // 60)}:{round(v.end % 60):02d} long"); say = untranslated(v.d) + layers(v)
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
