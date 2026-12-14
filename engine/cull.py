"""Claude culling, following the select-photos skill (v1.0.0), shaped by the photographer's ceremonies and story balance.

Pass 1  Screening (skill steps 4-5): the skill's contact sheets, in shooting order, go to Claude a few at a time,
        each photo labelled with the ceremony the photographer tagged. Claude keeps the album_select frames and
        tags each with a role (decor, family, dance, ritual, couple...) and a hero score.
Pass 2  Highlights (skill step 5): the best candidates of EVERY ceremony and every role are shown again, larger.
        Claude picks the magazine photos, one chapter per ceremony, meeting the story balance, plus cover candidates.
Pass 3  Eye check (skill step 6.5): face crops of the picks; suspected closed eyes get the skill's swap-candidate
        sheets (neighbouring frames in shooting order). Optional: if it fails, the cull still finishes.

Fast = normal API. Economy = Anthropic's Batch API (half price, answers can take a while). Every answer is saved
in 03_analysis/claude/ as soon as it arrives; a re-run or a restart never pays twice.
"""
from __future__ import annotations

import base64, hashlib, io, json, math, os, re, shutil, tempfile, threading, time
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

import core

SKILL_RULES = """You are culling a professional wedding photographer's shoot, following the select-photos skill (v1.0.0). Rules:
- Originals are never edited. You only choose.
- Selection priorities, in order: 1) scene coverage: every ceremony and the flow of the day stay complete;
  2) expression: real emotion, laughter, focus, reactions, warmth between people; 3) composition: the main subject is
  clear, little foreground blocking, background explains the moment; 4) technical quality: focus, motion blur, exposure,
  closed eyes, extreme clipping; 5) no duplicates: from bursts and near-identical frames keep only the strongest.
- Storytelling matters as much as single-image strength: decor and details, both families, rituals, and energetic
  dancing and celebration are story-worthy even when a portrait looks "cleaner".
- Frames that are needed as a record may stay even if slightly soft.
- Closed eyes: judge the main subjects (the couple). Background people with closed eyes are not a reason to reject.
  Group photos are judged strictly. Eyes narrowed by a natural laugh are acceptable.
- A photo with no detectable face is never rejected for that: wide shots, profiles, backs and decor are needed.
- If the main subject is sharp, intended background blur is fine. Sharpness scores are only hints.
- The ceremony names given by the photographer are correct; use them exactly. Never rename a ceremony.
- Always refer to photos by the exact file name printed under them.
- Answer with one JSON object only, no other text.
"""

ROLES = ("decor (venue, mandap, flowers, table, stage), detail (rings, jewellery, outfit, mehndi, hands, food, invitation), "
         "family_bride, family_groom, family_both (parents, siblings, elders with or without the couple), "
         "dance (dancing, garba, baraat energy), ritual (ceremony moments, pheras, pithi, blessings), "
         "couple (bride and groom together), bride, groom, getting_ready, guests (friends, crowd, reactions), wide (scene setter)")

BALANCE_DEFAULT = {"details": "some", "families": True, "dance": "more", "rituals": "normal", "portraits": "normal"}

class CullError(Exception):
    pass

MAX_OUT = 20000   # room for Claude's answer; you only pay for what is actually written

def _client():
    key = core.get_secret("anthropic_api_key")
    if not key: return None
    import anthropic
    return anthropic.Anthropic(api_key=key, max_retries=3, timeout=600)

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
    if not isinstance(obj, dict): raise ValueError("answer is not a JSON object")
    return obj

def _num(v, d):
    try: return int(float(v))
    except Exception: return d

