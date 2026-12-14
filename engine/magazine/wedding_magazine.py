#!/usr/bin/env python3
"""ZAP Wedding Magazine renderer.

Turns an issue.json (written by Claude with the photographer's approvals) into:
  - a 300 ppi print PDF (8 x 10 in, 4:5 pages, 2400 x 3000 px per page)
  - a flipbook web page (index.html + pages/*.jpg)
  - a contact sheet of the whole issue
  - optionally a Photoshop spec + script for layered PSDs

Other commands make the comparison sheets the photographer chooses from:
  styles   one cover + one inside page in each design style
  covers   3-4 cover candidates in the chosen style
  sheet    a numbered contact sheet of any folder of images (for culling review)
  proxies  small JPEG copies of a folder, for fast review

Photographs are never cropped, stretched, retouched or recoloured: every photo is
contain-fitted into its frame with one uniform scale factor.
"""
import argparse, json, math, os, shutil, sys, glob, copy
from PIL import Image, ImageDraw, ImageFont, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
_base = HERE if os.path.isdir(os.path.join(HERE, "fonts")) else os.path.dirname(HERE)
FONTS = os.path.join(_base, "fonts")
ASSETS = os.path.join(_base, "assets")
W, H = 2400, 3000          # 8 x 10 in at 300 ppi
M = 180                    # outer margin
Image.MAX_IMAGE_PIXELS = None

# ----------------------------------------------------------------------------- styles
STYLES = {
    "classic": dict(
        name="Classic Ivory",
        bg="F6F1E9", alt="EDE5D8", ink="2B2521", soft="7A6A5A", accent="B39B72", rule="D8CDBB",
        head=("CormorantGaramond-Variable.ttf", "Regular"), headI=("CormorantGaramond-Italic-Variable.ttf", "Regular"),
        body=("Inter-Light.otf", None), label=("Inter-Medium.otf", None),
        head_scale=1.18, label_tr=320, closing_bg="EDE5D8", closing_ink="2B2521",
        psd=dict(head=["CormorantGaramond-Regular", "Didot", "Georgia"], headI=["CormorantGaramond-Italic", "Didot-Italic", "Georgia-Italic"],
                 body=["Inter-Light", "HelveticaNeue-Light", "HelveticaNeue"], label=["Inter-Medium", "HelveticaNeue-Medium"])),
    "luxe": dict(
        name="Dark Luxe",
        bg="1E1814", alt="2A211C", ink="F2EDE4", soft="B9AC9A", accent="B79A66", rule="4A3D34",
        head=("BodoniModa-Display.ttf", None), headI=("BodoniModa-DisplayItalic.ttf", None),
        body=("Inter-Regular.otf", None), label=("Inter-Medium.otf", None),
        head_scale=1.0, label_tr=300, closing_bg="120E0C", closing_ink="F2EDE4",
        psd=dict(head=["Didot", "Bodoni72-Book", "Georgia"], headI=["Didot-Italic", "Bodoni72-BookIta", "Georgia-Italic"],
                 body=["HelveticaNeue", "ArialMT"], label=["HelveticaNeue-Medium", "Arial-BoldMT"])),
    "minimal": dict(
        name="Modern Minimal",
        bg="FFFFFF", alt="F2F2F0", ink="111111", soft="6B6B6B", accent="111111", rule="DDDDDD",
        head=("Inter-SemiBold.otf", None), headI=("Inter-Light.otf", None),
        body=("Inter-Light.otf", None), label=("Inter-Medium.otf", None),
        head_scale=0.86, label_tr=260, closing_bg="111111", closing_ink="FFFFFF",
        psd=dict(head=["HelveticaNeue-Medium", "Inter-SemiBold"], headI=["HelveticaNeue-Light", "Inter-Light"],
                 body=["HelveticaNeue-Light", "Inter-Light"], label=["HelveticaNeue-Medium", "Inter-Medium"])),
}
# dark divider pages for the luxe style use alt as background with light text
DARK = {"luxe": True}

_fc = {}
def font(spec, size):
    fname, var = spec
    k = (fname, var, int(size))
    if k in _fc: return _fc[k]
    f = ImageFont.truetype(os.path.join(FONTS, fname), int(size))
    try:
        axes = f.get_variation_axes()
        vals = []
        for a in axes:
            nm = a.get("name", b"")
            nm = nm.decode() if isinstance(nm, bytes) else str(nm)
            if nm.lower().startswith("weight"): vals.append(400)
            elif "optical" in nm.lower(): vals.append(max(a["minimum"], min(a["maximum"], 96 if size >= 120 else 14)))
            else: vals.append(a.get("default", a["minimum"]))
        if axes: f.set_variation_by_axes(vals)
    except Exception:
        pass
    _fc[k] = f
    return f

def hexc(h): return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

def text_w(s, f, size, tr):
    return f.getlength(s) + tr * size / 1000.0 * max(len(s) - 1, 0)

def wrap(text, f, size, tr, width):
    out = []
    for para in text.split("\n"):
        cur = ""
        for wd in para.split(" "):
            cand = (cur + " " + wd).strip()
            if cur and text_w(cand, f, size, tr) > width:
                out.append(cur); cur = wd
            else:
                cur = cand
        out.append(cur)
    return out

