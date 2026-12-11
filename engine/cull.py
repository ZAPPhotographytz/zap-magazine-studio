"""Claude culling, following the select-photos skill (v1.0.0).

Pass 1  Screening: the skill's contact sheets (30 photos each) go to Claude a few at a time. Claude keeps the
        album_select frames (scene coverage, expression, composition, technical quality, no near-duplicates)
        and tags each with a scene, a role and a hero score.
Pass 2  Highlights + magazine plan: the best album candidates are shown again, larger. Claude picks the
        digest_highlights for the issue, orders them into chapters and suggests cover candidates.
Pass 3  Eye check (skill step 6.5): face crops of the highlights via the skill's eye review; suspected closed
        eyes get the skill's swap-candidate sheets and Claude picks the best neighbouring frame or keeps it.
        Optional: if it fails, the cull still finishes and the report says the eye check was skipped.

Every Claude answer is saved in 03_analysis/claude/ as soon as it arrives, so a re-run or a crash never pays twice
for work that is already done. Writes 04_plan/photo_selection_manifest.json and photo_selection_report.md.
"""
from __future__ import annotations

import base64, hashlib, io, json, math, os, re, shutil, tempfile, threading, time
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

import core

SKILL_RULES = """You are culling a professional photographer's shoot, following the select-photos skill (v1.0.0). Rules:
- Originals are never edited. You only choose.
- Selection priorities, in order: 1) scene coverage: the flow of the day stays complete (getting ready, details, venue,
  ceremony, family, portraits, celebration); 2) expression: real emotion, laughter, focus, reactions, warmth between people;
  3) composition: the main subject is clear, little foreground blocking, background explains the moment;
  4) technical quality: focus, motion blur, exposure, closed eyes, extreme clipping; 5) no duplicates: from bursts and
  near-identical frames keep only the strongest (expression, eyes, hands, sense of conversation, storytelling).
- Frames that are needed as a record may stay even if slightly soft.
- Closed eyes: judge the main subjects (the couple). Background or foreground people with closed eyes are not a reason to reject.
  Group photos are judged strictly. Eyes narrowed by a natural laugh are acceptable unless a clearly better alternative exists.
- A photo with no detectable face is never rejected for that: wide shots, profiles, backs and venue frames are needed.
- Distinguish camera shake from intended shallow depth of field: if the main subject is sharp, background blur is fine.
- Sharpness scores are only hints to look again; white walls and wide shots score low and can be fine.
- Always refer to photos by the exact file name printed under them.
- Answer with one JSON object only, no other text.
"""

ROLE_HELP = ("role: hero (strong single image for a full page), moment (candid story frame), detail (rings, decor, hands, "
             "attire, food: good in a grid of 3-4), wide (venue or scene setter), group (family or friends), portrait (posed couple portrait)")

class CullError(Exception):
    pass

def _client():
    key = core.get_secret("anthropic_api_key")
    if not key: return None
    import anthropic
    return anthropic.Anthropic(api_key=key, max_retries=3, timeout=180)

def _img_block(path: Path, max_edge=1568) -> dict:
    with Image.open(path) as im:
        im = im.convert("RGB")
        if max(im.size) > max_edge: im.thumbnail((max_edge, max_edge), Image.LANCZOS)
        b = io.BytesIO(); im.save(b, "JPEG", quality=85)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(b.getvalue()).decode()}}

def parse_json(txt: str) -> dict:
    """Tolerant: ignores code fences and any words around the JSON object."""
    txt = re.sub(r"```(?:json)?", "", txt)
    i = txt.find("{")
    if i < 0: raise ValueError("no JSON in Claude's answer")
    obj, _ = json.JSONDecoder().raw_decode(txt[i:])
    return obj

_ulock = threading.Lock()