# ----------------------------------------------------------------------------- talking to Claude
class Asker:
    """Runs a set of requests, Fast (parallel normal calls) or Economy (Batch API, half price).
    Answers are cached per request id; an Economy batch id is saved so a restarted app keeps waiting for it."""
    def __init__(self, client, model, economy, cache: Path, usage: dict, job):
        self.client, self.model, self.economy, self.cache, self.usage, self.job = client, model, economy, cache, usage, job
        self.lock = threading.Lock()
        cache.mkdir(parents=True, exist_ok=True)

    def _cf(self, cid): return self.cache / f"{cid}.json"

    def _add_usage(self, u):
        with self.lock:
            self.usage["input"] += getattr(u, "input_tokens", 0) or 0
            self.usage["output"] += getattr(u, "output_tokens", 0) or 0

    def cached(self, cid):
        f = self._cf(cid)
        if f.exists():
            try: return json.loads(f.read_text())
            except Exception: return None
        return None

    def run(self, reqs, label, p0, p1):
        """reqs: list of (cid, build_content_fn, max_tokens). Returns {cid: answer}."""
        out = {cid: self.cached(cid) for cid, _, _ in reqs}
        todo = [r for r in reqs if out[r[0]] is None]
        if todo:
            if self.economy: self._batch(todo, out, label, p0, p1)
            else: self._fast(todo, out, label, p0, p1, len(reqs))
        return out

    def _fast(self, todo, out, label, p0, p1, total):
        from concurrent.futures import ThreadPoolExecutor, as_completed
        done = total - len(todo)
        with ThreadPoolExecutor(max_workers=3) as ex:
            futs = {ex.submit(lambda r: self.ask_one(r[0], r[1](), r[2], f"{label} {r[0]}"), r): r[0] for r in todo}
            try:
                for fu in as_completed(futs):
                    out[futs[fu]] = fu.result(); done += 1
                    core.step(self.job, p0 + (p1 - p0) * done / total, f"{label}: {done} of {total}")
            except Exception:
                for f in futs: f.cancel()
                raise

    def ask_one(self, cid, content, max_tokens, label=""):
        """One normal call. A cut-off answer (stop_reason max_tokens) is retried ONCE with more room, never repeated as is;
        an unreadable answer is retried at most twice. Rate limits and overloads are waited out."""
        import anthropic
        last = None; bad_json = 0; grew = False
        for attempt in range(7):
            try:
                t0 = time.time()
                r = self.client.messages.create(model=self.model, max_tokens=max_tokens, system=SKILL_RULES,
                                                messages=[{"role": "user", "content": content}])
                self._add_usage(r.usage)
                txt = "".join(getattr(b, "text", "") for b in r.content)
                core.log(f"claude {label}: {r.usage.input_tokens} in / {r.usage.output_tokens} out, {time.time() - t0:.0f}s, stop={r.stop_reason}")
                if r.stop_reason == "max_tokens":
                    if grew or max_tokens >= MAX_OUT:
                        raise CullError("Claude's answer was longer than the app allows. Please send me the log file.")
                    max_tokens = MAX_OUT; grew = True
                    core.log(f"claude {label}: answer was cut off; asking once more with room for {max_tokens} tokens")
                    continue
                try:
                    ans = parse_json(txt)
                except Exception as e:
                    last = e; bad_json += 1
                    core.log(f"claude {label}: answer was not JSON ({e}); start: {txt[:200]!r}")
                    if bad_json > 2: break
                    continue
                self._cf(cid).write_text(json.dumps(ans, ensure_ascii=False))
                return ans
            except anthropic.AuthenticationError:
                raise CullError("Claude refused the API key. Open Settings (⚙) and paste a valid Anthropic API key.")
            except anthropic.PermissionDeniedError as e:
                raise CullError(f"Your Anthropic account does not allow this request: {getattr(e, 'message', e)}")
            except anthropic.NotFoundError:
                raise CullError(f"The model '{self.model}' was not found for your API key. Choose another model in Settings.")
            except anthropic.BadRequestError as e:
                msg = getattr(e, "message", str(e))
                if "credit" in msg.lower() or "billing" in msg.lower():
                    raise CullError("Your Anthropic account has no credit left. Add credit at console.anthropic.com and try again; finished work is kept.")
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
        raise CullError(f"Claude did not answer properly ({type(last).__name__}: {last}). "
                        "Everything finished so far is saved: try again to continue from here.")

    def _batch(self, todo, out, label, p0, p1):
        import anthropic
        bf = self.cache / f"batch_{re.sub(r'[^a-z0-9]+', '_', label.lower())}.json"
        state = json.loads(bf.read_text()) if bf.exists() else None
        ids = [cid for cid, _, _ in todo]
        if not state or not set(ids) <= set(state.get("ids", [])):
            core.step(self.job, p0, f"{label}: preparing {len(todo)} requests for the economy queue")
            reqs = [{"custom_id": cid, "params": {"model": self.model, "max_tokens": mt, "system": SKILL_RULES,
                                                  "messages": [{"role": "user", "content": build()}]}} for cid, build, mt in todo]
            try:
                b = self.client.messages.batches.create(requests=reqs)
            except anthropic.AuthenticationError:
                raise CullError("Claude refused the API key. Open Settings (⚙) and paste a valid Anthropic API key.")
            except anthropic.BadRequestError as e:
                raise CullError(f"The economy queue refused the request: {getattr(e, 'message', e)}")
            state = {"id": b.id, "ids": ids, "created": time.time()}
            bf.write_text(json.dumps(state))
            core.log(f"economy batch {label}: {b.id}, {len(reqs)} requests")
        bid = state["id"]
        while True:
            b = self.client.messages.batches.retrieve(bid)
            rc = b.request_counts
            fin = (rc.succeeded or 0) + (rc.errored or 0) + (rc.canceled or 0) + (rc.expired or 0)
            tot = fin + (rc.processing or 0)
            mins = int((time.time() - state["created"]) / 60)
            core.step(self.job, p0 + (p1 - p0) * 0.9 * fin / max(1, tot),
                      f"{label}: economy queue, {fin} of {tot} answered ({mins} min so far; usually minutes, can take longer)")
            if b.processing_status == "ended": break
            time.sleep(float(os.environ.get("ZMS_BATCH_POLL", "20")))
        for e in self.client.messages.batches.results(bid):
            cid = e.custom_id
            if cid not in out or out[cid] is not None: continue
            if e.result.type == "succeeded":
                m = e.result.message; self._add_usage(m.usage)
                txt = "".join(getattr(x, "text", "") for x in m.content)
                if m.stop_reason == "max_tokens":
                    core.log(f"economy {cid}: answer was cut off; will ask again with more room"); continue
                try:
                    ans = parse_json(txt); self._cf(cid).write_text(json.dumps(ans, ensure_ascii=False)); out[cid] = ans
                except Exception as ex:
                    core.log(f"economy {cid}: answer was not JSON ({ex})")
            else:
                core.log(f"economy {cid}: {e.result.type}")
        bf.unlink(missing_ok=True)
        # the few that failed in the queue are asked again at normal speed
        byid = {cid: (build, mt) for cid, build, mt in todo}
        for cid in [c for c in ids if out.get(c) is None]:
            build, mt = byid[cid]
            out[cid] = self.ask_one(cid, build(), MAX_OUT, f"{label} {cid} (retry)")

