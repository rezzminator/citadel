"""Turns the raw paintings into the pictures the page loads (src/spire/*.webp).

uv run --with pillow --with numpy --with scipy python page/art/spire.py {folder of raw paintings} {upscaler}
The upscaler is a program called as `{upscaler} in.png out.png 4`.
"""
import pathlib, subprocess, sys, tempfile
import numpy as np
from PIL import Image
from scipy import ndimage as nd
from scipy.optimize import minimize

RAW, UP = pathlib.Path(sys.argv[1]), sys.argv[2]
ONLY = sys.argv[3:]
OUT = pathlib.Path(__file__).resolve().parent.parent / "src" / "spire"
OUT.mkdir(exist_ok=True)
load = lambda n: np.asarray(Image.open(RAW / f"{n}.png").convert("RGB")).astype(np.float32)
blur = lambda a, s: nd.gaussian_filter(a, (s, s, 0) if a.ndim == 3 else s)
smooth = lambda x: (lambda t: t * t * (3 - 2 * t))(np.clip(x, 0, 1))


def big(name):
    kept = pathlib.Path(tempfile.gettempdir()) / f"citadel-spire-{name}-4x.png"
    if not kept.exists():
        subprocess.run([UP, str(RAW / f"{name}.png"), str(kept), "4"], check=True, stdout=subprocess.DEVNULL)
    return Image.open(kept).convert("RGB")