def _ask(client, model, content, max_tokens=8000, usage=None, cache: Path | None = None, label="") -> dict:
    """One Claude call. Answers are cached on disk; rate limits and overloads are waited out."""
    if cache is not None and cache.exists():
        try: return json.loads(cache.read_text())
        except Exception: pass
    import anthropic
    last = None
    for attempt in range(6):
        try:
            t0 = time.time()
            r = client.messages.create(model=model, max_tokens=max_tokens, system=SKILL_RULES,
                                       messages=[{"role": "user", "content": content}])
            if usage is not None:
                with _ulock:
                    usage["input"] += r.usage.input_tokens; usage["output"] += r.usage.output_tokens
            txt = "".join(getattr(b, "text", "") for b in r.content)
            core.log(f"claude {label}: {r.usage.input_tokens} in / {r.usage.output_tokens} out, {time.time() - t0:.0f}s, stop={r.stop_reason}")
            try:
                out = parse_json(txt)
            except Exception as e:
                last = e; core.log(f"claude {label}: answer was not JSON ({e}); asking again. Start: {txt[:200]!r}")
                continue
            if cache is not None:
                cache.parent.mkdir(parents=True, exist_ok=True); cache.write_text(json.dumps(out, ensure_ascii=False))
            return out
        except anthropic.AuthenticationError:
            raise CullError("Claude refused the API key. Open Settings (⚙) and paste a valid Anthropic API key.")
        except anthropic.PermissionDeniedError as e:
            raise CullError(f"Your Anthropic account does not allow this request: {getattr(e, 'message', e)}")
        except anthropic.NotFoundError:
            raise CullError(f"The model '{model}' was not found for your API key. Choose another model in Settings.")
        except anthropic.BadRequestError as e:
            msg = getattr(e, "message", str(e))
            if "credit" in msg.lower() or "billing" in msg.lower():
                raise CullError("Your Anthropic account has no credit left. Add credit at console.anthropic.com, then cull again; finished work is kept.")
            raise CullError(f"Claude could not read this request: {msg}")
        except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError, anthropic.APITimeoutError) as e:
            last = e
            wait = 20 * (attempt + 1)
            try:
                ra = e.response.headers.get("retry-after") if getattr(e, "response", None) is not None else None
                if ra: wait = max(wait, int(float(ra)) + 2)
            except Exception: pass
            core.log(f"claude {label}: {type(e).__name__}, waiting {wait}s (attempt {attempt + 1})")
            time.sleep(min(wait, 120) * float(os.environ.get("ZMS_RETRY_SCALE", "1")))
    raise CullError(f"Claude did not answer properly after several tries ({type(last).__name__}: {last}). "
                    "Your finished work is saved: press Cull again to continue from here.")

