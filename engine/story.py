"""Claude writes the story of the images: opening, an intro per ceremony, captions, closing.
Facts come only from the photographer. The text describes what the photos show. No em-dashes."""
from __future__ import annotations

import hashlib, json, math, re
from pathlib import Path

import core
from cull import Asker, CullError, _client, _sheet, _img_block, Names

TONES = {
    "romantic": "Romantic: warm and emotional, about feeling, glances and closeness. Gentle, never syrupy.",
    "documentary": "Documentary: calm and observant, the day as it unfolded, precise and understated.",
    "poetic": "Poetic: short lyrical lines, more white space, fewer words, images rather than explanations.",
}

RULES = """Writing rules (strict):
- Use ONLY the facts given by the photographer for names, places, dates, relationships, family names and history.
  Never invent a name, a place, a relationship, a backstory or a quote. If a fact is missing, write around it.
- Describe what the photographs show: moments, gestures, light, colour, people's expressions, the setting as seen.
  Do not explain cultural meaning or history at length; one light touch per ceremony at most.
- The ceremony names are the photographer's and are correct. Use them exactly as given.
- Never use em-dashes or en-dashes. Use commas, colons or full stops.
- Avoid cliches: magical, fairytale, happily ever after, a day to remember, tied the knot, match made in heaven,
  love is in the air, special day, once upon a time.
- British-friendly English, elegant magazine register, specific and observed.
- Answer with one JSON object only, no other text."""

def clean(s: str) -> str:
    s = re.sub(r"\s*[—–]\s*", ", ", str(s or ""))
    return re.sub(r",\s*,", ",", s).strip()

def story_inputs(slug: str):
    pj = core.load_project(slug); photos = core.photos_of(slug)
    chapters = [c for c in (pj.get("issue") or {}).get("chapters", []) if c.get("files")]
    if not chapters: raise CullError("Choose the magazine photos first.")
    return pj, photos, chapters

def estimate(slug: str) -> dict:
    pj, photos, chapters = story_inputs(slug)
    n = sum(len(c["files"]) for c in chapters)
    sheets = math.ceil(n / 12)
    model = core.load_settings().get("story_model", "claude-opus-5-5")
    tin = sheets * 1650 + 2500 + n * 30; tout = 600 + n * 30 + len(chapters) * 80
    return {"photos": n, "model": model, "usd": core.usd(model, tin, tout), "usd_economy": core.usd(model, tin, tout, True)}

def write(job, slug: str, tone: str = "romantic", economy: bool = False) -> dict:
    pj, photos, chapters = story_inputs(slug)
    client = _client()
    if client is None: raise CullError("Add your Anthropic API key in Settings (⚙) to write the story with Claude.")
    model = core.load_settings().get("story_model", "claude-opus-5-5")
    facts = pj.get("facts") or {}; tags = pj.get("tags") or {}
    root = core.pdir(slug); an = root / "03_analysis"
    N = Names(photos)
    order = [n for c in chapters for n in c["files"]]
    lines, sheet_files = [], []
    for c in chapters:
        lines.append(f"\n## {c['title']}")
        for n in c["files"]:
            t = tags.get(n) or {}
            lines.append(f"{N.label[n]}: {t.get('role', '')}{', ' + t['note'] if t.get('note') else ''}" + (" (chapter opener)" if n == c.get("opener") else ""))
    fact_lines = "\n".join(f"- {k}: {v}" for k, v in [
        ("Couple (as printed)", facts.get("couple") or pj["name"]), ("Date", facts.get("date")), ("Venue", facts.get("venue")),
        ("City / country", facts.get("city")), ("Bride's family", facts.get("bride_family")), ("Groom's family", facts.get("groom_family")),
        ("How they met", facts.get("how_met")), ("A quote from the couple (use word for word or not at all)", facts.get("quote")),
        ("Photographer's notes", facts.get("notes"))] if v)
    usage = {"input": 0, "output": 0}
    A = Asker(client, model, economy, an / "claude", usage, job)
    key = hashlib.md5(json.dumps([order, [c["title"] for c in chapters], facts, tone, lines], sort_keys=True).encode()).hexdigest()[:10]
    def build():
        d = an / "story_sheets"
        import shutil; shutil.rmtree(d, ignore_errors=True)
        sh = []
        for i in range(0, len(order), 12):
            part = order[i:i + 12]
            sh.append(_sheet([(N.label[n], an / "proxies" / photos[n]["proxy"]) for n in part], d / f"story_{i // 12 + 1:02d}.jpg",
                             cols=4, tw=380, th=300, title=f"Magazine photos {i + 1}-{i + len(part)} of {len(order)}"))
        return [_img_block(s) for s in sh] + [{"type": "text", "text":
            f"You are writing a wedding magazine issue made by ZAP Photography. The sheets show every photo in the magazine, in order.\n"
            f"Tone: {TONES.get(tone, TONES['romantic'])}\n\n{RULES}\n\n"
            f"Facts from the photographer (the only facts you may use):\n{fact_lines or '- (none given: do not name anyone)'}\n\n"
            f"The chapters (ceremonies, in order) and their photos with earlier notes:{chr(10).join(lines)}\n\n"
            "Write:\n"
            "- opening: title (3-6 words) and body: 2-3 short paragraphs, 120-170 words in total, about the couple and the wedding as the photos show it.\n"
            "- for every chapter, using its exact title: intro of 25-45 words about what that ceremony looked and felt like in these photos.\n"
            "- captions: 6-16 words each for about two thirds of the photos (the strongest moments; not every photo). Key = file name.\n"
            "- closing: title (2-5 words) and body: 1-2 short paragraphs, 40-90 words, a warm ending for the couple.\n"
            'Answer with JSON only: {"opening":{"title":"..","body":[".."]},"chapters":[{"title":"..","intro":"..","captions":{"file":"caption"}}],'
            '"closing":{"title":"..","body":[".."]}}'}]
    cid = f"story_{key}"
    try:
        ans = A.run([(cid, build, 16000)], "Claude is writing the story", 0.05, 0.9)[cid] or {}
    finally:
        cost = core.add_cost(slug, "Story" + (" (economy)" if economy else ""), model, usage, economy)
    titles = [c["title"] for c in chapters]
    out_ch = {}
    for ch in ans.get("chapters") or []:
        if not isinstance(ch, dict): continue
        t = str(ch.get("title") or "").strip()
        if t not in titles:
            t = next((x for x in titles if x.lower() in t.lower() or t.lower() in x.lower()), None)
            if not t: continue
        caps = {}
        for k, v in (ch.get("captions") or {}).items():
            nm = N.get(k)
            if nm: caps[nm] = clean(v)
        out_ch[t] = {"intro": clean(ch.get("intro", "")), "captions": caps}
    def para(x): return [clean(p) for p in (x if isinstance(x, list) else [x]) if str(p).strip()]
    op = ans.get("opening") or {}; cl = ans.get("closing") or {}
    story = {"tone": tone, "model": model,
             "opening": {"label": "The Story", "title": clean(op.get("title", "")), "body": para(op.get("body", []))},
             "chapters": {t: out_ch.get(t, {"intro": "", "captions": {}}) for t in titles},
             "closing": {"label": "With love", "title": clean(cl.get("title", "")), "body": para(cl.get("body", []))}}
    core.update_project(slug, lambda pj: pj.__setitem__("story", story))
    core.step(job, 1.0, "Story written")
    return {"usd": cost, "chapters": len(out_ch), "captions": sum(len(c["captions"]) for c in out_ch.values())}
