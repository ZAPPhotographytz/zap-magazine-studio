"""Turns the chosen photos into a magazine plan (issue.json for the renderer) and renders previews/exports."""
from __future__ import annotations

import json, os, shutil, time, argparse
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
    while len(items) > budget:
        best = None
        for i in range(len(items) - 1):
            a, b = items[i], items[i + 1]
            if len(a["images"]) == 1 and len(b["images"]) == 1:
                s = score(a) + score(b)
                if best is None or s < best[0]: best = (s, i)
        if best is None:
            # merge small grids or drop nothing: stop
            break
        i = best[1]; items[i] = {"images": items[i]["images"] + items[i + 1]["images"]}; del items[i + 1]
    return items

def build_issue(slug: str, use: str = "proxy") -> dict:
    """use = proxy (fast preview) or original (print quality)."""
    root = core.pdir(slug); pj = core.load_project(slug); photos = core.photos_of(slug)
    iss = pj.get("issue", {}); facts = pj.get("facts", {}); tags = pj.get("tags", {}); story = pj.get("story", {})
    def path(nm):
        if use == "original": return str((root / "02_media" / "originals" / nm).resolve())
        return str(root / "03_analysis" / "proxies" / photos[nm]["proxy"])
    chapters = [c for c in iss.get("chapters", []) if c.get("files")]
    pages = int(iss.get("pages", 30))
    budget = page_budget(pages, len(chapters))
    total = sum(len([f for f in c["files"] if f != c.get("opener")]) for c in chapters) or 1
    out_ch = []
    for ci, ch in enumerate(chapters):
        opener = ch.get("opener") or ch["files"][0]
        rest = [f for f in ch["files"] if f != opener]
        share = max(1, round(budget * len(rest) / total)) if rest else 0
        items = ch.get("items") or group_items(rest, tags, photos, share)
        st = (story.get("chapters") or [{}] * len(chapters))[ci] if ci < len(story.get("chapters", [])) else {}
        caps = st.get("captions", {})
        out_items = []
        for it in items:
            ims = it["images"]
            d = {"images": [path(x) for x in ims], "caption": it.get("caption") or caps.get(ims[0], "")}
            if it.get("layout"): d["layout"] = it["layout"]
            if len(ims) == 1: d = {"image": d["images"][0], "caption": d["caption"], **({"layout": it["layout"]} if it.get("layout") else {})}
            out_items.append(d)
        out_ch.append({"title": st.get("title") or ch.get("title", "Chapter %d" % (ci + 1)), "intro": st.get("intro", ""),
                       "opener": path(opener), "items": out_items})
    cov = dict(iss.get("cover") or {})
    cimg = cov.get("image") or (pj.get("selection", {}).get("cover_candidates") or [None])[0] or (chapters[0]["files"][0] if chapters else None)
    cov["image"] = path(cimg) if cimg else None
    if isinstance(cov.get("masthead"), dict) and cov["masthead"].get("logo"):
        cov["masthead"] = dict(cov["masthead"])
    couple = facts.get("couple") or pj["name"]
    issue = {
        "couple": couple, "date": facts.get("date", ""), "venue": facts.get("venue", ""),
        "photographer": facts.get("photographer", "ZAP Photography"),
        "masthead": facts.get("masthead", "ZAP PHOTOGRAPHY"), "issue_label": facts.get("issue_label", "The Wedding Issue"),
        "style": iss.get("style", "luxe"), "cover": cov,
        "opening": story.get("opening") or {"label": "The Story", "title": "Your story goes here",
                                              "body": ["The story of the day is written in the next step. This page shows where it will sit."]},
        "chapters": out_ch,
        "closing": story.get("closing") or {"label": "With love", "title": "Thank you",
                                              "body": ["A closing note for the couple is written in the next step."],
                                              "credits": [["Photography", facts.get("photographer", "ZAP Photography")], ["The Couple", couple]]},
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