class Canvas:
    def __init__(self, style, bg=None):
        self.st = STYLES[style]; self.style = style
        self.im = Image.new("RGB", (W, H), hexc(bg or self.st["bg"]))
        self.d = ImageDraw.Draw(self.im)
        self.els = []   # PSD spec mirror
        self.els.append(dict(t="fill", g=1, name="Background", c=bg or self.st["bg"], r=None))
        self.pi = 0

    def rule(self, x, y, w, h, c=None, name="Rule"):
        c = c or self.st["accent"]
        self.d.rectangle([x, y, x + w - 1, y + h - 1], fill=hexc(c))
        self.els.append(dict(t="rule", g=11, name=name, c=c, r=[int(x), int(y), int(w), int(h)]))

    def text(self, s, key, size, x, y, w, color=None, lead=1.3, tr=0, align="l", g=5, name="Text", maxlines=None):
        """Draws text with its top at y. Returns the y of the bottom of the last line."""
        if not s: return y
        spec = self.st[key]; f = font(spec, size)
        color = color or self.st["ink"]
        lines = wrap(s, f, size, tr, w)
        if maxlines: lines = lines[:maxlines]
        asc = f.getmetrics()[0]
        ld = int(size * lead)
        def draw_all(dr, ox, oy, fill):
            base = y + asc
            for ln in lines:
                lw = text_w(ln, f, size, tr)
                lx = x if align == "l" else (x + w - lw if align == "r" else x + (w - lw) / 2)
                if tr:
                    cx = lx
                    for ch in ln:
                        dr.text((cx - ox, base - oy), ch, font=f, fill=fill, anchor="ls")
                        cx += f.getlength(ch) + tr * size / 1000.0
                else:
                    dr.text((lx - ox, base - oy), ln, font=f, fill=fill, anchor="ls")
                base += ld
            return base
        if getattr(self, "shadow", False) and sum(hexc(color)) > 600:
            from PIL import ImageFilter
            pad = int(size * 0.6) + 20
            x0, y0 = int(x - pad), int(y - pad)
            x1, y1 = int(x + w + pad), int(y + asc + ld * (len(lines) - 1) + size * 0.4 + pad)
            mk = Image.new("L", (x1 - x0, y1 - y0), 0)
            draw_all(ImageDraw.Draw(mk), x0, y0, 255)
            mk = mk.filter(ImageFilter.GaussianBlur(max(4, size * 0.09))).point(lambda v: int(v * 0.55))
            self.im.paste((0, 0, 0), (x0, y0), mk)
        base = draw_all(self.d, 0, 0, hexc(color))
        bottom = int(base - ld + size * 0.25)
        self.els.append(dict(t="text", g=g, name=name, s=s.replace("\n", "\r"), f=key, sz=size, ld=ld, tr=tr, c=color,
                             r=[int(x), int(y), int(w), int(bottom - y + ld)], j=align))
        return bottom

    def photo(self, img, box, ha="c", va="c"):
        """Contain-fit (never crop). img: dict with path, w, h, _im (loaded)."""
        bx, by, bw, bh = box
        a = img["w"] / img["h"]
        if bw / bh > a: rh, rw = bh, bh * a
        else: rw, rh = bw, bw / a
        rw, rh = int(round(rw)), int(round(rh))
        x = bx if ha == "l" else (bx + bw - rw if ha == "r" else bx + (bw - rw) // 2)
        y = by if va == "t" else (by + bh - rh if va == "b" else by + (bh - rh) // 2)
        src = load(img)
        self.im.paste(src.resize((rw, rh), Image.LANCZOS), (int(x), int(y)))
        self.pi += 1
        self.els.append(dict(t="photo", g=2, id=os.path.basename(img["path"]), path=img["path"],
                             r=[int(x), int(y), rw, rh], i=self.pi, align=ha + va))
        return [int(x), int(y), rw, rh]

_imcache = {}
def load(img):
    p = img["path"]
    if p not in _imcache:
        im = Image.open(p); im = ImageOps.exif_transpose(im); im.load()
        if im.mode != "RGB":
            im = im.convert("RGB")
        # keep memory sane: nothing on a page needs more than 3000 px on the long side
        if max(im.size) > 3200:
            im.thumbnail((3200, 3200), Image.LANCZOS)
        _imcache[p] = im
        if len(_imcache) > 24: _imcache.pop(next(iter(_imcache)))
    return _imcache[p]

def info(path):
    im = Image.open(path)
    im = ImageOps.exif_transpose(im) if im.getexif().get(274, 1) != 1 else im
    w, h = im.size
    return dict(path=path, w=w, h=h, portrait=h >= w)

# ----------------------------------------------------------------------------- page furniture
def footer(c, issue, num, dark=False):
    st = c.st
    col = st["soft"]
    y = H - 150
    c.rule(M, y - 40, W - 2 * M, 2, st["rule"], "Footer rule")
    left = "%s  ·  %s" % (issue["couple"].upper(), issue.get("issue_label", "THE WEDDING ISSUE").upper())
    c.text(left, "label", 28, M, y, 1600, col, tr=st["label_tr"] - 100, g=3, name="Footer")
    c.text("%02d" % num, "head", 44, W - M - 300, y - 10, 300, col, align="r", g=10, name="Page number")

def label(c, s, x, y, w, color=None, align="l", size=30):
    return c.text(s.upper(), "label", size, x, y, w, color or c.st["soft"], tr=c.st["label_tr"], align=align, name="Label")

def hs(c, size):  # headline size per style
    return int(size * c.st["head_scale"])

# ----------------------------------------------------------------------------- templates
def t_cover_gallery(issue, style, img, num=1):
    c = Canvas(style); st = c.st
    mast = issue.get("masthead", "ZAP PHOTOGRAPHY")
    f = font(st["head"], 100)
    size = 100
    while text_w(mast, font(st["head"], size), size, 160) < W - 2 * M - 40 and size < 260: size += 4
    size -= 4
    y = c.text(mast, "head", size, M, 150, W - 2 * M, st["ink"], tr=160, align="c", g=3, name="Masthead")
    label(c, issue.get("issue_label", "The Wedding Issue"), M, y + 40, W - 2 * M, align="c")
    c.rule(M, y + 110, W - 2 * M, 3, st["ink"], "Masthead rule")
    top = y + 170
    bottom_text = 520
    c.photo(img, [M, top, W - 2 * M, H - top - bottom_text], "c", "t")
    yy = H - bottom_text + 70
    yy = c.text(issue["couple"], "headI", hs(c, 150), M, yy, W - 2 * M, st["ink"], align="c", g=4, name="Couple")
    sub = "  ·  ".join([s for s in [issue.get("date"), issue.get("venue")] if s])
    c.text(sub, "body", 40, M, yy + 40, W - 2 * M, st["soft"], align="c", name="Date and venue")
    c.text("Photography by " + issue.get("photographer", "ZAP Photography"), "label", 26, M, H - 120, W - 2 * M, st["soft"],
           tr=200, align="c", g=9, name="Credit")
    return c


# ----------------------------------------------------------------------------- magazine covers
COVER_TEMPLATES = {
    "fashion": "Fashion Monthly",   # giant masthead, couple in front of it, cover lines left
    "haute": "Haute",               # thin wide-spaced masthead, one elegant line, lots of air
    "bold": "Editorial Bold",       # small masthead, couple names as a huge headline at the bottom
    "bridal": "Classic Bridal",     # centred masthead, headline and an 'Inside this issue' list
    "gallery": "Gallery",           # original layout: photo framed on the page, never cropped
}
LIGHT, DARKINK = "F7F3EC", "15110E"
_masks = {}
_rembg = None

MODEL_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net_human_seg.onnx"
MODEL_DIR = os.environ.get("ZMS_MODELS", os.path.join(os.path.expanduser("~"), "ZAP Magazine Studio", "models"))

def _seg_session():
    """U2-Net human segmentation (the model rembg uses), run directly with onnxruntime.
    Downloaded once (176 MB) to ~/ZAP Magazine Studio/models."""
    global _rembg
    if _rembg is not None: return _rembg
    import onnxruntime as ort
    path = os.path.join(MODEL_DIR, "u2net_human_seg.onnx")
    alt = os.path.join(os.path.expanduser("~"), ".u2net", "u2net_human_seg.onnx")
    alt2 = os.path.join(os.path.expanduser("~"), ".rembg", "models", "u2net_human_seg", "u2net_human_seg.onnx")
    for a in (alt, alt2):
        if not os.path.exists(path) and os.path.exists(a): path = a
    if not os.path.exists(path):
        import urllib.request
        os.makedirs(MODEL_DIR, exist_ok=True)
        print("  downloading the person cut-out model (176 MB, once)...", flush=True)
        import ssl, shutil as _sh
        try:
            import certifi; ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx = ssl.create_default_context()
        tmp = path + ".part"
        with urllib.request.urlopen(MODEL_URL, context=ctx, timeout=60) as r, open(tmp, "wb") as f: _sh.copyfileobj(r, f, 1 << 20)
        os.replace(tmp, path)
    _rembg = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    return _rembg

def person_mask(img):
    """Soft mask of the people in a photo (white = person), at the photo's full size."""
    p = img["path"]
    if p in _masks: return _masks[p]
    try:
        import numpy as np
        sess = _seg_session()
    except Exception as e:
        print("  note: person cut-out unavailable (%s). Cover built without the couple in front of the masthead." % e)
        _masks[p] = None; return None
    src = load(img)
    x = np.asarray(src.resize((320, 320), Image.LANCZOS), dtype=np.float32)
    x = x / max(float(x.max()), 1e-6)
    x = (x - np.array([0.485, 0.456, 0.406], dtype=np.float32)) / np.array([0.229, 0.224, 0.225], dtype=np.float32)
    x = x.transpose(2, 0, 1)[None].astype(np.float32)
    out = sess.run(None, {sess.get_inputs()[0].name: x})[0][0, 0]
    mi, ma = float(out.min()), float(out.max())
    out = (out - mi) / max(ma - mi, 1e-6)
    m = Image.fromarray((out * 255).astype("uint8"), "L").resize(src.size, Image.LANCZOS)
    from PIL import ImageFilter
    m = m.point(lambda v: 0 if v < 20 else (255 if v > 235 else v)).filter(ImageFilter.GaussianBlur(1.2))
    _masks[p] = m
    return m

def load_logo(path, color, size_box):
    bw, bh = size_box
    if path.lower().endswith(".svg"):
        try:
            import cairosvg, io
        except ImportError:
            sys.exit("SVG logos need cairosvg (pip install cairosvg), or supply a PNG with transparency.")
        im = Image.open(io.BytesIO(cairosvg.svg2png(url=path, output_width=bw * 2))).convert("RGBA")
    else:
        im = ImageOps.exif_transpose(Image.open(path)).convert("RGBA")
    bb = im.getbbox()
    if bb: im = im.crop(bb)
    s = min(bw / im.width, bh / im.height)
    im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
    if color and color != "original":
        solid = Image.new("RGBA", im.size, hexc(color) + (255,)); solid.putalpha(im.getchannel("A")); im = solid
    return im

def cover_cfg(issue):
    cv = issue.get("cover", {})
    m = cv.get("masthead", issue.get("masthead", "ZAP PHOTOGRAPHY"))
    if isinstance(m, str): m = {"text": m}
    return dict(template=cv.get("template", "fashion"), fit=cv.get("fit", "fill"), focus=cv.get("focus"),
                heads_over=cv.get("heads_over", True), mast=m,
                tagline=cv.get("tagline", issue.get("issue_label", "The Wedding Issue")),
                lines=cv.get("lines") or [ch["title"] for ch in issue.get("chapters", [])][:3],
                ink=cv.get("ink", "auto"))

def place_cover_photo(c, img, fit, focus, want_head_y=None):
    """Lays the cover photo on the page. fill = fills the page (crops the overflow, nothing else touched);
    border = whole photo, contain-fitted inside a thin border. Returns geometry for the cut-out."""
    iw, ih = img["w"], img["h"]
    if fit == "fill":
        s = max(W / iw, H / ih); rw, rh = int(math.ceil(iw * s)), int(math.ceil(ih * s))
        if focus: fx, fy = focus
        else: fx, fy = 0.5, 0.3
        x = int(round((W - rw) * fx)); y = int(round((H - rh) * fy))
        if want_head_y is not None and not focus and rh > H:
            m = person_mask(img)
            if m is not None:
                col = m.resize((max(1, rw // 8), max(1, rh // 8))).point(lambda v: 255 if v > 128 else 0)
                bb = col.getbbox()
                if bb: y = max(H - rh, min(0, int(want_head_y - bb[1] * 8)))
        box = [x, y, rw, rh]
    else:
        b = 80
        bw_, bh_ = W - 2 * b, H - 2 * b
        a = iw / ih
        if bw_ / bh_ > a: rh, rw = bh_, int(round(bh_ * a))
        else: rw, rh = bw_, int(round(bw_ / a))
        box = [(W - rw) // 2, (H - rh) // 2, rw, rh]
    x, y, rw, rh = box
    src = load(img).resize((rw, rh), Image.LANCZOS)
    c.im.paste(src, (x, y))
    c.pi += 1
    c.els.append(dict(t="photo", g=2, id=os.path.basename(img["path"]), path=img["path"], r=[x, y, rw, rh], i=c.pi, align="cc"))
    trim = None
    if fit == "fill":
        trim = dict(left=round(-x / rw * 100, 1), right=round((rw + x - W) / rw * 100, 1),
                    top=round(-y / rh * 100, 1), bottom=round((rh + y - H) / rh * 100, 1))
    return dict(box=box, src=src, trim=trim)

def ink_for(c, region, mode):
    if mode == "light": return LIGHT
    if mode == "dark": return DARKINK
    if mode not in ("auto", None): return mode
    x0, y0, x1, y1 = [int(v) for v in region]
    x0, y0 = max(0, x0), max(0, y0); x1, y1 = min(W, x1), min(H, y1)
    lum = sum(ImageOps.grayscale(c.im.crop((x0, y0, x1, y1)).resize((32, 32))).get_flattened_data()) / 1024.0
    return DARKINK if lum > 150 else LIGHT

def fit_size(s, key, st, width, tr, lo=60, hi=900):
    size = hi
    while size > lo and text_w(s, font(st[key], size), size, tr) > width: size -= 4
    return size

def draw_masthead(c, cfg, box, align, tr, ink, out_assets):
    """box = [x, y, w, maxh]. Returns the drawn bounding box [x0, y0, x1, y1]."""
    x, y, w, mh = box; st = c.st; m = cfg["mast"]
    if m.get("logo"):
        col = m.get("color", "original")
        col = {"white": "FFFFFF", "black": "111111", "gold": st["accent"] if st["accent"] != "111111" else "B79A66",
               "auto": ink, "ink": ink}.get(col, col)
        lg = load_logo(m["logo"], col, (w, mh))
        lx = x if align == "l" else (x + w - lg.width if align == "r" else x + (w - lg.width) // 2)
        c.im.paste(lg, (lx, y), lg)
        fp = None
        if out_assets:
            os.makedirs(out_assets, exist_ok=True)
            fp = os.path.join(out_assets, "cover_logo.png"); lg.save(fp)
        c.pi += 1
        c.els.append(dict(t="photo", g=3, id="Masthead logo", path=fp or m["logo"], r=[lx, y, lg.width, lg.height], i=c.pi, align="cc"))
        return [lx, y, lx + lg.width, y + lg.height]
    s = m.get("text", "ZAP")
    key = m.get("font", "head")
    size = min(fit_size(s, key, st, w, tr), int(mh))
    f = font(st[key], size)
    asc = f.getmetrics()[0]
    cap = f.getbbox("H")[1]                    # space above cap height inside the ascent
    top = y - cap                              # so caps start exactly at y
    bottom = c.text(s, key, size, x, top, w, ink, lead=1.0, tr=tr, align=align, g=3, name="Masthead")
    lw = text_w(s, f, size, tr)
    lx = x if align == "l" else (x + w - lw if align == "r" else x + (w - lw) / 2)
    bb = f.getbbox(s)
    return [int(lx) - 10, y - 10, int(lx + lw) + 10, top + asc + max(0, bb[3] - asc) + 10]

def heads_over(c, cfg, geo, img, region, out_assets):
    """Puts the couple back in front of the masthead: copies the photo's own pixels, only where people are,
    only inside the masthead area. The photo itself is not changed."""
    if not cfg["heads_over"]: return
    m = person_mask(img)
    if m is None: return
    x, y, rw, rh = geo["box"]
    pm = Image.new("L", (W, H), 0); pm.paste(m.resize((rw, rh), Image.LANCZOS), (x, y))
    pp = Image.new("RGB", (W, H)); pp.paste(geo["src"], (x, y))
    x0, y0, x1, y1 = [int(v) for v in region]; x0, y0 = max(0, x0), max(0, y0); x1, y1 = min(W, x1), min(H, y1)
    if x1 <= x0 or y1 <= y0: return
    msk = pm.crop((x0, y0, x1, y1))
    if not msk.getbbox(): return
    c.im.paste(pp.crop((x0, y0, x1, y1)), (x0, y0), msk)
    fp = None
    if out_assets:
        os.makedirs(out_assets, exist_ok=True)
        cut = pp.crop((x0, y0, x1, y1)).convert("RGBA"); cut.putalpha(msk)
        fp = os.path.join(out_assets, "cover_couple_cutout.png"); cut.save(fp)
    c.pi += 1
    c.els.append(dict(t="photo", g=4, id="Couple in front of masthead (cut-out)", path=fp or img["path"],
                      r=[x0, y0, x1 - x0, y1 - y0], i=c.pi, align="cc"))

def t_cover(issue, style, img, num=1, out_assets=None):
    cfg = cover_cfg(issue)
    tpl = cfg["template"]
    if tpl == "gallery": return t_cover_gallery(issue, style, img, num)
    if tpl not in COVER_TEMPLATES: sys.exit("Unknown cover template: %s (choose from %s)" % (tpl, ", ".join(COVER_TEMPLATES)))
    c = Canvas(style); st = c.st; c.shadow = issue.get("cover", {}).get("shadow", True)
    couple = issue["couple"]; ink_mode = cfg["ink"]
    datev = "  ·  ".join([s for s in [issue.get("date"), issue.get("venue")] if s])
    credit = "Photography by " + issue.get("photographer", "ZAP Photography")
    # where the photo sits decides the text area (border mode keeps all text on the photo)
    want = 120 + 640 * 0.35 if tpl == "fashion" else None
    geo = place_cover_photo(c, img, cfg["fit"], cfg["focus"], want_head_y=want)
    c.cover_trim = geo["trim"]
    px_, py_, pw_, ph_ = geo["box"]
    if cfg["fit"] == "border":
        L0, L1, T0, B0 = px_ + 100, px_ + pw_ - 100, py_ + 60, py_ + ph_ - 40
    else:
        L0, L1, T0, B0 = M, W - M, 0, H
    CW = L1 - L0
    mtxt = cfg["mast"].get("text", "")
    if tpl == "fashion":
        mbox = [L0 - 70, T0 + 120, CW + 140, 640]; mtr = 0; malign = "c"
    elif tpl == "haute":
        mbox = [L0 + 60, T0 + 190, CW - 120, 300]; mtr = 420 if len(mtxt) <= 8 else 90; malign = "c"
    elif tpl == "bold":
        mbox = [L0, T0 + 150, min(1150, CW // 2), 260]; mtr = 60 if len(mtxt) <= 8 else 10; malign = "l"
    else:
        mbox = [L0 + 150, T0 + 170, CW - 300, 360]; mtr = 140 if len(mtxt) <= 8 else 40; malign = "c"
    if tpl == "bold" and len(mtxt) > 8: mbox[2] = int(CW * 0.62)
    ink = ink_for(c, [mbox[0], mbox[1], mbox[0] + mbox[2], mbox[1] + mbox[3]], ink_mode)
    mb = draw_masthead(c, cfg, mbox, malign, mtr, ink, out_assets)
    region = [mb[0] - 40, mb[1] - 40, mb[2] + 40, mb[3] + 30]
    tag = cfg["tagline"]
    if tpl == "fashion":
        if tag: c.text(tag.upper(), "label", 36, L0, mb[3] + 36, CW, ink, tr=420, align="c", g=4, name="Tagline")
        lines = cfg["lines"]
        lk = ink_for(c, [L0, 1150, L0 + 760, 1150 + 260 * len(lines)], ink_mode)
        yy = 1180
        for i, ln in enumerate(lines):
            kick, head = (ln if isinstance(ln, (list, tuple)) else ("", ln))
            if kick: yy = c.text(kick.upper(), "label", 34, L0, yy, 760, lk, tr=360, g=5, name="Cover line kicker") + 18
            yy = c.text(head, "headI", hs(c, 86), L0, yy, 760, lk, lead=1.08, g=5, name="Cover line %d" % (i + 1)) + 70
        nb = ink_for(c, [L0, B0 - 720, L1, B0 - 160], ink_mode)
        ns = min(fit_size(couple, "headI", st, CW, 0), 230)
        yy = c.text(couple, "headI", ns, L0, B0 - 340 - ns, CW, nb, lead=1.0, align="l", g=4, name="Couple")
        if datev: c.text(datev.upper(), "label", 36, L0, yy + 34, CW, nb, tr=300, g=5, name="Date and venue")
        c.text(credit, "label", 28, L0, B0 - 130, CW, nb, tr=220, align="r", g=9, name="Credit")
    elif tpl == "haute":
        if tag: c.text(tag.upper(), "label", 34, L0, mb[3] + 40, CW, ink, tr=520, align="c", g=4, name="Tagline")
        nb = ink_for(c, [L0, B0 - 620, L1, B0 - 180], ink_mode)
        ns = min(fit_size(couple, "headI", st, CW - 200, 0), hs(c, 150))
        yy = c.text(couple, "headI", ns, L0, B0 - 300 - ns, CW, nb, lead=1.0, align="c", g=4, name="Couple")
        if datev: c.text(datev.upper(), "label", 34, L0, yy + 34, CW, nb, tr=420, align="c", g=5, name="Date and venue")
        c.text(credit, "label", 28, L0, B0 - 120, CW, nb, tr=260, align="c", g=9, name="Credit")
    elif tpl == "bold":
        rk = ink_for(c, [L1 - 700, 150, L1, 380], ink_mode)
        if tag: c.text(tag.upper(), "label", 34, L1 - 700, mbox[1] + 10, 700, rk, tr=360, align="r", g=4, name="Tagline")
        if issue.get("date"): c.text(issue["date"].upper(), "label", 34, L1 - 700, mbox[1] + 70, 700, rk, tr=360, align="r", g=5, name="Date")
        names = couple.upper()
        nb = ink_for(c, [L0, B0 - 1000, L1, B0 - 200], ink_mode)
        ns = fit_size(names, "head", st, CW, 20, hi=420)
        parts = [names]
        if ns < 230 and " & " in names:
            a, b = names.split(" & ", 1); parts = [a + " &", b]
            ns = min(fit_size(parts[0], "head", st, CW, 20, hi=420), fit_size(parts[1], "head", st, CW, 20, hi=420))
        top = B0 - 330 - int(ns * 0.92) * len(parts)
        for i, ptxt in enumerate(parts):
            c.text(ptxt, "head", ns, L0, top + i * int(ns * 0.92), CW, nb, lead=1.0, tr=20, g=4, name="Couple %d" % (i + 1))
        if issue.get("venue"): c.text(issue["venue"].upper(), "label", 36, L0, B0 - 250, CW, nb, tr=320, g=5, name="Venue")
        c.text(credit, "label", 28, L0, B0 - 250, CW, nb, tr=220, align="r", g=9, name="Credit")
        lines = cfg["lines"]
        if lines:
            lk = ink_for(c, [L0, 1100, L0 + 640, 1100 + 150 * len(lines)], ink_mode)
            yy = 1100
            c.rule(L0, yy, 120, 5, lk, "Cover lines rule"); yy += 50
            for i, ln in enumerate(lines):
                head = ln[1] if isinstance(ln, (list, tuple)) else ln
                yy = c.text(head.upper(), "label", 40, L0, yy, 680, lk, tr=260, g=5, name="Cover line %d" % (i + 1)) + 40
    else:  # bridal
        if tag: c.text(tag.upper(), "label", 36, L0, mb[3] + 40, CW, ink, tr=440, align="c", g=4, name="Tagline")
        nb = ink_for(c, [L0, B0 - 820, L1, B0 - 160], ink_mode)
        ns = min(fit_size(couple, "headI", st, CW - 300, 0), hs(c, 170))
        yy = c.text(couple, "headI", ns, L0, B0 - 640 - ns, CW, nb, lead=1.0, align="c", g=4, name="Couple")
        if datev: yy = c.text(datev, "body", 40, L0, yy + 30, CW, nb, align="c", g=5, name="Date and venue")
        if cfg["lines"]:
            heads = [ln[1] if isinstance(ln, (list, tuple)) else ln for ln in cfg["lines"]]
            c.rule(W // 2 - 60, yy + 60, 120, 3, nb, "Inside rule")
            yy = c.text("INSIDE THIS ISSUE", "label", 32, L0, yy + 110, CW, nb, tr=420, align="c", g=5, name="Inside label")
            c.text("   ·   ".join(heads), "headI", hs(c, 52), L0, yy + 26, CW, nb, align="c", g=5, name="Inside list")
        c.text(credit, "label", 28, L0, B0 - 120, CW, nb, tr=260, align="c", g=9, name="Credit")
    heads_over(c, cfg, geo, img, region, out_assets)
    return c

def t_opening(issue, style, num):
    c = Canvas(style); st = c.st; op = issue["opening"]
    label(c, op.get("label", "The Story"), M, 300, 1200)
    y = c.text(op["title"], "head", hs(c, 140), M, 380, W - 2 * M, st["ink"], lead=1.08, g=4, name="Headline")
    c.rule(M, y + 70, 140, 4, st["accent"], "Title rule")
    y += 140
    if op.get("standfirst"):
        y = c.text(op["standfirst"], "headI", hs(c, 64), M, y + 30, W - 2 * M - 200, st["ink"], lead=1.3, g=4, name="Standfirst") + 40
    y0 = y + 90
    # left column: the facts
    yy = label(c, "The couple", M, y0, 520)
    yy = c.text(issue["couple"], "headI", hs(c, 60), M, yy + 20, 520, st["ink"], lead=1.15, g=9, name="Couple")
    for lab, val in (("Date", issue.get("date")), ("Venue", issue.get("venue"))):
        if val:
            yy = label(c, lab, M, yy + 70, 520)
            yy = c.text(val, "body", 38, M, yy + 18, 520, st["ink"], lead=1.35, g=9, name=lab)
    yy = label(c, "Photography", M, yy + 70, 520)
    c.text(issue.get("photographer", "ZAP Photography"), "body", 38, M, yy + 18, 520, st["ink"], g=9, name="Photographer")
    # right column: the story, sized to fit the page
    paras = [p for p in op["body"] if p]; x = 840; w = W - M - 840; limit = H - 280
    for size in (54, 50, 46, 43, 40, 38):
        h = sum(_measure(c, p, "body", size, w, 1.55) + int(size * 1.1) for p in paras)
        if y0 + h <= limit: break
    rest = _columns(c, paras, [(x, w)], y0, limit, size=size, lead=1.55)
    if rest: print("  ! opening text runs long; %d paragraph(s) left out" % len(rest), file=sys.stderr)
    footer(c, issue, num)
    return c

def to_roman(n: int) -> str:
    out = ""
    for v, r in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= v: out += r; n -= v
    return out

def t_divider(issue, style, ch, idx, img, num):
    dark = DARK.get(style, False)
    st = STYLES[style]
    c = Canvas(style, bg=st["alt"])
    ink = st["ink"]; soft = st["soft"]
    roman = to_roman(idx + 1)
    if img["portrait"]:
        c.photo(img, [960, 0, W - 960, H], "r", "c")
        x, w = M, 960 - M - 100
        label(c, "Chapter", x, 360, w, soft)
        y = c.text(roman, "head", hs(c, 300), x - 6, 400, w, st["accent"], lead=1.0, g=5, name="Chapter numeral")
        y = c.text(ch["title"], "head", hs(c, 110), x, y + 60, w, ink, lead=1.08, g=4, name="Chapter title")
        c.rule(x, y + 60, 120, 4, st["accent"], "Chapter rule")
        c.text(ch.get("intro", ""), "body", 48, x, y + 130, w, soft, lead=1.55, name="Chapter introduction")
        c.text("%02d" % num, "head", 44, x, H - 160, 300, soft, g=10, name="Page number")
    else:
        c.photo(img, [0, 0, W, 1900], "c", "t")
        y = 2020
        label(c, "Chapter " + roman, M, y, 900, st["accent"])
        y = c.text(ch["title"], "head", hs(c, 120), M, y + 60, W - 2 * M, ink, lead=1.08, g=4, name="Chapter title")
        c.text(ch.get("intro", ""), "body", 44, M, y + 50, W - 2 * M, soft, lead=1.5, name="Chapter introduction")
        c.text("%02d" % num, "head", 44, W - M - 300, H - 160, 300, soft, align="r", g=10, name="Page number")
    return c

def caption_block(c, cap, x, y, w, align="l", size=60):
    if not cap: return y
    return c.text(cap, "headI", hs(c, size), x, y, w, c.st["ink"], lead=1.35, align=align, g=6, name="Caption")

def t_hero(issue, style, it, num):
    """Single portrait photo, centred, caption below."""
    c = Canvas(style)
    img = it["imgs"][0]
    cap_h = 420 if it.get("caption") else 160
    r = c.photo(img, [M, M, W - 2 * M, H - M - cap_h - 140], "c", "t")
    caption_block(c, it.get("caption"), M + 120, r[1] + r[3] + 70, W - 2 * M - 240, "c")
    footer(c, issue, num)
    return c

def t_side(issue, style, it, num, side):
    """Portrait photo bleeding to one side, caption in the side column."""
    c = Canvas(style, bg=STYLES[style]["alt"])
    img = it["imgs"][0]
    box = [0, 0, W - 620, H] if side == "l" else [620, 0, W - 620, H]
    r = c.photo(img, box, side, "c")
    if side == "l": cx = r[0] + r[2] + 80; cw = W - cx - 110
    else: cx = 110; cw = r[0] - 80 - 110
    if cw > 260:
        y = label(c, it.get("chapter_title", ""), cx, 300, cw)
        caption_block(c, it.get("caption"), cx, y + 60, cw, "l", 54)
        c.text("%02d" % num, "head", 44, cx, H - 160, cw, c.st["soft"], g=10, name="Page number")
    else:  # photo too wide for a side column: fall back to hero layout
        return t_hero(issue, style, it, num)
    return c

def t_land(issue, style, it, num):
    """One landscape photo at full width, caption below."""
    c = Canvas(style)
    img = it["imgs"][0]
    label(c, it.get("chapter_title", ""), M, 260, W - 2 * M)
    r = c.photo(img, [0, 380, W, 1900], "c", "t")
    caption_block(c, it.get("caption"), M, r[1] + r[3] + 110, 1700, "l", 62)
    footer(c, issue, num)
    return c

def t_duo(issue, style, it, num):
    c = Canvas(style)
    a, b = it["imgs"][:2]
    g = 60
    if a["portrait"] and b["portrait"]:
        bw = (W - 2 * M - g) // 2
        ph = min(2200, max(bw / (a["w"] / a["h"]), bw / (b["w"] / b["h"])))
        top = int(max(220, (H - 260 - ph - 300) / 2))
        r1 = c.photo(a, [M, top, bw, int(ph)], "c", "c")
        r2 = c.photo(b, [M + bw + g, top, bw, int(ph)], "c", "c")
        y = max(r1[1] + r1[3], r2[1] + r2[3]) + 90
    elif not a["portrait"] and not b["portrait"]:
        bh = (H - 300 - 700 - g) // 2
        r1 = c.photo(a, [M, 260, W - 2 * M, bh], "c", "t")
        r2 = c.photo(b, [M, 260 + bh + g, W - 2 * M, bh], "c", "t")
        y = r2[1] + r2[3] + 90
    else:  # mixed: portrait left, landscape right stacked over caption
        p, l = (a, b) if a["portrait"] else (b, a)
        r1 = c.photo(p, [M, 300, 1150, 2200], "l", "t")
        r2 = c.photo(l, [M + 1150 + g, 300, W - 2 * M - 1150 - g, 1200], "c", "t")
        caption_block(c, it.get("caption"), r2[0], r2[1] + r2[3] + 80, r2[2], "l", 56)
        footer(c, issue, num)
        return c
    caption_block(c, it.get("caption"), M + 160, y, W - 2 * M - 320, "c", 58)
    footer(c, issue, num)
    return c

def t_grid(issue, style, it, num):
    """3-4 detail photos in a grid, caption at the bottom."""
    c = Canvas(style)
    imgs = it["imgs"][:4]
    label(c, it.get("chapter_title", "The details"), M, 230, W - 2 * M, align="c")
    g = 50; top = 330; bottom = 520 if it.get("caption") else 300
    gw = (W - 2 * M - g) // 2; gh = (H - top - bottom - g) // 2
    cells = [[M, top, gw, gh], [M + gw + g, top, gw, gh], [M, top + gh + g, gw, gh], [M + gw + g, top + gh + g, gw, gh]]
    if len(imgs) == 3:
        cells = [[M, top, gw, gh * 2 + g], [M + gw + g, top, gw, gh], [M + gw + g, top + gh + g, gw, gh]]
    for im_, cell in zip(imgs, cells):
        c.photo(im_, cell, "c", "c")
    caption_block(c, it.get("caption"), M + 160, H - bottom + 60, W - 2 * M - 320, "c", 54)
    footer(c, issue, num)
    return c

# ----------------------------------------------------------------------------- reading pages (feature story)
def _measure(c, s, key, size, w, lead):
    f = font(c.st[key], size)
    return len(wrap(s, f, size, 0, w)) * int(size * lead)

def _columns(c, paras, cols, y0, y1, size=46, lead=1.62, key="body", color=None, name="Story"):
    """Places whole paragraphs into columns (left to right), balancing their heights. Returns paragraphs that did not fit."""
    rest = list(paras); gap = int(size * 0.9)
    hs_ = [_measure(c, p, key, size, cols[0][1], lead) + gap for p in rest]
    target = sum(hs_) / max(1, len(cols))
    for ci, (x, w) in enumerate(cols):
        y = y0; block = []
        while rest:
            h = _measure(c, rest[0], key, size, w, lead)
            if block and y + h > y1: break
            if not block and y + h > y1 and ci < len(cols) - 1: break
            if block and ci < len(cols) - 1 and (y - y0) + h / 2 > target: break   # balance the columns
            block.append(rest.pop(0)); y += h + gap
        if block:
            c.text("\n\n".join(block), key, size, x, y0, w, color or c.st["ink"], lead=lead, g=6, name=f"{name} column {ci + 1}")
    return rest

def t_feature(issue, style, f, num):
    """A story page: photo on one side, a column of narrative text on the other."""
    st = STYLES[style]
    c = Canvas(style)
    img = f["img"]; paras = [p for p in f.get("body", []) if p]
    side = f.get("side", "l")
    if img is None:   # text only
        y = label(c, f.get("label", ""), M, 300, W - 2 * M, st["soft"])
        if f.get("title"): y = c.text(f["title"], "head", hs(c, 110), M, y + 50, W - 2 * M, st["ink"], lead=1.1, g=4, name="Feature title")
        c.rule(M, y + 60, 140, 4, st["accent"], "Feature rule")
        cw = (W - 2 * M - 110) // 2
        _columns(c, paras, [(M, cw), (M + cw + 110, cw)], y + 170, H - 260, size=46, lead=1.62)
        footer(c, issue, num); return c
    if img["portrait"]:
        box = [0, 0, 1180, H] if side == "l" else [W - 1180, 0, 1180, H]
        r = c.photo(img, box, side, "c")
        x = (r[0] + r[2] + 110) if side == "l" else 120
        w = (W - 120 - x) if side == "l" else (r[0] - 110 - 120)
        y = label(c, f.get("label", ""), x, 300, w, st["soft"])
        if f.get("title"):
            y = c.text(f["title"], "head", hs(c, 84), x, y + 50, w, st["ink"], lead=1.12, g=4, name="Feature title")
            c.rule(x, y + 50, 110, 4, st["accent"], "Feature rule"); y += 110
        else:
            y += 70
        rest = _columns(c, paras, [(x, w)], y, H - 300, size=44, lead=1.62)
        if rest: print("  ! feature text runs long; %d paragraph(s) left out" % len(rest), file=sys.stderr)
        c.text("%02d" % num, "head", 44, x, H - 160, w, st["soft"], g=10, name="Page number")
    else:
        r = c.photo(img, [0, 0, W, 1450], "c", "t")
        y = r[1] + r[3] + 110
        y = label(c, f.get("label", ""), M, y, W - 2 * M, st["soft"])
        if f.get("title"):
            y = c.text(f["title"], "head", hs(c, 84), M, y + 40, W - 2 * M, st["ink"], lead=1.12, g=4, name="Feature title") + 20
        cw = (W - 2 * M - 110) // 2
        rest = _columns(c, paras, [(M, cw), (M + cw + 110, cw)], y + 60, H - 260, size=42, lead=1.6)
        if rest: print("  ! feature text runs long; %d paragraph(s) left out" % len(rest), file=sys.stderr)
        footer(c, issue, num)
    return c

def t_quote(issue, style, q, num):
    """A pull quote in the couple's own words, large, with an optional photo."""
    st = STYLES[style]
    c = Canvas(style, bg=st["alt"])
    img = q.get("img")
    text = "\u201c" + q["text"].strip().strip('"\u201c\u201d') + "\u201d"
    size = hs(c, 104) if len(text) < 140 else hs(c, 86)
    hq = _measure(c, text, "headI", size, W - 2 * M - 240, 1.3)
    if img:
        y = 330
        y = c.text(text, "headI", size, M + 120, y, W - 2 * M - 240, st["ink"], lead=1.3, align="c", g=4, name="Pull quote")
        if q.get("who"): y = label(c, q["who"], M, y + 60, W - 2 * M, st["accent"], "c")
        top = y + 120
        if H - 200 - top > 700: c.photo(img, [M, top, W - 2 * M, H - 200 - top], "c", "c")
    else:
        y = (H - hq) // 2 - 80
        c.rule(W // 2 - 60, y - 120, 120, 4, st["accent"], "Quote rule")
        y = c.text(text, "headI", size, M + 120, y, W - 2 * M - 240, st["ink"], lead=1.3, align="c", g=4, name="Pull quote")
        if q.get("who"): label(c, q["who"], M, y + 70, W - 2 * M, st["accent"], "c")
    c.text("%02d" % num, "head", 44, W // 2 - 150, H - 160, 300, st["soft"], align="c", g=10, name="Page number")
    return c

def t_qa(issue, style, qa, num):
    """'In their words': the couple's answers, as a short Q and A."""
    st = STYLES[style]
    c = Canvas(style)
    y = label(c, qa.get("label", "In their words"), M, 300, W - 2 * M, st["soft"])
    y = c.text(qa.get("title") or "In Their Words", "head", hs(c, 120), M, y + 50, W - 2 * M, st["ink"], lead=1.08, g=4, name="Headline")
    c.rule(M, y + 60, 140, 4, st["accent"], "Title rule")
    pairs = qa.get("pairs", [])
    y0 = y + 170
    few = len(pairs) <= 3 and sum(len(a) for _, a in pairs) < 700
    if few:   # a short page: one generous column
        cols = [(M, W - 2 * M - 300)]; asz, qsz = 54, 34
    else:
        cw = (W - 2 * M - 120) // 2; cols = [(M, cw), (M + cw + 120, cw)]; asz, qsz = 42, 30
    ci = 0; yy = y0
    for i, (q_, a) in enumerate(pairs):
        x, w = cols[ci]
        need = _measure(c, q_.upper(), "label", qsz, w, 1.5) + _measure(c, a, "body", asz, w, 1.6) + 140
        if yy + need > H - 260 and ci < len(cols) - 1: ci += 1; yy = y0; x, w = cols[ci]
        elif yy + need > H - 260: print("  ! In their words runs long; answers left out", file=sys.stderr); break
        yy = c.text(q_.upper(), "label", qsz, x, yy, w, st["accent"], lead=1.5, tr=st["label_tr"], g=5, name=f"Question {i + 1}")
        yy = c.text(a, "body" if not few else "headI", asz if not few else hs(c, 62), x, yy + 30, w, st["ink"], lead=1.5, g=6, name=f"Answer {i + 1}") + 110
    footer(c, issue, num)
    return c

def t_closing(issue, style, num):
    st = STYLES[style]; cl = issue["closing"]
    c = Canvas(style, bg=st["closing_bg"])
    ink = st["closing_ink"]; soft = "BFB3A3" if style != "classic" else st["soft"]
    y = label(c, cl.get("label", "With love"), M, 520, W - 2 * M, soft, "c")
    y = c.text(cl["title"], "headI", hs(c, 140), M, y + 60, W - 2 * M, ink, lead=1.1, align="c", g=4, name="Headline")
    c.rule(W // 2 - 70, y + 70, 140, 4, st["accent"], "Title rule")
    y += 170
    for p in cl.get("body", []):
        y = c.text(p, "body", 52, 420, y, W - 840, soft, lead=1.6, align="c", g=5, name="Closing text") + 50
    y = max(y + 120, 1900)
    for lab, val in cl.get("credits", []):
        y = label(c, lab, M, y, W - 2 * M, st["accent"], "c", 28)
        y = c.text(val, "head", hs(c, 64), M, y + 26, W - 2 * M, ink, align="c", g=9, name=lab) + 60
    c.text("%02d" % num, "head", 44, W // 2 - 150, H - 160, 300, soft, align="c", g=10, name="Page number")
    return c

# ----------------------------------------------------------------------------- pagination
def resolve(issue, base):
    def r(p):
        q = p if os.path.isabs(p) else os.path.join(base, p)
        if not os.path.exists(q): sys.exit("Missing image: " + q)
        return info(q)
    issue = copy.deepcopy(issue)
    issue["_cover"] = r(issue["cover"]["image"])
    if issue.get("note", {}).get("body"): issue["note"]["img"] = r(issue["note"]["image"]) if issue["note"].get("image") else None
    for ch in issue["chapters"]:
        ch["_features"] = [dict(f, img=r(f["image"]), label=f.get("label") or ch["title"]) for f in ch.get("features", []) if f.get("image") and f.get("body")]
        ch["_quotes"] = [dict(q, img=r(q["image"]) if q.get("image") else None) for q in ch.get("quotes", []) if q.get("text")]
        ch["_opener"] = r(ch["opener"])
        for it in ch["items"]:
            files = it.get("images") or [it["image"]]
            it["imgs"] = [r(f) for f in files]
            it["chapter_title"] = ch["title"]
    return issue

def plan_pages(issue):
    """Returns list of (kind, payload). Layout varies automatically for rhythm. Story pages (feature, quote)
    are spread through each chapter; 'In their words' follows the opening; the photographer's note precedes the closing."""
    pages = [("cover", None), ("opening", None)]
    if issue.get("qa", {}).get("pairs"): pages.append(("qa", issue["qa"]))
    side = "l"; fside = "r"
    for ci, ch in enumerate(issue["chapters"]):
        pages.append(("divider", (ci, ch)))
        seq = []
        for k, it in enumerate(ch["items"]):
            n = len(it["imgs"])
            if n >= 3: seq.append(("grid", it))
            elif n == 2: seq.append(("duo", it))
            elif not it["imgs"][0]["portrait"]: seq.append(("land", it))
            else:
                lay = it.get("layout")
                if lay == "hero" or (lay is None and k % 3 == 0): seq.append(("hero", it))
                else:
                    seq.append(("side", (it, side))); side = "r" if side == "l" else "l"
        feats = []
        for f in ch.get("_features", []):
            feats.append(("feature", dict(f, side=fside))); fside = "l" if fside == "r" else "r"
        qs = [("quote", q) for q in ch.get("_quotes", [])]
        # the chapter's story opens it (right after the chapter page); further story pages and quotes are spread through it
        head = [feats.pop(0)] if feats else []
        mix = []
        while feats or qs:
            if qs: mix.append(qs.pop(0))
            if feats: mix.append(feats.pop(0))
        if mix:
            step_ = (len(seq) + 1) / (len(mix) + 1)
            for j, pg in enumerate(mix):
                pos = min(len(seq), int(round(step_ * (j + 1))) + j)
                seq.insert(pos, pg)
        seq = head + seq
        pages += seq
    if issue.get("note", {}).get("body"): pages.append(("feature", dict(issue["note"], side="l")))
    pages.append(("closing", None))
    return pages

def render_page(issue, style, kind, payload, num):
    if kind == "cover": return t_cover(issue, style, issue["_cover"], num, issue.get("_assets"))
    if kind == "opening": return t_opening(issue, style, num)
    if kind == "divider": ci, ch = payload; return t_divider(issue, style, ch, ci, ch["_opener"], num)
    if kind == "hero": return t_hero(issue, style, payload, num)
    if kind == "side": it, sd = payload; return t_side(issue, style, it, num, sd)
    if kind == "land": return t_land(issue, style, payload, num)
    if kind == "duo": return t_duo(issue, style, payload, num)
    if kind == "grid": return t_grid(issue, style, payload, num)
    if kind == "feature": return t_feature(issue, style, payload, num)
    if kind == "quote": return t_quote(issue, style, payload, num)
    if kind == "qa": return t_qa(issue, style, payload, num)
    if kind == "closing": return t_closing(issue, style, num)
    raise ValueError(kind)

# ----------------------------------------------------------------------------- outputs
def safe(s):
    import re
    return re.sub(r"_+", "_", "".join(ch if ch.isalnum() else "_" for ch in s.replace("&", " and "))).strip("_")

def jpegs_to_pdf(files, out, wpt, hpt, title="", author=""):
    """Writes a PDF with one page per JPEG, embedding the JPEG data unchanged (no re-compression)."""
    def pdfstr(t):
        return "(" + "".join("\\" + ch if ch in "()\\" else ch for ch in t.encode("latin-1", "replace").decode("latin-1")) + ")"
    objs = []
    def add(b): objs.append(b); return len(objs)
    page_ids, kids_pos = [], add(b"")      # placeholder for Pages
    for fp in files:
        data = open(fp, "rb").read()
        with Image.open(fp) as im: iw, ih = im.size; mode = im.mode
        cs = "/DeviceGray" if mode == "L" else ("/DeviceCMYK" if mode == "CMYK" else "/DeviceRGB")
        img = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n"
                  % (iw, ih, cs.encode(), len(data)) + data + b"\nendstream")
        content = b"q %.2f 0 0 %.2f 0 0 cm /Im0 Do Q" % (wpt, hpt)
        cid = add(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        page_ids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %.2f %.2f] /Resources << /XObject << /Im0 %d 0 R >> >> /Contents %d 0 R >>"
                            % (kids_pos, wpt, hpt, img, cid)))
    objs[kids_pos - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % i for i in page_ids), len(page_ids))
    cat = add(b"<< /Type /Catalog /Pages %d 0 R >>" % kids_pos)
    info = add(("<< /Title %s /Author %s /Producer (ZAP Magazine Studio) >>" % (pdfstr(title), pdfstr(author))).encode("latin-1"))
    with open(out, "wb") as f:
        f.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offs = []
        for i, b in enumerate(objs, 1):
            offs.append(f.tell()); f.write(b"%d 0 obj\n" % i + b + b"\nendobj\n")
        x = f.tell()
        f.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1))
        for o in offs: f.write(b"%010d 00000 n \n" % o)
        f.write(b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, cat, info, x))

def build(args):
    issue = json.load(open(args.issue))
    base = os.path.dirname(os.path.abspath(args.issue))
    style = args.style or issue.get("style", "classic")
    iss = resolve(issue, base)
    pages = plan_pages(iss)
    out = os.path.abspath(args.out); os.makedirs(out, exist_ok=True)
    if args.psd: iss["_assets"] = os.path.join(out, "psd", "cover_assets")
    pdir = os.path.join(out, "_pages"); os.makedirs(pdir, exist_ok=True)
    print("Issue: %s  |  style: %s  |  %d pages" % (iss["couple"], STYLES[style]["name"], len(pages)))
    spec_pages, files = [], []
    for i, (kind, payload) in enumerate(pages, 1):
        c = render_page(iss, style, kind, payload, i)
        fp = os.path.join(pdir, "p%02d.jpg" % i)
        c.im.save(fp, quality=95, subsampling=0, dpi=(300, 300))
        files.append(fp)
        spec_pages.append(dict(num=i, kind=kind, els=c.els))
        print("  page %02d  %s" % (i, kind))
        if kind == "cover" and getattr(c, "cover_trim", None):
            t = c.cover_trim
            print("    cover fill trims the photo: top %.1f%%, bottom %.1f%%, left %.1f%%, right %.1f%%" % (t["top"], t["bottom"], t["left"], t["right"]))
    name = safe(iss["couple"]) + "_" + safe(iss.get("issue_label", "Wedding_Issue"))
    # print PDF: lossless embedding of the 300 ppi pages
    pdf = os.path.join(out, name + "_Print_300ppi.pdf")
    jpegs_to_pdf(files, pdf, 8 * 72, 10 * 72, title="%s · %s" % (iss["couple"], iss.get("issue_label", "The Wedding Issue")),
                 author=iss.get("photographer", "ZAP Photography"))
    # flipbook
    fb = os.path.join(out, "flipbook"); os.makedirs(os.path.join(fb, "pages"), exist_ok=True)
    for i, fp in enumerate(files, 1):
        im = Image.open(fp); im = im.resize((1600, 2000), Image.LANCZOS)
        im.save(os.path.join(fb, "pages", "p%02d.jpg" % i), quality=88, optimize=False)
    tpl = open(os.path.join(ASSETS, "flipbook_template.html")).read()
    st = STYLES[style]
    html = (tpl.replace("__TITLE__", esc(iss["couple"] + " · " + iss.get("issue_label", "The Wedding Issue")))
               .replace("__COUPLE__", esc(iss["couple"]))
               .replace("__LABEL__", esc(iss.get("issue_label", "The Wedding Issue")))
               .replace("__SUB__", esc("  ·  ".join([s for s in [iss.get("date"), iss.get("venue")] if s])))
               .replace("__CREDIT__", esc("Photography by " + iss.get("photographer", "ZAP Photography")))
               .replace("__N__", str(len(files)))
               .replace("__BG__", "#" + ("1c1714" if style != "minimal" else "111111"))
               .replace("__ACCENT__", "#" + st["accent"] if style != "minimal" else "#bbbbbb"))
    open(os.path.join(fb, "index.html"), "w").write(html)
    # contact sheet
    contact(files, os.path.join(out, name + "_contact_sheet.jpg"), "%s · %s · %d pages" % (iss["couple"], st["name"], len(files)))
    # optional PSD spec + script
    if args.psd:
        psd_dir = os.path.join(out, "psd"); os.makedirs(psd_dir, exist_ok=True)
        spec = dict(couple=iss["couple"], style=style, fonts=st["psd"], w=W, h=H, pages=spec_pages, name=name)
        js = open(os.path.join(ASSETS, "build_psd_template.jsx")).read().replace("/*__SPEC__*/", json.dumps(spec, ensure_ascii=True))
        open(os.path.join(psd_dir, "Build_" + name + "_PSDs.jsx"), "w").write(js)
        print("PSD script written: psd/Build_%s_PSDs.jsx (run in Photoshop; photos are placed from their original paths)" % name)
    shutil.rmtree(pdir) if not args.keep_pages else None
    print("\nPrint PDF : %s (%.1f MB)" % (pdf, os.path.getsize(pdf) / 1e6))
    print("Flipbook  : %s" % fb)

def esc(s): return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

def contact(files, out, title, cols=6, tw=360):
    th = int(tw * 1.25)
    rows = math.ceil(len(files) / cols)
    sheet = Image.new("RGB", (cols * (tw + 24) + 56, rows * (th + 70) + 170), (245, 242, 236))
    d = ImageDraw.Draw(sheet)
    d.text((40, 40), title, font=font(("Inter-Medium.otf", None), 34), fill=(40, 34, 30))
    for i, f in enumerate(files):
        im = Image.open(f); im.thumbnail((tw, th), Image.LANCZOS)
        x = 40 + (i % cols) * (tw + 24); y = 120 + (i // cols) * (th + 70)
        sheet.paste(im, (x, y))
        d.text((x, y + th + 12), "%02d" % (i + 1), font=font(("Inter-Regular.otf", None), 26), fill=(90, 80, 70))
    sheet.save(out, quality=88)
    return out

def styles_cmd(args):
    """Cover + one inside page, side by side, for each style."""
    issue = json.load(open(args.issue)); base = os.path.dirname(os.path.abspath(args.issue))
    iss = resolve(issue, base)
    pages = plan_pages(iss)
    inside = next(((k, p) for k, p in pages if k in ("side", "hero")), pages[2])
    tiles = []
    for s in STYLES:
        a = render_page(iss, s, "cover", None, 1).im
        b = render_page(iss, s, *inside, 5).im
        tiles.append((STYLES[s]["name"], a, b))
    tw, th = 600, 750
    sheet = Image.new("RGB", (3 * (2 * tw + 40) + 4 * 50, th + 260), (236, 232, 226))
    d = ImageDraw.Draw(sheet)
    for i, (nm, a, b) in enumerate(tiles):
        x = 50 + i * (2 * tw + 40 + 50)
        d.text((x, 50), "%d  %s" % (i + 1, nm), font=font(("Inter-Medium.otf", None), 44), fill=(30, 26, 22))
        sheet.paste(a.resize((tw, th), Image.LANCZOS), (x, 140))
        sheet.paste(b.resize((tw, th), Image.LANCZOS), (x + tw + 40, 140))
    sheet.save(args.out, quality=90); print(args.out)

def covers_cmd(args):
    """Rows = candidate photos (A, B, C...), columns = cover templates."""
    issue = json.load(open(args.issue)); base = os.path.dirname(os.path.abspath(args.issue))
    style = args.style or issue.get("style", "classic")
    tpls = args.templates.split(",") if args.templates else [issue.get("cover", {}).get("template", "fashion")]
    cv = dict(issue.get("cover", {}))
    if args.fit: cv["fit"] = args.fit
    if args.masthead: cv["masthead"] = args.masthead
    if args.logo: cv["masthead"] = {"logo": os.path.abspath(args.logo), "color": args.logo_color}
    if args.no_heads: cv["heads_over"] = False
    tw, th = 560, 700
    lf = font(("Inter-Medium.otf", None), 30)
    sheet = Image.new("RGB", (len(tpls) * (tw + 40) + 40, len(args.images) * (th + 90) + 40), (236, 232, 226))
    d = ImageDraw.Draw(sheet)
    for r, p in enumerate(args.images):
        for k, tp in enumerate(tpls):
            iss = resolve(dict(issue, cover=dict(cv, image=p, template=tp)), base)
            pg = render_page(iss, style, "cover", None, 1)
            x, y = 40 + k * (tw + 40), 40 + r * (th + 90)
            lab = "%s%d  ·  %s  ·  %s" % ("ABCDEFGH"[r], k + 1, COVER_TEMPLATES.get(tp, tp), os.path.basename(p))
            d.text((x, y), lab, font=lf, fill=(30, 26, 22))
            sheet.paste(pg.im.resize((tw, th), Image.LANCZOS), (x, y + 50))
            t = getattr(pg, "cover_trim", None)
            if t: print("%s%d %s: trims top %.1f%% bottom %.1f%% left %.1f%% right %.1f%%" % ("ABCDEFGH"[r], k + 1, tp, t["top"], t["bottom"], t["left"], t["right"]))
    sheet.save(args.out, quality=90); print(args.out)

EXT = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")
def list_images(folder):
    fs = [f for f in sorted(glob.glob(os.path.join(folder, "**", "*"), recursive=True)) if f.lower().endswith(EXT) and "/_" not in f]
    return fs

def sheet_cmd(args):
    fs = list_images(args.folder)
    if args.limit: fs = fs[:args.limit]
    per = args.per
    os.makedirs(args.out, exist_ok=True)
    for k in range(0, len(fs), per):
        chunk = fs[k:k + per]
        tw = 300; cols = 8; rows = math.ceil(len(chunk) / cols)
        sheet = Image.new("RGB", (cols * (tw + 16) + 40, rows * (tw + 50) + 40), (30, 30, 30))
        d = ImageDraw.Draw(sheet)
        for i, f in enumerate(chunk):
            im = Image.open(f); im = ImageOps.exif_transpose(im); im.thumbnail((tw, tw))
            x = 20 + (i % cols) * (tw + 16); y = 20 + (i // cols) * (tw + 50)
            sheet.paste(im.convert("RGB"), (x + (tw - im.width) // 2, y + (tw - im.height) // 2))
            d.text((x, y + tw + 8), "%d  %s" % (k + i + 1, os.path.basename(f)[:26]), font=font(("Inter-Regular.otf", None), 18), fill=(220, 220, 220))
        p = os.path.join(args.out, "sheet_%03d.jpg" % (k // per + 1)); sheet.save(p, quality=82); print(p)

def proxies_cmd(args):
    fs = list_images(args.folder); os.makedirs(args.out, exist_ok=True)
    for i, f in enumerate(fs, 1):
        dst = os.path.join(args.out, os.path.splitext(os.path.basename(f))[0] + ".jpg")
        if os.path.exists(dst): continue
        im = Image.open(f); im = ImageOps.exif_transpose(im); im.thumbnail((args.size, args.size), Image.LANCZOS)
        im.convert("RGB").save(dst, quality=85)
        if i % 100 == 0: print(i, "/", len(fs))
    print("proxies:", len(fs), "->", args.out)

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("build"); b.add_argument("issue"); b.add_argument("--out", required=True); b.add_argument("--style")
    b.add_argument("--psd", action="store_true"); b.add_argument("--keep-pages", action="store_true")
    s = sp.add_parser("styles"); s.add_argument("issue"); s.add_argument("--out", required=True)
    c = sp.add_parser("covers"); c.add_argument("issue"); c.add_argument("images", nargs="+"); c.add_argument("--out", required=True); c.add_argument("--style")
    c.add_argument("--templates", help="comma list of: " + ",".join(COVER_TEMPLATES)); c.add_argument("--fit", choices=["fill", "border"])
    c.add_argument("--masthead", help="masthead text: studio name, couple names, a hashtag..."); c.add_argument("--logo", help="PNG (transparent) or SVG logo used as the masthead")
    c.add_argument("--logo-color", default="original", help="original, white, black, gold, auto or a hex like B79A66"); c.add_argument("--no-heads", action="store_true", help="keep the masthead in front of the couple")
    t = sp.add_parser("sheet"); t.add_argument("folder"); t.add_argument("--out", required=True); t.add_argument("--per", type=int, default=48); t.add_argument("--limit", type=int)
    p = sp.add_parser("proxies"); p.add_argument("folder"); p.add_argument("--out", required=True); p.add_argument("--size", type=int, default=1600)
    a = ap.parse_args()
    {"build": build, "styles": styles_cmd, "covers": covers_cmd, "sheet": sheet_cmd, "proxies": proxies_cmd}[a.cmd](a)

if __name__ == "__main__":
    main()