def _sheet(files: list[tuple[str, Path]], out: Path, cols=4, tw=380, th=300, title=""):
    """Bigger labelled sheet for pass 2 (same idea as the skill's contact sheets)."""
    rows = math.ceil(len(files) / cols); lh = 30
    sheet = Image.new("RGB", (cols * tw, rows * (th + lh) + 34), "white"); d = ImageDraw.Draw(sheet)
    try: f = ImageFont.truetype(str(core.ENGINE / "magazine" / "fonts" / "Inter-Medium.otf"), 16)
    except Exception: f = ImageFont.load_default()
    d.text((8, 8), title, fill=(0, 0, 0), font=f)
    for i, (label, p) in enumerate(files):
        r, c = divmod(i, cols); x, y = c * tw, 34 + r * (th + lh)
        with Image.open(p) as im:
            im = im.convert("RGB"); im.thumbnail((tw - 8, th - 8), Image.LANCZOS)
        bg = Image.new("RGB", (tw, th), (238, 238, 238)); bg.paste(im, ((tw - im.width) // 2, (th - im.height) // 2))
        sheet.paste(bg, (x, y)); d.text((x + 6, y + th + 5), label, fill=(0, 0, 0), font=f)
    out.parent.mkdir(parents=True, exist_ok=True); sheet.save(out, quality=90)
    return out

def targets(n: int, pages: int) -> dict:
    """Skill's suggested counts, plus what a magazine of `pages` pages can hold."""
    if n < 100: album = (int(n * 0.30), int(n * 0.50))
    elif n <= 500: album = (int(n * 0.25), int(n * 0.40))
    else: album = (int(n * 0.20), int(n * 0.35))
    mag = {20: (24, 34), 30: (36, 52), 40: (50, 70)}.get(pages, (int(pages * 1.2), int(pages * 1.75)))
    return {"album": album, "magazine": (min(mag[0], n), min(mag[1], n))}

class Names:
    """Maps whatever Claude writes ('267A0036.jpg', '267a0036', '267A0036.jpg f1') back to the photo."""
    def __init__(self, photos):
        self.by_proxy = {v["proxy"]: k for k, v in photos.items()}
        self.by_low = {}
        for pr, nm in self.by_proxy.items():
            for key in (pr, nm, Path(pr).stem, Path(nm).stem, Path(Path(pr).stem).stem):
                self.by_low.setdefault(key.lower(), nm)
    def get(self, label):
        if not label: return None
        s = str(label).strip().strip("*").strip()
        if s.lower() in self.by_low: return self.by_low[s.lower()]
        for tok in re.split(r"[\s,;()]+", s):
            if tok.lower() in self.by_low: return self.by_low[tok.lower()]
        return None

def estimate(slug: str) -> dict:
    photos = core.photos_of(slug)
    sheets = math.ceil(len(photos) / 30)
    root = core.pdir(slug); done = len(list((root / "03_analysis" / "claude").glob("pass1_*.json")))
    batches = math.ceil(sheets / 3)
    left = max(0, batches - done)
    return {"photos": len(photos), "sheets": sheets, "batches": batches, "done": done,
            "tokens": left * 6500 + 30000, "minutes": max(2, round(left * 25 / 3 / 60 + 3))}

# ----------------------------------------------------------------------------- the pipeline
def cull(job, slug: str, pages: int = 30) -> dict:
    root = core.pdir(slug); pj = core.load_project(slug); photos = core.photos_of(slug)
    if not photos: raise CullError("The photos are not prepared yet. Open the project again to finish preparing.")
    names = sorted(photos)
    tg = targets(len(names), pages)
    client = _client()
    st = core.load_settings(); model = st.get("model", "claude-sonnet-5-5")
    usage = {"input": 0, "output": 0}
    core.log(f"cull start: {slug}, {len(names)} photos, {pages} pages, model={model}, {'claude' if client else 'demo'}")
    if client is None:
        res = demo_cull(photos, tg, pages); res["mode"] = "demo"
    else:
        res = claude_cull(job, client, model, root, photos, names, tg, pages, usage)
        res["mode"] = "claude"; res["model"] = model; res["usage"] = usage
    write_manifest(slug, pj, photos, res)
    pj = core.load_project(slug)
    pj["selection"] = {"album": res["album"], "highlights": res["highlights"], "review": res.get("review", []),
                       "replacements": res.get("replacements", []), "cover_candidates": res.get("cover_candidates", []),
                       "mode": res["mode"], "usage": usage, "eye_check": res.get("eye_check", "")}
    pj["tags"] = res.get("tags", {})
    pj["issue"] = pj.get("issue") or {}
    pj["issue"]["pages"] = pages
    pj["issue"]["chapters"] = res.get("chapters", [])
    if (pj["issue"].get("cover") or {}).get("image") not in res["highlights"] + res.get("cover_candidates", []):
        pj["issue"].pop("cover", None)
    pj["status"] = "culled"
    core.save_project(slug, pj)
    core.step(job, 1.0, "Culling finished")
    core.log(f"cull done: album {len(res['album'])}, highlights {len(res['highlights'])}, tokens {usage}, eye check {res.get('eye_check')}")
    return {"album": len(res["album"]), "highlights": len(res["highlights"]), "usage": usage, "mode": res["mode"],
            "eye_check": res.get("eye_check", "")}

def claude_cull(job, client, model, root, photos, names, tg, pages, usage) -> dict:
    an = root / "03_analysis"; cache = an / "claude"
    N = Names(photos)
    order = sorted(N.by_proxy)                       # same order as the skill's contact sheets
    sheets = sorted((an / "contact_sheets").glob("contact_sheet_*.jpg"))
    per, batch = 30, 3
    if len(sheets) != math.ceil(len(order) / per):
        raise CullError("The contact sheets are incomplete. Open the project again to finish preparing.")
    nb = math.ceil(len(sheets) / batch)
    tags, album = {}, []

    # ------------------------------------------------------------------ pass 1 (skill steps 4-5)
    def screen(bi):
        chunk = sheets[bi * batch:(bi + 1) * batch]
        files_here = []
        for s in chunk:
            k = int(re.search(r"_(\d+)\.jpg$", s.name).group(1)) - 1
            files_here += order[k * per:(k + 1) * per]
        notes = [f"{pf}: {', '.join(photos[N.by_proxy[pf]]['flags'])}" for pf in files_here if photos[N.by_proxy[pf]].get("flags")]
        want = max(1, round(len(files_here) * (tg["album"][0] + tg["album"][1]) / 2 / max(1, len(names))))
        key = hashlib.md5(("|".join(files_here)).encode()).hexdigest()[:8]
        cf = cache / f"pass1_{bi + 1:03d}_{key}.json"
        if cf.exists():
            return files_here, _ask(client, model, [], cache=cf)
        content = [_img_block(s) for s in chunk] + [{"type": "text", "text":
            f"These are contact sheets {', '.join(s.name for s in chunk)} of a {len(names)}-photo shoot (labels are file names). "
            f"Skill steps 4-5: choose the album_select frames from these sheets, about {want} of the {len(files_here)} shown "
            f"(more if the moments are strong, fewer if there are many repeats). Keep scene coverage across the day.\n"
            f"Sharpness/exposure hints from the skill's quality scan (only hints, look again): {'; '.join(notes) or 'none'}\n"
            f"For every frame you keep give: scene (getting_ready, details, venue, first_look, ceremony, family, portraits, "
            f"celebration, other), {ROLE_HELP}, hero score 1-5 (5 = could open a magazine), and a 4-10 word note of what happens.\n"
            f"Also list frames you are unsure about (closed eyes, soft focus on the subject) as review.\n"
            'Answer with JSON only: {"keep":[{"file":"..","scene":"..","role":"..","score":4,"note":".."}],'
            '"review":[{"file":"..","reason":".."}]}'}]
        return files_here, _ask(client, model, content, usage=usage, cache=cf, label=f"pass1 {bi + 1}/{nb}")
    from concurrent.futures import ThreadPoolExecutor, as_completed
    done = 0
    core.step(job, 0.03, f"Claude is screening {len(sheets)} contact sheets")
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(screen, bi) for bi in range(nb)]
        try:
            for fu in as_completed(futs):
                files_here, out = fu.result()
                done += 1
                core.step(job, 0.03 + 0.6 * done / nb, f"Claude has screened {min(len(sheets), done * batch)} of {len(sheets)} contact sheets")
                valid = set(files_here)
                for k in (out.get("keep", []) if isinstance(out, dict) else []):
                    nm = N.get(k.get("file")) if isinstance(k, dict) else None
                    if nm and photos[nm]["proxy"] in valid:
                        tags[nm] = k; album.append(nm)
        except Exception:
            for f in futs: f.cancel()
            raise
    album = sorted(set(album), key=names.index)
    if not album: raise CullError("Claude kept no photos in the first round. Please tell me, so I can check the log.")

    # ------------------------------------------------------------------ pass 2 (skill step 5: digest_highlights)
    core.step(job, 0.66, "Claude is choosing the highlights and the story order")
    ranked = sorted(album, key=lambda n: (-_num(tags[n].get("score"), 3), names.index(n)))
    pool_n = min(len(ranked), max(tg["magazine"][1] * 2, 60), 144)
    pool = sorted(ranked[:pool_n], key=names.index)
    key = hashlib.md5(("|".join(pool) + str(pages)).encode()).hexdigest()[:8]
    cf2 = cache / f"pass2_{pages}_{key}.json"
    content = []
    if not cf2.exists():
        tmp = an / "pass2"; shutil.rmtree(tmp, ignore_errors=True)
        sh = []
        for i in range(0, len(pool), 16):
            part = pool[i:i + 16]
            sh.append(_sheet([(photos[n]["proxy"], an / "proxies" / photos[n]["proxy"]) for n in part], tmp / f"pool_{i // 16 + 1:02d}.jpg",
                             title=f"Album candidates {i + 1}-{i + len(part)} of {len(pool)}"))
        lines = "\n".join(f"{photos[n]['proxy']}: {tags[n].get('scene')}, {tags[n].get('role')}, {photos[n].get('orient')}, score {tags[n].get('score')}: {tags[n].get('note', '')}" for n in pool)
        content = [_img_block(s) for s in sh] + [{"type": "text", "text":
            f"These are the strongest album candidates, in shooting order, with your earlier notes:\n{lines}\n\n"
            f"Skill step 5 (digest_highlights) for a {pages}-page wedding magazine issue: choose {tg['magazine'][0]}-{tg['magazine'][1]} frames "
            "that tell the story of the day with variety (wides, moments, details, portraits) and no near-duplicates. "
            "Group them into 3-5 chapters that follow the day (for example Getting Ready, The Ceremony, Portraits, The Celebration), "
            "each chapter in story order. Pick each chapter's opener (a strong frame, ideally a wide or portrait). "
            "Choose 3-4 cover candidates: portrait-orientation frames of the couple, faces clear, ideally heads in the upper third.\n"
            'Answer with JSON only: {"chapters":[{"title":"..","opener":"file","files":["file",...]}],'
            '"cover_candidates":["file",...],"why":"one sentence"}'}]
    out2 = _ask(client, model, content, max_tokens=6000, usage=usage, cache=cf2, label="pass2")
    chapters, highlights = [], []
    for ch in (out2.get("chapters") or []):
        if not isinstance(ch, dict): continue
        fl = []
        for f in ch.get("files") or []:
            nm = N.get(f)
            if nm and nm not in highlights and nm not in fl: fl.append(nm)
        op = N.get(ch.get("opener"))
        if op and op not in fl and op not in highlights: fl.insert(0, op)
        if not fl: continue
        highlights += fl
        chapters.append({"title": str(ch.get("title") or "Chapter"), "opener": op if op in fl else fl[0], "files": fl})
    if not highlights: raise CullError("Claude did not return any highlights in the second round. Press Cull again; finished work is kept.")
    for n in highlights:
        if n not in album: album.append(n)
        tags.setdefault(n, {"scene": "other", "role": "moment", "score": 3, "note": ""})
    covers = [c for c in (N.get(f) for f in (out2.get("cover_candidates") or [])) if c]

    # ------------------------------------------------------------------ pass 3 (skill step 6.5): optional
    review, replacements, eye_note = [], [], "done"
    try:
        core.step(job, 0.8, "Eye check: face crops of the highlights")
        chapters, highlights, covers, album, review, replacements = eye_check(
            job, client, model, an, cache, photos, N, chapters, highlights, covers, album, tags, usage)
    except CullError as e:
        eye_note = f"skipped ({e})"; core.log_exc("eye check skipped")
    except Exception as e:
        eye_note = f"skipped ({type(e).__name__}: {e})"; core.log_exc("eye check skipped")
    album = sorted(set(album), key=names.index)
    return {"album": album, "highlights": highlights, "chapters": chapters, "cover_candidates": covers[:4],
            "review": review, "replacements": replacements, "tags": tags, "why": out2.get("why", ""), "eye_check": eye_note}

def _num(v, d):
    try: return int(float(v))
    except Exception: return d

def eye_check(job, client, model, an, cache, photos, N, chapters, highlights, covers, album, tags, usage):
    review, replacements = [], []
    hl_dir = Path(tempfile.mkdtemp(prefix="zms_hl_"))
    eye_dir = an / "eye_review_highlights"; shutil.rmtree(eye_dir, ignore_errors=True)
    try:
        for n in highlights:
            shutil.copy2(an / "proxies" / photos[n]["proxy"], hl_dir / photos[n]["proxy"])
        core._run_script("photo_quality_scan", ["--input", str(hl_dir), "--output", str(an / "highlights_metrics.json"),
                                                 "--eye-review-dir", str(eye_dir), "--cascade-path", str(core.CASCADE)])
    finally:
        shutil.rmtree(hl_dir, ignore_errors=True)
    eyes = sorted(eye_dir.glob("*.jpg"))
    if not eyes: raise RuntimeError("the eye review made no face sheets")
    flagged = []
    hkey = hashlib.md5(("|".join(highlights)).encode()).hexdigest()[:8]
    for i in range(0, len(eyes), 6):
        part = eyes[i:i + 6]
        cf = cache / f"eye_{hkey}_{i // 6 + 1}.json"
        content = [] if cf.exists() else [_img_block(s) for s in part] + [{"type": "text", "text":
            "Skill step 6.5: these are face crops of the chosen highlights (label = file name and face number). "
            "List photos where a MAIN subject (bride, groom, or everyone in a group photo) has closed or half-closed eyes, "
            "or a clearly weak expression. Natural laughing eyes are fine. Ignore people in the background. "
            "Use the file name only (without the face number).\n"
            'Answer with JSON only: {"flagged":[{"file":"..","reason":".."}]}'}]
        out3 = _ask(client, model, content, max_tokens=3000, usage=usage, cache=cf, label=f"eye {i // 6 + 1}")
        for f in out3.get("flagged") or []:
            nm = N.get(f.get("file")) if isinstance(f, dict) else None
            if nm and nm in highlights and nm not in [x[0] for x in flagged]: flagged.append((nm, f.get("reason", "")))
    if not flagged: return chapters, highlights, covers, album, review, replacements
    core.step(job, 0.88, f"Eye check: looking for better neighbouring frames for {len(flagged)} photos")
    swap_dir = an / "swap_candidates"
    core._run_script("make_swap_candidates", ["--input", str(an / "proxies"), "--output-dir", str(swap_dir),
                                               "--candidates", ",".join(photos[n]["proxy"] for n, _ in flagged), "--window", "6"])
    for old, reason in flagged:
        sw = swap_dir / (Path(photos[old]["proxy"]).stem + "_swap_candidates.jpg")
        if not sw.exists(): continue
        cf = cache / f"swap_{Path(photos[old]['proxy']).stem}.json"
        content = [] if cf.exists() else [_img_block(sw), {"type": "text", "text":
            f"Swap candidates for {photos[old]['proxy']} (marked with *), flagged because: {reason}. "
            "Pick the neighbouring frame with the same moment and better eyes/expression, or keep the original if none is better. "
            'Answer with JSON only: {"choice":"file name","reason":".."}'}]
        out4 = _ask(client, model, content, max_tokens=600, usage=usage, cache=cf, label="swap")
        new = N.get(out4.get("choice"))
        why = out4.get("reason") or reason
        if new and new != old and new in highlights:
            replacements.append({"old": old, "new": new, "reason": f"{why} (better frame already selected, weaker one removed)"})
            for ch in chapters:
                ch["files"] = [x for x in ch["files"] if x != old]
                if ch["opener"] == old: ch["opener"] = ch["files"][0] if ch["files"] else None
            chapters = [ch for ch in chapters if ch["files"]]
            highlights = [x for x in highlights if x != old]; covers = [x for x in covers if x != old]
        elif new and new != old:
            replacements.append({"old": old, "new": new, "reason": why})
            for ch in chapters:
                ch["files"] = [new if x == old else x for x in ch["files"]]
                if ch["opener"] == old: ch["opener"] = new
            highlights = [new if x == old else x for x in highlights]
            covers = [new if x == old else x for x in covers]
            if new not in album: album.append(new)
            tags[new] = dict(tags.get(old, {}), file=photos[new]["proxy"], note=(tags.get(old, {}).get("note", "") + " (eye swap)").strip())
        else:
            review.append({"file": old, "reason": reason, "recommended_action": "kept: no better neighbouring frame"})
    return chapters, highlights, covers, album, review, replacements

def demo_cull(photos, tg, pages) -> dict:
    """No API key yet: a simple, clearly labelled pick from the skill's metrics so the app can be tried."""
    names = sorted(photos)
    good = [n for n in names if "soft" not in photos[n].get("flags", [])]
    step = max(1, len(good) // max(1, tg["magazine"][1]))
    hl = good[::step][:tg["magazine"][1]]
    k = max(1, len(hl) // 3)
    titles = ["Getting Ready", "The Ceremony", "The Celebration"]
    chapters = []
    for i in range(3):
        part = hl[i * k:(i + 1) * k] if i < 2 else hl[2 * k:]
        if part: chapters.append({"title": titles[i], "opener": part[0], "files": part})
    covers = [n for n in hl if photos[n].get("orient") == "portrait"][:4]
    tags = {n: {"scene": "other", "role": "moment", "score": 3, "note": ""} for n in good}
    return {"album": good, "highlights": hl, "chapters": chapters, "cover_candidates": covers, "review": [], "replacements": [],
            "tags": tags, "eye_check": "demo"}

def write_manifest(slug, pj, photos, res):
    root = core.pdir(slug)
    man = {
        "source": pj["source"], "source_count": len(photos),
        "selection_policy": ["Untouched original files are used", "From bursts and near-duplicates the strongest expression and composition is kept",
                             "Minimum focus, blur and exposure check done (select-photos quality scan)",
                             f"Closed-eye check on highlights with swap candidates (skill step 6.5): {res.get('eye_check', '')}",
                             "Selected by Claude" if res.get("mode") == "claude" else "Demo selection from metrics only (no Claude key set)"],
        "album_select_count": len(res["album"]), "digest_highlights_count": len(res["highlights"]),
        "album_select": res["album"], "digest_highlights": res["highlights"],
        "review_candidates": res.get("review", []), "eye_recheck_replacements": res.get("replacements", []),
    }
    (root / "04_plan").mkdir(exist_ok=True)
    (root / "04_plan" / "photo_selection_manifest.json").write_text(json.dumps(man, indent=2, ensure_ascii=False))
    rep = [f"# Photo selection report: {pj['name']}", "",
           f"- Source: {pj['source']} ({len(photos)} photos)",
           f"- album_select: {len(res['album'])}", f"- digest_highlights (magazine): {len(res['highlights'])}",
           f"- Eye check: {res.get('eye_check', '')}; replacements: {len(res.get('replacements', []))}; kept after review: {len(res.get('review', []))}",
           f"- Method: {'Claude (' + str(res.get('model')) + ') following select-photos v1.0.0' if res.get('mode') == 'claude' else 'demo selection (no Claude key)'}",
           "- Status: minimum focus/blur check done; photographer review in the app recommended", ""]
    if res.get("why"): rep += ["## Story", str(res["why"]), ""]
    for ch in res.get("chapters", []):
        rep.append(f"## {ch['title']} ({len(ch['files'])})"); rep += [f"- {f}" for f in ch["files"]]; rep.append("")
    (root / "04_plan" / "photo_selection_report.md").write_text("\n".join(rep))
