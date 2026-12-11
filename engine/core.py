"""ZAP Magazine Studio engine: projects, import, preparation (select-photos skill scripts), jobs.

Project folders follow the select-photos skill layout:
  <project>/02_media/originals      links to the photographer's original files (never modified)
  <project>/03_analysis/...          proxies, thumbs, contact sheets, metrics, eye review, swap candidates
  <project>/04_plan/...              photo_selection_manifest.json, photo_selection_report.md, issue.json
  <project>/05_delivery/...          album_select, digest_highlights, magazine outputs
"""
from __future__ import annotations

import json, os, re, sys, threading, time, traceback, uuid, io, contextlib, shutil
from pathlib import Path
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = None
try:
    from pillow_heif import register_heif_opener  # optional HEIC support
    register_heif_opener()
except Exception:
    pass

ENGINE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
SKILL_SCRIPTS = ENGINE / "select_photos" / "scripts"
CASCADE = ENGINE / "select_photos" / "data" / "haarcascade_frontalface_alt2.xml"   # bundled so face crops always work
sys.path.insert(0, str(SKILL_SCRIPTS))
sys.path.insert(0, str(ENGINE / "magazine"))

HOME = Path(os.environ.get("ZMS_HOME", Path.home() / "ZAP Magazine Studio"))
PROJECTS = HOME / "Projects"
SETTINGS_FILE = HOME / "settings.json"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".webp"}

# ----------------------------------------------------------------------------- settings
def load_settings() -> dict:
    s = {"model": "claude-sonnet-5-5", "story_model": "claude-opus-5-5"}
    if SETTINGS_FILE.exists():
        s.update(json.loads(SETTINGS_FILE.read_text()))
    return s

def save_settings(upd: dict) -> dict:
    s = load_settings()
    secret = upd.pop("api_key", None)
    s.update({k: v for k, v in upd.items() if v is not None})
    HOME.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(s, indent=2))
    if secret is not None:
        set_secret("anthropic_api_key", secret)
    return public_settings()

def public_settings() -> dict:
    s = load_settings()
    s["has_api_key"] = bool(get_secret("anthropic_api_key"))
    return s

# Secrets live in the macOS Keychain (via keyring). Fallback: a 0600 file in the app folder.
def set_secret(name: str, value: str) -> None:
    try:
        import keyring
        keyring.set_password("ZAP Magazine Studio", name, value)
        return
    except Exception:
        pass
    f = HOME / f".{name}"
    f.write_text(value); os.chmod(f, 0o600)

def get_secret(name: str) -> str | None:
    if os.environ.get("ANTHROPIC_API_KEY") and name == "anthropic_api_key":
        return os.environ["ANTHROPIC_API_KEY"]
    try:
        import keyring
        v = keyring.get_password("ZAP Magazine Studio", name)
        if v: return v
    except Exception:
        pass
    f = HOME / f".{name}"
    return f.read_text().strip() if f.exists() else None

# ----------------------------------------------------------------------------- log
LOG_FILE = HOME / "logs" / "engine.log"
_loglock = threading.Lock()

def log(msg: str) -> None:
    """Plain-text log at ~/ZAP Magazine Studio/logs/engine.log (kept under 5 MB)."""
    try:
        with _loglock:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            if LOG_FILE.exists() and LOG_FILE.stat().st_size > 5_000_000:
                LOG_FILE.replace(LOG_FILE.with_suffix(".old.log"))
            with open(LOG_FILE, "a") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg.rstrip() + "\n")
    except Exception:
        pass

def log_exc(where: str) -> None:
    log(where + "\n" + traceback.format_exc())

# ----------------------------------------------------------------------------- jobs
JOBS: dict[str, dict] = {}

def start_job(kind: str, fn, *args) -> str:
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "kind": kind, "status": "running", "progress": 0.0, "message": "Starting", "error": None, "result": None,
           "started": time.time()}
    JOBS[jid] = job
    def run():
        log(f"job {kind} start {args}")
        try:
            job["result"] = fn(job, *args)
            log(f"job {kind} done in {time.time() - job['started']:.0f}s")
            job["status"] = "done"; job["progress"] = 1.0
        except Exception as e:
            friendly = type(e).__name__ in ("CullError", "ValueError", "FileNotFoundError")
            job["status"] = "error"
            job["error"] = str(e) if friendly else f"Something went wrong ({type(e).__name__}: {e})."
            job["trace"] = traceback.format_exc()
            log(f"job {kind} failed\n" + job["trace"])
            print(job["trace"], file=sys.stderr)
    threading.Thread(target=run, daemon=True).start()
    return jid

