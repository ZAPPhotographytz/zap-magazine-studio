"""Turns the chosen photos into a magazine plan (issue.json for the renderer) and renders previews/exports."""
from __future__ import annotations

import json, os, shutil, time, argparse, re as re_
from pathlib import Path
from PIL import Image

import core
import wedding_magazine as wm
wm.FONTS = str(core.ENGINE / "magazine" / "fonts"); wm.ASSETS = str(core.ENGINE / "magazine" / "assets")

def page_budget(pages: int, n_chapters: int) -> int:
    return max(1, pages - 3 - n_chapters)   # cover + opening + one divider per chapter + closing

def group_items(files: list[str], tags: dict, photos: dict, budget: int, manual: dict | None = None) -> list[dict]:
    """Groups a chapter's photos into page items. Details go 3-4 to a grid; if there are more photos than
    pages, neighbouring portraits/moments are paired (duo). Manual groupings from the app are kept."""
    manual = manual or {}
    items, buf = [], []
    def flush():
        while buf:
            n = len(buf)
            take = 4 if (n >= 4 and n != 5) else (3 if n in (3, 5) else n)
            items.append({"images": buf[:take]}); del buf[:take]
    for f in files:
        role = str((tags.get(f) or {}).get("role") or "")
        if role.startswith(("detail", "decor")): buf.append(f); continue
        flush(); items.append({"images": [f]})
    flush()
    # too many pages: pair neighbouring single portraits (lowest scores first)
    def score(it): return min(int((tags.get(x) or {}).get("score", 3)) for x in it["images"])
    # too many pages: merge neighbours, weakest first: two singles into a duo, then into grids of 3, then 4
    for limit in (2, 3, 4):
        while len(items) > budget:
            best = None
            for i in range(len(items) - 1):
                a, b = items[i], items[i + 1]
                if len(a["images"]) + len(b["images"]) <= limit:
                    s = score(a) + score(b)
                    if best is None or s < best[0]: best = (s, i)
            if best is None: break
            i = best[1]; items[i] = {"images": items[i]["images"] + items[i + 1]["images"]}; del items[i + 1]
    return items

def tidy(s) -> str:
    """'Upanga Ismaili Jamaat Khana, ' -> 'Upanga Ismaili Jamaat Khana' (no stray commas or spaces)."""
    s = re_.sub(r"\s*,\s*(,\s*)+", ", ", str(s or "")).strip()
    return s.strip(",; ").strip()