# ----------------------------------------------------------------------------- helpers
def _sheet(files: list[tuple[str, Path]], out: Path, cols=4, tw=380, th=300, title=""):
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
    if n < 100: album = (int(n * 0.30), int(n * 0.50))
    elif n <= 500: album = (int(n * 0.25), int(n * 0.40))
    else: album = (int(n * 0.20), int(n * 0.35))
    mag = {20: (24, 34), 30: (36, 52), 40: (50, 70), 50: (62, 88), 60: (74, 105)}.get(pages, (int(pages * 1.2), int(pages * 1.75)))
    return {"album": album, "magazine": (min(mag[0], n), min(mag[1], n))}

class Names:
    """Maps whatever Claude writes ('00012_267A0036.jpg', '267a0036', '267A0036.jpg f1') back to the photo."""
    def __init__(self, photos):
        self.by_proxy = {v["proxy"]: k for k, v in photos.items()}
        self.label = {k: core.ordered_label(v.get("i", 0), v["proxy"]) for k, v in photos.items()}
        self.by_low = {}
        for nm, v in photos.items():
            pr = v["proxy"]
            for key in (self.label[nm], pr, nm, Path(pr).stem, Path(nm).stem, Path(Path(pr).stem).stem, Path(self.label[nm]).stem):
                self.by_low.setdefault(key.lower(), nm)
    def get(self, label):
        if not label: return None
        s = str(label).strip().strip("*").strip()
        if s.lower() in self.by_low: return self.by_low[s.lower()]
        for tok in re.split(r"[\s,;()]+", s):
            if tok.lower() in self.by_low: return self.by_low[tok.lower()]
        return None

def _ranges(labels: list[str], cer: dict, nm_of: dict) -> str:
    """'00001-00042: Mandvo; 00043-00090: Pithi / Haldi' for the photos on a set of sheets."""
    out, cur, start, prev = [], None, None, None
    for lab in labels:
        c = cer.get(nm_of[lab]) or "untagged"
        num = lab[:5]
        if c != cur:
            if cur is not None: out.append(f"{start}-{prev}: {cur}")
            cur, start = c, num
        prev = num
    if cur is not None: out.append(f"{start}-{prev}: {cur}")
    return "; ".join(out)

def balance_text(b: dict) -> str:
    b = dict(BALANCE_DEFAULT, **(b or {}))
    t = {"none": "no decor or detail photos", "few": "2-4 decor and detail photos in total", "some": "about 5-8 decor and detail photos spread over the ceremonies",
         "many": "plenty of decor and detail photos (9 or more), grouped so they can share pages"}.get(b["details"], "some decor and detail photos")
    parts = [t]
    if b.get("families"): parts.append("both families must be seen: the bride's side and the groom's side (parents, siblings, elders), with and without the couple")
    parts.append({"less": "only a little dancing", "normal": "some dancing and celebration",
                  "more": "plenty of the strongest, most dramatic dancing and celebration moments"}.get(b["dance"], "some dancing"))
    parts.append({"normal": "the key rituals of each ceremony", "more": "many ritual moments; the rituals are central to this story"}.get(b["rituals"], "the key rituals"))
    parts.append({"few": "only a few couple portraits", "normal": "a good set of couple portraits", "more": "many couple portraits"}.get(b["portraits"], "couple portraits"))
    return "; ".join(parts)