def step(job, p, msg):
    if job is not None:
        job["progress"] = round(p, 3); job["message"] = msg

# ----------------------------------------------------------------------------- projects
def slugify(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", s.replace("&", " and ")).strip("-").lower()
    return s or "project"

def pdir(slug: str) -> Path:
    p = (PROJECTS / slug).resolve()
    if PROJECTS.resolve() not in p.parents: raise ValueError("bad project")
    return p

def load_project(slug: str) -> dict:
    return json.loads((pdir(slug) / "project.json").read_text())

_plock = threading.RLock()

def update_project(slug: str, fn) -> dict:
    """Read-modify-write under a lock, so the app and a running job never overwrite each other's changes."""
    with _plock:
        pj = load_project(slug); fn(pj); return save_project(slug, pj)

def save_project(slug: str, data: dict) -> dict:
    data["updated"] = time.time()
    f = pdir(slug) / "project.json"
    tmp = f.with_suffix(".tmp"); tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False)); tmp.replace(f)
    return data

def list_projects() -> list[dict]:
    out = []
    if PROJECTS.exists():
        for d in sorted(PROJECTS.iterdir(), key=lambda p: -p.stat().st_mtime):
            f = d / "project.json"
            if f.exists():
                j = json.loads(f.read_text())
                cover = (j.get("issue", {}).get("cover") or {}).get("image") or (j.get("selection", {}).get("highlights") or [None])[0]
                out.append({"slug": d.name, "name": j["name"], "kind": j.get("kind"), "count": j.get("count", 0),
                            "status": j.get("status"), "updated": j.get("updated"), "cover": cover})
    return out

def scan_source(src: Path) -> list[Path]:
    if not src.exists(): raise FileNotFoundError(f"Folder not found: {src}")
    files = []
    for root, dirs, names in os.walk(src):
        dirs[:] = [d for d in dirs if not d.startswith((".", "_magazine"))]
        for n in names:
            if Path(n).suffix.lower() in IMAGE_EXTS and not n.startswith("."):
                files.append(Path(root) / n)
    return sorted(files, key=lambda p: (str(p.parent).lower(), p.name.lower()))

def create_project(name: str, source: str, kind: str = "wedding") -> str:
    src = Path(source).expanduser()
    if src.suffix.lower() == ".zip":
        raise ValueError("Please unzip the Pixieset download first, then choose the folder.")
    files = scan_source(src)
    if not files: raise ValueError("No photos found in that folder.")
    PROJECTS.mkdir(parents=True, exist_ok=True)
    slug = base = slugify(name); i = 2
    while (PROJECTS / slug).exists(): slug = f"{base}-{i}"; i += 1
    root = PROJECTS / slug
    orig = root / "02_media" / "originals"
    for sub in ["02_media/originals", "03_analysis", "04_plan", "05_delivery"]:
        (root / sub).mkdir(parents=True, exist_ok=True)
    # Working copies are links to the untouched originals (no 30 GB duplicate). Names are made unique.
    used, mapping = set(), {}
    for f in files:
        nm = f.name
        if nm in used:
            rel = f.relative_to(src).parent.as_posix().replace("/", "_")
            nm = f"{rel}_{f.name}"
        used.add(nm)
        os.symlink(f, orig / nm)
        mapping[nm] = str(f)
    data = {"name": name, "kind": kind, "source": str(src), "count": len(files), "created": time.time(),
            "status": "importing", "originals": mapping, "selection": {}, "issue": {}, "facts": {}}
    (root / "project.json").write_text(json.dumps(data, indent=1, ensure_ascii=False))
    return slug

# ----------------------------------------------------------------------------- preparation
def _run_script(module_name: str, argv: list[str]) -> str:
    """Runs one of the select-photos skill scripts in-process (works inside the packaged app)."""
    mod = __import__(module_name)
    old = sys.argv
    buf = io.StringIO()
    try:
        sys.argv = [module_name + ".py"] + argv
        with contextlib.redirect_stdout(buf):
            mod.main()
    finally:
        sys.argv = old
    return buf.getvalue()