def save(rgb, name, quality, alpha=None):
    a = np.clip(rgb, 0, 255).astype(np.uint8)
    im = Image.fromarray(a) if alpha is None else Image.fromarray(np.dstack([a, np.clip(alpha * 255, 0, 255).astype(np.uint8)]))
    im.save(OUT / f"{name}.webp", quality=quality, method=6)
    print(name, im.size, (OUT / f"{name}.webp").stat().st_size // 1024, "KB")


def edges(a):
    g = blur(a.mean(2), 1.2)
    return np.hypot(nd.sobel(g, 0), nd.sobel(g, 1))


def register(whole, fine, x, y, k):
    """Where the finer painting lies on the whole one: (x, y, scale), found on their edges."""
    w, f = edges(load(whole)), edges(load(fine))
    n = f.shape[0]
    u, v = np.meshgrid(np.arange(60, n - 60, 3), np.arange(60, n - 60, 3))
    s = f[v, u]
    s = (s - s.mean()) / s.std()

    def cost(p):
        t = nd.map_coordinates(w, [p[1] + v * p[2] / 1000, p[0] + u * p[2] / 1000], order=1)
        return -float((s * (t - t.mean())).mean() / (t.std() + 1e-6))

    best = min((minimize(cost, [x + dx, y + dy, k * 1000], method="Nelder-Mead", options={"initial_simplex": [[x + dx, y + dy, k * 1000], [x + dx + 3, y + dy, k * 1000], [x + dx, y + dy + 3, k * 1000], [x + dx, y + dy, k * 1000 + 6]]}) for dx in (-4, 0, 4) for dy in (-4, 0, 4)), key=lambda r: r.fun)
    print(whole, "<-", fine, best.x, "fit", -best.fun)
    return best.x[0], best.x[1], best.x[2] / 1000


def scene(whole, fine, guess, size, name, feather):
    W, H = size
    src = load(whole)
    k = max(W / src.shape[1], H / src.shape[0])
    base = np.asarray(big(whole).resize((round(src.shape[1] * k), round(src.shape[0] * k)), Image.LANCZOS)).astype(np.float32)[:H, :W]
    x, y, s = register(whole, fine, *guess)
    n = round(load(fine).shape[0] * s * k)
    top = np.asarray(big(fine).resize((n, n), Image.LANCZOS)).astype(np.float32)
    X, Y = round(x * k), round(y * k)
    x0, y0, x1, y1 = max(0, X), max(0, Y), min(W, X + n), min(H, Y + n)
    top = top[y0 - Y:y1 - Y, x0 - X:x1 - X]
    under = base[y0:y1, x0:x1]
    top = top - blur(top, 46) + blur(under, 46)  # its own detail, the whole painting's light
    yy, xx = np.mgrid[0:top.shape[0], 0:top.shape[1]].astype(np.float32)
    l, r, t, b = feather
    m = np.ones(top.shape[:2], np.float32)
    if l: m *= smooth(xx / l)
    if r: m *= smooth((top.shape[1] - xx) / r)
    if t: m *= smooth(yy / t)
    if b: m *= smooth((top.shape[0] - yy) / b)
    base[y0:y1, x0:x1] = under * (1 - m[..., None]) + top * m[..., None]
    save(base, name, 90)
    print("  painting px -> page:", k)


def isle(raw, name, width):
    a = load(raw)
    lum = blur(a.max(2), 2)
    solid = nd.binary_fill_holes(nd.binary_closing(lum > 46, iterations=5))
    lab, n = nd.label(solid)
    solid = lab == 1 + int(np.argmax(nd.sum(solid, lab, range(1, n + 1))))
    near = nd.distance_transform_edt(~solid)
    alpha = np.clip(1.0 - near / 15, 0, 1) ** 1.5
    yy, xx = np.mgrid[0:a.shape[0], 0:a.shape[1]]
    alpha *= smooth(np.minimum.reduce([xx, yy, a.shape[1] - 1 - xx, a.shape[0] - 1 - yy]) / 40)
    im = Image.fromarray(np.dstack([a, alpha * 255]).astype(np.uint8))
    ys, xs = np.where(solid)
    print("  solid box", xs.min(), ys.min(), xs.max(), ys.max(), "of", a.shape[1], a.shape[0])
    im = np.asarray(im.resize((width, round(width * a.shape[0] / a.shape[1])), Image.LANCZOS)).astype(np.float32)
    save(im[..., :3], name, 84, im[..., 3] / 255)


def houses():
    a = load("houses")
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    key = np.clip((g - np.maximum(r, b) - 14) / 90, 0, 1)
    alpha = 1 - key
    g2 = np.minimum(g, np.maximum(r, b))
    rgb = np.dstack([r, g2, b]) / np.maximum(alpha, 0.35)[..., None] * np.where(alpha > 0.98, 1, 0.9)[..., None]
    lab, n = nd.label(nd.binary_dilation(alpha > 0.5, iterations=5))
    boxes = [s for i, s in enumerate(nd.find_objects(lab)) if (lab[s] == i + 1).sum() > 6000]
    print("  buildings", len(boxes))
    boxes.sort(key=lambda s: (round((s[0].stop) / 330), s[1].start))
    C, sheet = 256, np.zeros((256 * 3, 256 * 4, 4), np.float32)
    k = 246 / max(max(s[0].stop - s[0].start, s[1].stop - s[1].start) for s in boxes)
    for i, s in enumerate(boxes[:12]):
        cut = Image.fromarray(np.dstack([np.clip(rgb[s], 0, 255), alpha[s] * 255]).astype(np.uint8)).convert("RGBa")
        cut = cut.resize((round(cut.width * k), round(cut.height * k)), Image.LANCZOS).convert("RGBA")
        cy, cx = i // 4 * C, i % 4 * C
        w, h = cut.size
        sheet[cy + C - 4 - h:cy + C - 4, cx + (C - w) // 2:cx + (C - w) // 2 + w] = np.asarray(cut)
        print("  ", i, w, h)
    save(sheet[..., :3], "houses", 90, sheet[..., 3] / 255)


def clouds():
    a = load("clouds")
    rows = a.max(2).max(1) > 14
    lab, n = nd.label(nd.binary_dilation(rows, iterations=8))
    parts = [s[0] for s in nd.find_objects(lab)]
    print("  bands", parts)
    for i, s in enumerate(sorted(parts, key=lambda s: s.start)[:3]):
        c = a[s]
        top = blur(c.max(2), 0.8)
        alpha = np.clip((top - 4) / (150 if i < 2 else 110), 0, 1)
        save(c / np.maximum(alpha, 0.06)[..., None] * np.clip(alpha * 16, 0, 1)[..., None], f"cloud{i}", 78, alpha)


def bolts():
    a = np.clip(load("bolts") - 6, 0, 255)
    save(a, "bolts", 80)


jobs = {
    "up": lambda: scene("up-e", "sharp-up", (120.4, 29.6, 699.9 / 1254), (2160, 3780), "up", (150, 150, 60, 130)),
    "wide": lambda: scene("wide-c", "sharp-wide", (0, 0, 880 / 1254), (3024, 1968), "wide", (0, 260, 0, 160)),
    "isles": lambda: (isle("isle-a", "isle3", 1440), isle("isle-b", "isle2", 1240), isle("isle-c", "isle1", 900)),
    "houses": houses, "clouds": clouds, "bolts": bolts,
}
for name, job in jobs.items():
    if not ONLY or name in ONLY:
        job()