def build_issue(slug: str, use: str = "proxy") -> dict:
    """use = proxy (fast preview) or original (print quality)."""
    root = core.pdir(slug); pj = core.load_project(slug); photos = core.photos_of(slug)
    iss = pj.get("issue", {}); facts = pj.get("facts", {}); tags = pj.get("tags", {}); story = pj.get("story") or {}
    def path(nm):
        if use == "original": return str((root / "02_media" / "originals" / nm).resolve())
        return str(root / "03_analysis" / "proxies" / photos[nm]["proxy"])
    chapters = [c for c in iss.get("chapters", []) if c.get("files")]
    pages = int(iss.get("pages", 30))
    sch = story.get("chapters") or {}
    if isinstance(sch, list): sch = {}   # older format
    # story pages (features, quotes, In their words, the photographer's note) take pages too
    feats_of = {}
    for ch in chapters:
        st = sch.get(ch.get("title")) or {}
        used = {ch.get("opener")}; fl = []
        for f in st.get("features") or []:
            nm = f.get("photo") if f.get("photo") in ch["files"] and f.get("photo") not in used else None
            if nm is None:   # pick an unused portrait frame of this chapter
                nm = next((x for x in ch["files"] if x not in used and photos.get(x, {}).get("orient") == "portrait"), None) or \
                     next((x for x in ch["files"] if x not in used), None)
            if nm and f.get("body"): used.add(nm); fl.append({"photo": nm, "body": f["body"]})
        feats_of[ch.get("title")] = fl
    # story pages are capped to the magazine size: about 30% of the pages at most, biggest chapters first
    cap = max(2, int(pages * 0.3) - max(0, len(chapters) - 8)) - (1 if story.get("qa") else 0) - (1 if (story.get("note") or {}).get("body") else 0)
    quotes_of = {c.get("title"): list((sch.get(c.get("title")) or {}).get("quotes") or []) for c in chapters}
    order_ = sorted(chapters, key=lambda c: -len(c["files"]))
    kept_f = {c.get("title"): [] for c in chapters}; kept_q = {c.get("title"): [] for c in chapters}; n = 0
    for rnd in range(3):
        for c in order_:
            t = c.get("title")
            if n < cap and len(feats_of[t]) > rnd: kept_f[t].append(feats_of[t][rnd]); n += 1
    for rnd in range(2):
        for c in order_:
            t = c.get("title")
            if n < cap and len(quotes_of[t]) > rnd: kept_q[t].append(quotes_of[t][rnd]); n += 1
    feats_of = kept_f
    n_story = n
    n_story += (1 if story.get("qa") else 0) + (1 if (story.get("note") or {}).get("body") else 0)
    budget = max(1, page_budget(pages, len(chapters)) - n_story)
    feat_photos = {f["photo"] for v in feats_of.values() for f in v}
    total = sum(len([f for f in c["files"] if f != c.get("opener") and f not in feat_photos]) for c in chapters) or 1
    out_ch = []
    for ci, ch in enumerate(chapters):
        opener = ch.get("opener") if ch.get("opener") in ch["files"] else ch["files"][0]
        rest = [f for f in ch["files"] if f != opener and f not in feat_photos]
        share = max(1, round(budget * len(rest) / total)) if rest else 0
        items = ch.get("items") or group_items(rest, tags, photos, share)
        st = sch.get(ch.get("title")) or {}
        caps = st.get("captions", {})
        out_items = []
        for it in items:
            ims = it["images"]
            cap = it.get("caption") or next((caps[x] for x in ims if caps.get(x)), "")
            if len(ims) == 1: d = {"image": path(ims[0]), "caption": cap}
            else: d = {"images": [path(x) for x in ims], "caption": cap}
            if it.get("layout"): d["layout"] = it["layout"]
            out_items.append(d)
        out_ch.append({"title": ch.get("title") or "Chapter %d" % (ci + 1), "intro": st.get("intro", ""), "opener": path(opener), "items": out_items,
                       "features": [{"image": path(f["photo"]), "body": f["body"]} for f in feats_of.get(ch.get("title"), [])],
                       "quotes": [{"text": q["text"], "who": q.get("who", "")} for q in kept_q.get(ch.get("title"), []) if q.get("text")]})
    cov = dict(iss.get("cover") or {})
    cimg = cov.get("image") or (pj.get("selection", {}).get("cover_candidates") or [None])[0] or (chapters[0]["files"][0] if chapters else None)
    cov["image"] = path(cimg) if cimg and cimg in photos else None
    cov.setdefault("masthead", facts.get("masthead") or "ZAP")
    couple = tidy(facts.get("couple")) or pj["name"]
    credits = [["Photography", tidy(facts.get("photographer")) or "ZAP Photography"], ["The Couple", couple]]
    if tidy(facts.get("bride_family")): credits.append(["The bride's family", tidy(facts["bride_family"])])
    if tidy(facts.get("groom_family")): credits.append(["The groom's family", tidy(facts["groom_family"])])
    if tidy(facts.get("venue")): credits.append(["Venue", tidy(facts["venue"])])
    nt = story.get("note") or {}
    note = None
    if nt.get("body"):
        allp = [f for c in chapters for f in c["files"]]
        nimg = next((x for x in reversed(allp) if x not in feat_photos and photos.get(x, {}).get("orient") == "portrait"), None)
        note = {"label": "ZAP Photography", "title": nt.get("title") or "From behind the camera", "body": nt["body"], "image": path(nimg) if nimg else None}
    op = story.get("opening") or {}
    cl = story.get("closing") or {}
    issue = {
        "couple": couple, "date": tidy(facts.get("date")), "venue": ", ".join(x for x in [tidy(facts.get("venue")), tidy(facts.get("city"))] if x),
        "photographer": facts.get("photographer") or "ZAP Photography",
        "masthead": facts.get("masthead") or "ZAP", "issue_label": facts.get("issue_label") or "The Wedding Issue",
        "style": iss.get("style", "luxe"), "cover": cov,
        "qa": {"pairs": [[x["q"], x["a"]] for x in (story.get("qa") or []) if x.get("a")]},
        "note": note or {},
        "opening": {"label": op.get("label", "The Story"), "title": op.get("title") or "Your story goes here", "standfirst": op.get("standfirst", ""),
                    "body": op.get("body") or ["The story of the day is written in the Story step. This page shows where it will sit."]},
        "chapters": out_ch,
        "closing": {"label": cl.get("label", "With love"), "title": cl.get("title") or "Thank you",
                    "body": cl.get("body") or ["A closing note for the couple is written in the Story step."], "credits": credits},
    }
    return issue