def estimate(slug: str, pages: int = 30) -> dict:
    photos = core.photos_of(slug); pj = core.load_project(slug)
    sheets = math.ceil(len(photos) / 30); batches = math.ceil(sheets / 3)
    cache = core.pdir(slug) / "03_analysis" / "claude"
    done = len(list(cache.glob("p1_*.json"))) if cache.exists() else 0
    left = max(0, batches - done)
    model = core.load_settings().get("model", "claude-sonnet-5-5")
    tin = left * 7000 + 45000; tout = left * 1500 + 9000
    cer = core.ceremony_map(pj, photos)
    return {"photos": len(photos), "sheets": sheets, "batches": batches, "done": min(done, batches), "model": model,
            "input": tin, "output": tout, "usd_fast": core.usd(model, tin, tout), "usd_economy": core.usd(model, tin, tout, True),
            "minutes_fast": max(2, round(left * 25 / 3 / 60 + 3)), "tagged": sum(1 for v in cer.values() if v),
            "spent": round(sum(c.get("usd", 0) for c in pj.get("costs", [])), 2)}

# ----------------------------------------------------------------------------- the pipeline
def cull(job, slug: str, pages: int = 30, economy: bool = False, balance: dict | None = None) -> dict:
    root = core.pdir(slug); pj = core.load_project(slug); photos = core.photos_of(slug)
    if not photos or core.needs_prepare(photos): raise CullError("The photos are not prepared yet. Open the project again to finish preparing.")
    names = sorted(photos, key=lambda n: photos[n]["i"])
    tg = targets(len(names), pages)
    client = _client()
    model = core.load_settings().get("model", "claude-sonnet-5-5")
    usage = {"input": 0, "output": 0}
    balance = dict(BALANCE_DEFAULT, **(balance or pj.get("balance") or {}))
    cer = core.ceremony_map(pj, photos)
    core.log(f"cull start: {slug}, {len(names)} photos, {pages} pages, model={model}, economy={economy}, "
             f"tagged={sum(1 for v in cer.values() if v)}, balance={balance}, {'claude' if client else 'demo'}")
    cost = 0.0
    try:
        if client is None:
            res = demo_cull(photos, names, cer, pj, tg); res["mode"] = "demo"
        else:
            res = claude_cull(job, client, model, economy, root, photos, names, cer, pj, tg, pages, balance, usage)
            res["mode"] = "claude"; res["model"] = model
    finally:
        if client: cost = core.add_cost(slug, "Cull" + (" (economy)" if economy else ""), model, usage, economy)
    pj["balance"] = balance
    write_manifest(slug, pj, photos, res)
    def fin(pj):
        pj["selection"] = {"album": res["album"], "highlights": res["highlights"], "review": res.get("review", []),
                           "replacements": res.get("replacements", []), "cover_candidates": res.get("cover_candidates", []),
                           "mode": res["mode"], "usage": usage, "usd": cost, "economy": economy, "eye_check": res.get("eye_check", "")}
        pj["tags"] = res.get("tags", {})
        pj["balance"] = balance
        iss = pj.setdefault("issue", {})
        iss["pages"] = pages; iss["chapters"] = res.get("chapters", [])
        if (iss.get("cover") or {}).get("image") not in res["highlights"] + res.get("cover_candidates", []): iss.pop("cover", None)
        pj["status"] = "culled"
    core.update_project(slug, fin)
    core.step(job, 1.0, "Culling finished")
    core.log(f"cull done: album {len(res['album'])}, highlights {len(res['highlights'])}, tokens {usage}, ${cost}, eye check {res.get('eye_check')}")
    return {"album": len(res["album"]), "highlights": len(res["highlights"]), "usage": usage, "usd": cost, "mode": res["mode"],
            "eye_check": res.get("eye_check", "")}