def proxy_name(nm: str) -> str:
    return nm if Path(nm).suffix.lower() in (".jpg", ".jpeg") else nm + ".jpg"

def make_proxy(src: Path, proxy: Path, thumb: Path) -> dict:
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        w, h = im.size
        im = im.convert("RGB")
        p = im.copy(); p.thumbnail((1600, 1600), Image.LANCZOS); p.save(proxy, quality=88)
        p.thumbnail((480, 480), Image.LANCZOS); p.save(thumb, quality=82)
    return {"w": w, "h": h}

def capture_time(path: Path) -> str | None:
    """Camera capture time (EXIF DateTimeOriginal + sub-seconds) as a sortable string, or None."""
    try:
        with Image.open(path) as im:
            ex = im.getexif()
            sub = ex.get_ifd(0x8769)
            t = sub.get(36867) or sub.get(36868) or ex.get(306)
            if not t: return None
            ss = str(sub.get(37521) or sub.get(37522) or "0").strip()
            return str(t).strip().replace(":", "-", 2) + "." + ss.zfill(3)[:3]
    except Exception:
        return None

def ordered_label(i: int, proxy: str) -> str:
    return f"{i + 1:05d}_{proxy}"

DEFAULT_CEREMONIES = ["Mandvo", "Pithi / Haldi", "Mehndi", "Garba / Sangeet", "Getting Ready", "Baraat",
                      "Wedding Ceremony", "Couple Portraits", "Reception"]

def prepare(job, slug: str) -> dict:
    """Skill steps 1-3 on fast previews of the originals: shooting order, contact sheets, quality metrics.
    Everything already made is reused, so an interrupted or older project just continues."""
    root = pdir(slug); pj = load_project(slug)
    orig = root / "02_media" / "originals"
    an = root / "03_analysis"
    prox, th = an / "proxies", an / "thumbs"
    prox.mkdir(parents=True, exist_ok=True); th.mkdir(parents=True, exist_ok=True)
    names = sorted(os.listdir(orig))
    old = photos_of(slug)
    photos = {}
    from concurrent.futures import ThreadPoolExecutor
    def one(nm):
        pn = proxy_name(nm)
        pp, tt = prox / pn, th / pn
        o = old.get(nm, {})
        t = o["t"] if "t" in o else capture_time(orig / nm)
        if pp.exists() and tt.exists():
            if "w" in o: return nm, {"w": o["w"], "h": o["h"], "t": t}
            with Image.open(pp) as im: pw, ph = im.size
            return nm, {"w": pw, "h": ph, "t": t}
        return nm, dict(make_proxy(orig / nm, pp, tt), t=t)
    done = 0
    with ThreadPoolExecutor(max_workers=max(2, (os.cpu_count() or 2))) as ex:
        for nm, info in ex.map(one, names):
            photos[nm] = {"file": nm, "proxy": proxy_name(nm), **info}
            done += 1
            if done % 20 == 0 or done == len(names):
                step(job, 0.03 + 0.5 * done / len(names), f"Making previews {done} of {len(names)}")
    # Shooting order: camera capture time (so a second shooter's frames fall into place), then file name
    timeline = sorted(names, key=lambda n: (photos[n]["t"] or "9999", n))
    for i, n in enumerate(timeline): photos[n]["i"] = i
    # Skill step 2: contact sheets in shooting order (a folder of links named 00001_<file> keeps the skill script unchanged)
    import math as _m
    ordered = an / "ordered"
    want = {ordered_label(photos[n]["i"], photos[n]["proxy"]): photos[n]["proxy"] for n in names}
    have = set(os.listdir(ordered)) if ordered.exists() else set()
    if have != set(want):
        shutil.rmtree(ordered, ignore_errors=True); ordered.mkdir(parents=True)
        for lab, pr in want.items(): os.symlink(prox / pr, ordered / lab)
        shutil.rmtree(an / "contact_sheets", ignore_errors=True)
    cs_dir = an / "contact_sheets"
    need = _m.ceil(len(names) / 30)
    if len(list(cs_dir.glob("contact_sheet_*.jpg"))) != need:
        step(job, 0.56, f"Select-photos skill: contact sheets in shooting order ({need} sheets)")
        shutil.rmtree(cs_dir, ignore_errors=True)
        _run_script("make_contact_sheets", ["--input", str(ordered), "--output-dir", str(cs_dir),
                                             "--cols", "6", "--rows", "5", "--thumb-width", "300", "--thumb-height", "220"])
    # Skill step 3: quality metrics + low-sharpness sheet for every photo. The eye review (face crops) runs later on
    # the magazine picks only (skill step 6.5); running it on thousands of photos at once exhausts memory.
    mf = an / "photo_metrics.json"
    if not (mf.exists() and json.loads(mf.read_text()).get("count") == len(names)):
        step(job, 0.7, f"Select-photos skill: sharpness and exposure scan of {len(names)} photos")
        _run_script("photo_quality_scan", ["--input", str(prox), "--output", str(mf),
                                            "--review-dir", str(an), "--low-sharpness-count", "30", "--cascade-path", str(CASCADE)])
    metrics = {m["file"]: m for m in json.loads(mf.read_text())["items"]}
    by_proxy = {v["proxy"]: k for k, v in photos.items()}
    edges = sorted(m["edge_score"] for m in metrics.values()) or [0]
    low_cut = edges[max(0, int(len(edges) * 0.08) - 1)]
    for pf, m in metrics.items():
        nm = by_proxy.get(pf)
        if not nm: continue
        ph = photos[nm]
        ph.update(luma=m["mean_luma"], contrast=m["contrast"], edge=m["edge_score"])
        ph["flags"] = [f for f, c in (("soft", m["edge_score"] <= low_cut), ("dark", m["mean_luma"] < 45), ("bright", m["mean_luma"] > 215)) if c]
    for nm, ph in photos.items():
        ph["orient"] = "portrait" if ph["h"] > ph["w"] * 1.05 else ("landscape" if ph["w"] > ph["h"] * 1.05 else "square")
    (an / "photos.json").write_text(json.dumps(photos, separators=(",", ":")))
    def fin(pj):
        if pj.get("status") in (None, "importing", "ready_to_cull"): pj["status"] = "ready_to_cull"
        pj.setdefault("ceremonies", list(DEFAULT_CEREMONIES)); pj.setdefault("markers", {}); pj.setdefault("assign", {})
    update_project(slug, fin)
    step(job, 1.0, "Ready")
    return {"count": len(photos), "with_time": sum(1 for p in photos.values() if p["t"])}