def _resolved(issue: dict) -> dict:
    """Same as wedding_magazine.resolve but paths are already absolute."""
    return wm.resolve(issue, "/")

def render_preview(job, slug: str) -> dict:
    root = core.pdir(slug)
    issue = build_issue(slug, "proxy")
    if not issue["chapters"] or not issue["cover"]["image"]:
        raise ValueError("Choose some photos first.")
    (root / "04_plan" / "issue_preview.json").write_text(json.dumps(issue, indent=1, ensure_ascii=False))
    iss = _resolved(issue)
    pages = wm.plan_pages(iss)
    out = root / "04_plan" / "preview"; shutil.rmtree(out, ignore_errors=True); out.mkdir(parents=True)
    stamp = int(time.time())
    files = []
    for i, (kind, payload) in enumerate(pages, 1):
        core.step(job, i / (len(pages) + 1), f"Laying out page {i} of {len(pages)}")
        c = wm.render_page(iss, issue["style"], kind, payload, i)
        im = c.im.resize((800, 1000), Image.LANCZOS)
        fn = f"p{i:02d}_{stamp}.jpg"; im.save(out / fn, quality=86)
        info = {"num": i, "kind": kind, "file": fn}
        if kind == "cover" and getattr(c, "cover_trim", None): info["trim"] = c.cover_trim
        files.append(info)
    pj = core.load_project(slug); pj["preview"] = {"pages": files, "made": stamp}; core.save_project(slug, pj)
    return {"pages": files}


# ----------------------------------------------------------------------------- choose: live cover + style previews
def cover_preview(slug: str, cover: dict | None = None, style: str | None = None) -> dict:
    """Renders the cover with the given settings (not saved) at preview size."""
    root = core.pdir(slug)
    issue = build_issue(slug, "proxy")
    if cover is not None:
        photos = core.photos_of(slug)
        c = dict(cover)
        img = c.get("image")
        c["image"] = str(root / "03_analysis" / "proxies" / photos[img]["proxy"]) if img in photos else issue["cover"]["image"]
        c.setdefault("masthead", issue["cover"].get("masthead", "ZAP"))
        issue["cover"] = c
    if not issue["cover"].get("image"): raise ValueError("Choose a cover photo first.")
    iss = _resolved(issue)
    pg = wm.render_page(iss, style or issue["style"], "cover", None, 1)
    out = root / "04_plan" / "choose"; out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("cover_*.jpg"):
        try: old.unlink()
        except Exception: pass
    fn = f"cover_{int(time.time() * 1000)}.jpg"
    pg.im.resize((960, 1200), Image.LANCZOS).save(out / fn, quality=88)
    return {"file": "04_plan/choose/" + fn, "trim": getattr(pg, "cover_trim", None)}