def claude_cull(job, client, model, economy, root, photos, names, cer, pj, tg, pages, balance, usage) -> dict:
    an = root / "03_analysis"
    N = Names(photos)
    A = Asker(client, model, economy, an / "claude", usage, job)
    labels = [N.label[n] for n in names]                      # shooting order, as on the skill's contact sheets
    nm_of = {N.label[n]: n for n in names}
    sheets = sorted((an / "contact_sheets").glob("contact_sheet_*.jpg"))
    per, batch = 30, 3
    if len(sheets) != math.ceil(len(labels) / per):
        raise CullError("The contact sheets are incomplete. Open the project again to finish preparing.")
    ceremonies = [c for c in (pj.get("ceremonies") or []) if c]
    tagged = any(cer.values())
    nb = math.ceil(len(sheets) / batch)

    # ------------------------------------------------------------------ pass 1 (skill steps 4-5)
    reqs, files_of = [], {}
    for bi in range(nb):
        chunk = sheets[bi * batch:(bi + 1) * batch]
        files_here = []
        for s in chunk:
            k = int(re.search(r"_(\d+)\.jpg$", s.name).group(1)) - 1
            files_here += labels[k * per:(k + 1) * per]
        rng = _ranges(files_here, cer, nm_of)
        key = hashlib.md5(("|".join(files_here) + "|" + rng).encode()).hexdigest()[:8]
        cid = f"p1_{bi + 1:03d}_{key}"; files_of[cid] = files_here
        notes = [f"{lab}: {', '.join(photos[nm_of[lab]]['flags'])}" for lab in files_here if photos[nm_of[lab]].get("flags")]
        want = max(1, round(len(files_here) * (tg["album"][0] + tg["album"][1]) / 2 / max(1, len(names))))
        cer_line = (f"Ceremony of each photo (set by the photographer, by number): {rng}."
                    if tagged else f"The ceremonies of this wedding, in order: {', '.join(ceremonies)}. Choose the right one for each photo you keep (or 'other').")
        def build(chunk=chunk, files_here=files_here, notes=notes, want=want, cer_line=cer_line):
            return [_img_block(s) for s in chunk] + [{"type": "text", "text":
                f"Contact sheets {', '.join(s.name for s in chunk)} of a {len(names)}-photo wedding, in shooting order (labels are file names).\n"
                f"{cer_line}\n"
                f"Skill steps 4-5: choose the album_select frames, about {want} of the {len(files_here)} shown (more if the moments are strong). "
                f"Keep coverage of every ceremony and keep story-worthy decor, details, family and dancing frames, not only clean portraits.\n"
                f"Quality hints from the skill's scan (only hints): {'; '.join(notes) or 'none'}\n"
                f"For each kept frame give: f = file name, c = ceremony, r = role ({ROLES}), s = hero score 1-5, n = what happens in at most 6 words.\n"
                'Answer with JSON only: {"keep":[{"f":"..","c":"..","r":"..","s":4,"n":".."}]}'}]
        reqs.append((cid, build, 8000))
    ans = A.run(reqs, "Claude is screening the contact sheets", 0.03, 0.62)
    tags, album = {}, []
    for cid, files_here in files_of.items():
        valid = set(files_here)
        for k in (ans.get(cid) or {}).get("keep", []) or []:
            if not isinstance(k, dict): continue
            nm = N.get(k.get("f") or k.get("file"))
            if nm and N.label[nm] in valid:
                c = cer.get(nm) or (k.get("c") if k.get("c") in ceremonies else None) or "Other"
                tags[nm] = {"ceremony": c, "role": str(k.get("r") or "moment"), "score": _num(k.get("s"), 3), "note": str(k.get("n") or "")}
                album.append(nm)
    album = sorted(set(album), key=lambda n: photos[n]["i"])
    if not album: raise CullError("Claude kept no photos in the first round. Please tell me, so I can check the log.")

    # ------------------------------------------------------------------ pass 2 (skill step 5: digest_highlights)
    order = [c for c in ceremonies if any(tags[n]["ceremony"] == c for n in album)]
    if any(tags[n]["ceremony"] == "Other" for n in album): order.append("Other")
    pool = build_pool(album, tags, order, tg, balance)
    sh_dir = an / "pass2"
    pool_sorted = sorted(pool, key=lambda n: photos[n]["i"])
    key = hashlib.md5(("|".join(pool_sorted) + str(pages) + json.dumps(balance, sort_keys=True) + "|".join(order)).encode()).hexdigest()[:8]
    lines = "\n".join(f"{N.label[n]}: {tags[n]['ceremony']}, {tags[n]['role']}, {photos[n].get('orient')}, score {tags[n]['score']}: {tags[n]['note']}" for n in pool_sorted)
    def build2():
        shutil.rmtree(sh_dir, ignore_errors=True)
        sh = []
        for i in range(0, len(pool_sorted), 16):
            part = pool_sorted[i:i + 16]
            sh.append(_sheet([(N.label[n], an / "proxies" / photos[n]["proxy"]) for n in part], sh_dir / f"pool_{i // 16 + 1:02d}.jpg",
                             title=f"Candidates {i + 1}-{i + len(part)} of {len(pool_sorted)}"))
        return [_img_block(s) for s in sh] + [{"type": "text", "text":
            f"These are the strongest candidates of every ceremony, in shooting order, with your earlier notes:\n{lines}\n\n"
            f"Skill step 5 (digest_highlights) for a {pages}-page wedding magazine: choose {tg['magazine'][0]}-{tg['magazine'][1]} photos that tell "
            f"the story of the whole wedding. One chapter per ceremony, using exactly these titles in this order: {', '.join(order)} "
            f"(leave one out only if it has nothing worth printing). Give every ceremony a fair share.\n"
            f"Story balance requested by the photographer: {balance_text(balance)}.\n"
            "Think like a magazine photo editor telling a story, not a judge picking single winners: keep short SEQUENCES that carry a "
            "moment (an arrival, a ritual and the reactions to it, a parent's face, the first dance building up), the emotional reactions "
            "of family and guests, and the in-between moments, alongside the strongest portraits. A beautiful frame that adds a new beat "
            "to the story beats a cleaner frame that repeats one already chosen.\n"
            "Within a chapter keep story order and avoid near-duplicates. Pick each chapter's opener (a strong wide, decor or portrait frame). "
            "Choose 3-4 cover candidates: portrait-orientation frames of the couple, faces clear, heads in the upper third.\n"
            'Answer with JSON only: {"chapters":[{"title":"..","opener":"file","files":["file",...]}],"cover_candidates":["file",...],"why":"one sentence"}'}]
    cid2 = f"p2_{pages}_{key}"
    out2 = A.run([(cid2, build2, 12000)], "Claude is choosing the magazine photos", 0.64, 0.78)[cid2] or {}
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
        fl.sort(key=lambda n: photos[n]["i"])
        title = str(ch.get("title") or "").strip()
        if title not in order:   # keep the photographer's names, never Claude's
            title = max(order, key=lambda c: sum(1 for n in fl if tags.get(n, {}).get("ceremony") == c)) if order else (title or "Chapter")
        ex = next((c for c in chapters if c["title"] == title), None)
        if ex: ex["files"] = sorted(ex["files"] + fl, key=lambda n: photos[n]["i"])
        else: chapters.append({"title": title, "opener": op if op in fl else fl[0], "files": fl})
        highlights += fl
    if not highlights: raise CullError("Claude did not return any highlights in the second round. Press Cull again; finished work is kept.")
    chapters.sort(key=lambda c: order.index(c["title"]) if c["title"] in order else 99)
    for n in highlights:
        if n not in album: album.append(n)
        tags.setdefault(n, {"ceremony": cer.get(n) or "Other", "role": "moment", "score": 3, "note": ""})
    covers = [c for c in (N.get(f) for f in (out2.get("cover_candidates") or [])) if c]

    # ------------------------------------------------------------------ pass 3 (skill step 6.5): optional
    review, replacements, eye_note = [], [], "done"
    try:
        chapters, highlights, covers, album, review, replacements = eye_check(
            job, A, an, photos, N, chapters, highlights, covers, album, tags)
    except Exception as e:
        eye_note = f"skipped ({e})" if isinstance(e, CullError) else f"skipped ({type(e).__name__}: {e})"
        core.log_exc("eye check skipped")
    album = sorted(set(album), key=lambda n: photos[n]["i"])
    return {"album": album, "highlights": highlights, "chapters": chapters, "cover_candidates": covers[:4],
            "review": review, "replacements": replacements, "tags": tags, "why": out2.get("why", ""), "eye_check": eye_note}