def needs_prepare(photos: dict) -> bool:
    return bool(photos) and any("i" not in p for p in photos.values())

def ceremony_map(pj: dict, photos: dict) -> dict:
    """photo -> ceremony: your direct assignments first, else the last 'starts here' marker before it in shooting order."""
    markers = pj.get("markers") or {}; assign = pj.get("assign") or {}
    cur, out = None, {}
    for n in sorted(photos, key=lambda n: photos[n].get("i", 0)):
        if n in markers: cur = markers[n] or None
        out[n] = assign.get(n) or cur
    return out

# ----------------------------------------------------------------------------- costs
PRICES = {  # USD per million tokens (standard). Economy = Batch API, half price.
    "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0), "claude-haiku-5-5": (0.10, 0.50),
}
def usd(model: str, tin: int, tout: int, economy=False) -> float:
    pi, po = PRICES.get(model, (2.0, 10.0))
    c = (tin * pi + tout * po) / 1e6
    return round(c * (0.5 if economy else 1.0), 4)

def add_cost(slug: str, what: str, model: str, usage: dict, economy: bool) -> float:
    c = usd(model, usage.get("input", 0), usage.get("output", 0), economy)
    if usage.get("input", 0) or usage.get("output", 0):
        update_project(slug, lambda pj: pj.setdefault("costs", []).append(
            {"what": what, "model": model, "economy": economy, "usd": c, "input": usage.get("input", 0),
             "output": usage.get("output", 0), "at": time.time()}))
    return c

def photos_of(slug: str) -> dict:
    f = pdir(slug) / "03_analysis" / "photos.json"
    return json.loads(f.read_text()) if f.exists() else {}