def style_previews(job, slug: str) -> dict:
    root = core.pdir(slug); issue = build_issue(slug, "proxy")
    iss = _resolved(issue); pages = wm.plan_pages(iss)
    inside = next(((k, p) for k, p in pages if k in ("hero", "side", "duo")), pages[1])
    out = root / "04_plan" / "choose"; out.mkdir(parents=True, exist_ok=True)
    res = {}
    for i, st in enumerate(["classic", "luxe", "minimal"]):
        core.step(job, (i + 0.5) / 3, f"Rendering {wm.STYLES[st]['name']}")
        a = wm.render_page(iss, st, "cover", None, 1).im.resize((480, 600), Image.LANCZOS)
        b = wm.render_page(iss, st, inside[0], inside[1], 5).im.resize((480, 600), Image.LANCZOS)
        sheet = Image.new("RGB", (980, 600), (20, 18, 16)); sheet.paste(a, (0, 0)); sheet.paste(b, (500, 0))
        fn = f"style_{st}.jpg"; sheet.save(out / fn, quality=86); res[st] = "04_plan/choose/" + fn
    core.update_project(slug, lambda pj: pj.__setitem__("style_previews", {"files": res, "at": time.time()}))
    return res

# ----------------------------------------------------------------------------- export
def export(job, slug: str, pdf: bool = True, flipbook: bool = True, psd: bool = False, jpg_ig: bool = False, jpg_full: bool = False) -> dict:
    """Builds the issue from the full-resolution originals into ~/ZAP Magazine Studio/Exports/<project>/."""
    pj = core.load_project(slug)
    issue = build_issue(slug, "original")
    if not issue["chapters"] or not issue["cover"].get("image"): raise ValueError("Choose the magazine photos and a cover first.")
    for ch in issue["chapters"]:
        for it in ch["items"]:
            for f in it.get("images") or [it["image"]]:
                if not os.path.exists(f): raise ValueError(f"An original photo is missing (is the drive connected?): {f}")
    out = core.HOME / "Exports" / core.slugify(pj["name"])
    stamp = time.strftime("%Y-%m-%d_%H%M")
    dest = out / stamp
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "issue.json").write_text(json.dumps(issue, indent=1, ensure_ascii=False))
    iss = _resolved(issue); pages = wm.plan_pages(iss)
    style = issue["style"]
    if psd: iss["_assets"] = str(dest / "psd" / "cover_assets")
    tmp = dest / "_pages"; tmp.mkdir(exist_ok=True)
    files, spec_pages = [], []
    for i, (kind, payload) in enumerate(pages, 1):
        core.step(job, 0.05 + 0.75 * i / len(pages), f"Print quality: page {i} of {len(pages)}")
        c = wm.render_page(iss, style, kind, payload, i)
        fp = tmp / f"p{i:02d}.jpg"; c.im.save(fp, quality=95, subsampling=0, dpi=(300, 300))
        files.append(str(fp)); spec_pages.append(dict(num=i, kind=kind, els=c.els))
    name = wm.safe(issue["couple"]) + "_" + wm.safe(issue.get("issue_label", "Wedding_Issue"))
    res = {"folder": str(dest), "pages": len(files)}
    if pdf:
        core.step(job, 0.83, "Writing the print PDF")
        pf = dest / (name + "_Print_300ppi.pdf")
        wm.jpegs_to_pdf(files, str(pf), 8 * 72, 10 * 72, title=f"{issue['couple']} · {issue.get('issue_label', '')}", author=issue["photographer"])
        res["pdf"] = str(pf); res["pdf_mb"] = round(pf.stat().st_size / 1e6, 1)
    if flipbook:
        core.step(job, 0.88, "Making the flipbook")
        fb = dest / "flipbook"; (fb / "pages").mkdir(parents=True, exist_ok=True)
        for i, fp in enumerate(files, 1):
            Image.open(fp).resize((1600, 2000), Image.LANCZOS).save(fb / "pages" / f"p{i:02d}.jpg", quality=88)
        st = wm.STYLES[style]
        tpl = open(os.path.join(wm.ASSETS, "flipbook_template.html")).read()
        html = (tpl.replace("__TITLE__", wm.esc(issue["couple"] + " · " + issue.get("issue_label", "")))
                   .replace("__COUPLE__", wm.esc(issue["couple"])).replace("__LABEL__", wm.esc(issue.get("issue_label", "")))
                   .replace("__SUB__", wm.esc("  ·  ".join(x for x in [issue.get("date"), issue.get("venue")] if x)))
                   .replace("__CREDIT__", wm.esc("Photography by " + issue["photographer"])).replace("__N__", str(len(files)))
                   .replace("__BG__", "#" + ("1c1714" if style != "minimal" else "111111"))
                   .replace("__ACCENT__", "#" + st["accent"] if style != "minimal" else "#bbbbbb"))
        (fb / "index.html").write_text(html)
        res["flipbook"] = str(fb)
    if psd:
        core.step(job, 0.94, "Writing the Photoshop script for layered PSDs")
        pd = dest / "psd"; pd.mkdir(exist_ok=True)
        spec = dict(couple=issue["couple"], style=style, fonts=wm.STYLES[style]["psd"], w=wm.W, h=wm.H, pages=spec_pages, name=name)
        js = open(os.path.join(wm.ASSETS, "build_psd_template.jsx")).read().replace("/*__SPEC__*/", json.dumps(spec, ensure_ascii=True))
        jf = pd / f"Build_{name}_PSDs.jsx"; jf.write_text(js)
        res["psd_script"] = str(jf)
    if jpg_ig:
        core.step(job, 0.96, "Single pages for Instagram")
        ig = dest / "Instagram_1080x1350"
        for i, fp in enumerate(files, 1):
            post = (i - 1) // 20
            a, b = post * 20 + 1, min(len(files), post * 20 + 20)
            d = ig / (f"Post_{post + 1}_pages_{a:02d}-{b:02d}" if len(files) > 20 else f"Post_pages_01-{len(files):02d}")
            d.mkdir(parents=True, exist_ok=True)
            Image.open(fp).resize((1080, 1350), Image.LANCZOS).save(d / f"{name}_{i:02d}.jpg", quality=95, subsampling=0)
        res["instagram"] = str(ig); res["instagram_posts"] = (len(files) + 19) // 20
    if jpg_full:
        core.step(job, 0.97, "Single pages at full size")
        fd = dest / "Pages_JPEG_2400x3000"; fd.mkdir(exist_ok=True)
        for i, fp in enumerate(files, 1): shutil.copy2(fp, fd / f"{name}_{i:02d}.jpg")
        res["jpeg_full"] = str(fd)
    contact = dest / (name + "_pages.jpg")
    wm.contact(files, str(contact), f"{issue['couple']} · {len(files)} pages")
    shutil.rmtree(tmp, ignore_errors=True)
    res["contact"] = str(contact)
    core.update_project(slug, lambda pj: pj.setdefault("exports", []).append(dict(res, at=time.time())))
    core.log(f"export {slug}: {res}")
    return res


def page_count(slug: str) -> dict:
    """How many pages the current picks make, without rendering, and how many photos fit the target size."""
    issue = build_issue(slug, "proxy")
    pj = core.load_project(slug)
    target = int((pj.get("issue") or {}).get("pages", 30))
    if not issue["chapters"] or not issue["cover"].get("image"): return {"pages": 0, "target": target, "photos": 0}
    pages = wm.plan_pages(_resolved(issue))
    photos = sum(len(c.get("files", [])) for c in (pj.get("issue") or {}).get("chapters", []))
    story = sum(1 for k, _ in pages if k in ("feature", "quote", "qa"))
    nch = len(issue["chapters"])
    room = max(0, target - 3 - nch - story)
    lo, hi = nch + int(room * 1.4), nch + int(room * 2.0)
    return {"pages": len(pages), "target": target, "photos": photos, "fit_low": lo, "fit_high": hi}