def build_pool(album, tags, order, tg, balance, cap=240):
    """Candidates for pass 2: a fair share from every ceremony, and within it the best of every role,
    so decor, family and dance frames reach the final choice even when their hero score is lower."""
    if len(album) <= cap: return list(album)
    want_roles = {"dance": 8 if balance.get("dance") == "more" else 4, "family_bride": 4 if balance.get("families") else 1,
                  "family_groom": 4 if balance.get("families") else 1, "family_both": 4 if balance.get("families") else 1,
                  "decor": {"none": 0, "few": 2, "some": 4, "many": 6}.get(balance.get("details"), 4),
                  "detail": {"none": 0, "few": 2, "some": 3, "many": 6}.get(balance.get("details"), 3),
                  "ritual": 6 if balance.get("rituals") == "more" else 4, "couple": 5, "bride": 2, "groom": 2, "wide": 2, "guests": 2,
                  "getting_ready": 3}
    by_c = {c: [n for n in album if tags[n]["ceremony"] == c] for c in order}
    share = {c: max(8, round(cap * len(v) / max(1, len(album)))) for c, v in by_c.items()}
    pool = []
    for c, items in by_c.items():
        items = sorted(items, key=lambda n: -tags[n]["score"])
        got = []
        for role, k in want_roles.items():
            got += [n for n in items if tags[n]["role"].startswith(role) and n not in got][:k]
        got += [n for n in items if n not in got]
        pool += got[:share[c]]
    if len(pool) > cap:  # trim the lowest scores, but never below 6 per ceremony
        keep = set()
        for c in by_c: keep |= set([n for n in pool if tags[n]["ceremony"] == c][:6])
        rest = sorted([n for n in pool if n not in keep], key=lambda n: -tags[n]["score"])
        pool = list(keep) + rest[:max(0, cap - len(keep))]
    return pool

def eye_check(job, A, an, photos, N, chapters, highlights, covers, album, tags):
    review, replacements = [], []
    core.step(job, 0.8, "Eye check: face crops of the magazine photos")
    hl_dir = Path(tempfile.mkdtemp(prefix="zms_hl_"))
    eye_dir = an / "eye_review_highlights"; shutil.rmtree(eye_dir, ignore_errors=True)
    try:
        for n in highlights:
            shutil.copy2(an / "proxies" / photos[n]["proxy"], hl_dir / N.label[n])
        core._run_script("photo_quality_scan", ["--input", str(hl_dir), "--output", str(an / "highlights_metrics.json"),
                                                 "--eye-review-dir", str(eye_dir), "--cascade-path", str(core.CASCADE)])
    finally:
        shutil.rmtree(hl_dir, ignore_errors=True)
    eyes = sorted(eye_dir.glob("*.jpg"))
    if not eyes: raise RuntimeError("the eye review made no face sheets")
    hkey = hashlib.md5(("|".join(highlights)).encode()).hexdigest()[:8]
    reqs = []
    for i in range(0, len(eyes), 6):
        part = eyes[i:i + 6]
        reqs.append((f"eye_{hkey}_{i // 6 + 1}", lambda part=part: [_img_block(s) for s in part] + [{"type": "text", "text":
            "Skill step 6.5: these are face crops of the chosen magazine photos (label = file name and face number). "
            "List photos where a MAIN subject (bride, groom, or everyone in a group photo) has closed or half-closed eyes, "
            "or a clearly weak expression. Natural laughing eyes are fine. Ignore people in the background. "
            "Use the file name only (without the face number).\n"
            'Answer with JSON only: {"flagged":[{"file":"..","reason":".."}]}'}], 4000))
    ans = A.run(reqs, "Eye check", 0.82, 0.88)
    flagged = []
    for a in ans.values():
        for f in (a or {}).get("flagged") or []:
            nm = N.get(f.get("file")) if isinstance(f, dict) else None
            if nm and nm in highlights and nm not in [x[0] for x in flagged]: flagged.append((nm, f.get("reason", "")))
    if not flagged: return chapters, highlights, covers, album, review, replacements
    core.step(job, 0.9, f"Eye check: looking for better neighbouring frames for {len(flagged)} photos")
    swap_dir = an / "swap_candidates"
    core._run_script("make_swap_candidates", ["--input", str(an / "ordered"), "--output-dir", str(swap_dir),
                                               "--candidates", ",".join(N.label[n] for n, _ in flagged), "--window", "6"])
    reqs = []
    for old, reason in flagged:
        sw = swap_dir / (Path(N.label[old]).stem + "_swap_candidates.jpg")
        if not sw.exists(): continue
        reqs.append((f"swap_{Path(N.label[old]).stem}", lambda sw=sw, old=old, reason=reason: [_img_block(sw), {"type": "text", "text":
            f"Swap candidates for {N.label[old]} (marked with *), flagged because: {reason}. "
            "Pick the neighbouring frame with the same moment and better eyes/expression, or keep the original if none is better. "
            'Answer with JSON only: {"choice":"file name","reason":".."}'}], 2000))
    ans = A.run(reqs, "Eye check swaps", 0.9, 0.97)
    for old, reason in flagged:
        a = ans.get(f"swap_{Path(N.label[old]).stem}") or {}
        new = N.get(a.get("choice")); why = a.get("reason") or reason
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
            tags[new] = dict(tags.get(old, {}), note=(tags.get(old, {}).get("note", "") + " (eye swap)").strip())
        else:
            review.append({"file": old, "reason": reason, "recommended_action": "kept: no better neighbouring frame"})
    return chapters, highlights, covers, album, review, replacements

def demo_cull(photos, names, cer, pj, tg) -> dict:
    """No API key: a simple, clearly labelled pick from the skill's metrics, one chapter per tagged ceremony."""
    good = [n for n in names if "soft" not in photos[n].get("flags", [])]
    step = max(1, len(good) // max(1, tg["magazine"][1]))
    hl = good[::step][:tg["magazine"][1]]
    chapters = []
    for n in hl:
        c = cer.get(n) or "Other"
        ch = next((x for x in chapters if x["title"] == c), None)
        if not ch: chapters.append({"title": c, "opener": n, "files": [n]})
        else: ch["files"].append(n)
    covers = [n for n in hl if photos[n].get("orient") == "portrait"][:4]
    tags = {n: {"ceremony": cer.get(n) or "Other", "role": "moment", "score": 3, "note": ""} for n in good}
    return {"album": good, "highlights": hl, "chapters": chapters, "cover_candidates": covers, "review": [], "replacements": [],
            "tags": tags, "eye_check": "demo"}

def write_manifest(slug, pj, photos, res):
    root = core.pdir(slug)
    man = {
        "source": pj["source"], "source_count": len(photos),
        "selection_policy": ["Untouched original files are used", "From bursts and near-duplicates the strongest expression and composition is kept",
                             "Minimum focus, blur and exposure check done (select-photos quality scan)",
                             "Ceremonies as tagged by the photographer; story balance: " + balance_text(pj.get("balance") or {}),
                             f"Closed-eye check on the magazine photos with swap candidates (skill step 6.5): {res.get('eye_check', '')}",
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


# ----------------------------------------------------------------------------- suggest more for one chapter
def suggest(job, slug: str, chapter: str, count: int = 6) -> dict:
    """Claude picks a few more story photos for one chapter, from its own first-round album (same ceremony), so the
    chapter tells a fuller story. Adds them to the chapter in shooting order."""
    root = core.pdir(slug); pj = core.load_project(slug); photos = core.photos_of(slug)
    ch = next((c for c in (pj.get("issue") or {}).get("chapters", []) if c.get("title") == chapter), None)
    if not ch: raise CullError("That chapter was not found.")
    tags = pj.get("tags") or {}; cer = core.ceremony_map(pj, photos)
    picked = {f for c in pj["issue"]["chapters"] for f in c.get("files", [])}
    album = (pj.get("selection") or {}).get("album") or []
    same = lambda n: (cer.get(n) or (tags.get(n) or {}).get("ceremony")) in (chapter, cer.get(ch["files"][0]) if ch.get("files") else chapter)
    if ch.get("files"):
        t0 = min(photos[n]["i"] for n in ch["files"]); t1 = max(photos[n]["i"] for n in ch["files"])
        near = lambda n: t0 - 60 <= photos[n]["i"] <= t1 + 60
    else:
        near = lambda n: False
    cands = [n for n in album if n in photos and n not in picked and (same(n) or near(n))]
    if not cands: raise CullError("Claude has no other photos from this part of the day in its album. Pick more yourself in the All tab.")
    cands = sorted(cands, key=lambda n: (-_num((tags.get(n) or {}).get("score"), 3), photos[n]["i"]))[:48]
    cands.sort(key=lambda n: photos[n]["i"])
    client = _client()
    if client is None: raise CullError("Add your Anthropic API key in Settings (⚙) to ask Claude for suggestions.")
    model = core.load_settings().get("model", "claude-sonnet-5-5"); usage = {"input": 0, "output": 0}
    A = Asker(client, model, False, root / "03_analysis" / "claude", usage, job)
    N = Names(photos); an = root / "03_analysis"
    key = hashlib.md5(("|".join(cands) + "|" + "|".join(ch.get("files", [])) + str(count)).encode()).hexdigest()[:8]
    def build():
        d = an / "suggest"; shutil.rmtree(d, ignore_errors=True)
        sh = [_sheet([(N.label[n], an / "proxies" / photos[n]["proxy"]) for n in cands[i:i + 16]], d / f"cand_{i // 16 + 1}.jpg",
                     title=f"Candidates {i + 1}-{min(len(cands), i + 16)}") for i in range(0, len(cands), 16)]
        cur = _sheet([(N.label[n], an / "proxies" / photos[n]["proxy"]) for n in ch["files"][:24]], d / "current.jpg",
                     title="Already in this chapter") if ch.get("files") else None
        return ([_img_block(cur)] if cur else []) + [_img_block(s) for s in sh] + [{"type": "text", "text":
            f"This is the '{chapter}' chapter of a wedding magazine. The first sheet shows the photos already in it; the other sheets show "
            f"candidates from the same part of the day. Choose up to {count} candidates that make this chapter tell a fuller story: "
            "missing beats, reactions, family emotion, details that set the scene, the moments in between. No near-duplicates of photos "
            "already in the chapter or of each other.\n"
            'Answer with JSON only: {"add":[{"file":"..","why":"a few words"}]}'}]
    try:
        ans = A.run([(f"suggest_{key}", build, 3000)], "Claude is looking for more story photos", 0.1, 0.9)[f"suggest_{key}"] or {}
    finally:
        cost = core.add_cost(slug, f"Suggest more: {chapter}", model, usage, False)
    add = []
    for a in ans.get("add") or []:
        nm = N.get(a.get("file")) if isinstance(a, dict) else None
        if nm and nm in cands and nm not in add: add.append(nm)
    add = add[:count]
    def upd(pj):
        for c in pj["issue"]["chapters"]:
            if c.get("title") == chapter:
                c["files"] = sorted(set(c.get("files", [])) | set(add), key=lambda n: photos[n]["i"])
                if not c.get("opener") and c["files"]: c["opener"] = c["files"][0]
    core.update_project(slug, upd)
    return {"added": add, "usd": cost}
