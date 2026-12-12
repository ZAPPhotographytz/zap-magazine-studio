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
    tin = sheets * 1650 + 4000 + n * 30; tout = 1800 + n * 25 + len(chapters) * 350
    return {"photos": n, "model": model, "usd": core.usd(model, tin, tout), "usd_economy": core.usd(model, tin, tout, True)}

def their_words(pj: dict) -> tuple[list, str]:
    """The couple's answers (refined where available, else as given) and the photographer's note."""
    from interview import questions
    iv = pj.get("interview") or {}; qs = dict(questions(pj))
    out = []
    for k, q in qs.items():
        raw = (iv.get("answers") or {}).get(k, "").strip(); ref = (iv.get("refined") or {}).get(k, "").strip()
        if raw or ref: out.append((k, q, raw, ref or raw))
    note = (iv.get("note_refined") or iv.get("note") or "").strip()
    return out, note

def write(job, slug: str, tone: str = "romantic", economy: bool = False) -> dict:
    pj, photos, chapters = story_inputs(slug)
    client = _client()
    if client is None: raise CullError("Add your Anthropic API key in Settings (⚙) to write the story with Claude.")
    model = core.load_settings().get("story_model", "claude-opus-5-5")
    facts = pj.get("facts") or {}; tags = pj.get("tags") or {}
    root = core.pdir(slug); an = root / "03_analysis"
    N = Names(photos)
    order = [n for c in chapters for n in c["files"]]
    words, note = their_words(pj)
    # story pages sized to the magazine: about a fifth of the pages, given to the biggest chapters
    pages = int((pj.get("issue") or {}).get("pages", 30))
    total_f = max(1, round(pages * 0.2)); total_q = max(1, round(pages * 0.08)) if words else 0
    alloc = {c["title"]: 0 for c in chapters}
    big = sorted(chapters, key=lambda c: -len(c["files"]))
    while total_f > 0 and any(len(c["files"]) >= 4 for c in big):
        for c in big:
            if total_f <= 0: break
            if len(c["files"]) >= 4 + 6 * alloc[c["title"]]: alloc[c["title"]] += 1; total_f -= 1
        if all(len(c["files"]) < 4 + 6 * alloc[c["title"]] for c in big): break
    lines = []
    for c in chapters:
        n_feat = alloc[c["title"]]
        lines.append(f"\n## {c['title']}  ({len(c['files'])} photos; write {n_feat} feature passage(s))")
        for n in c["files"]:
            t = tags.get(n) or {}
            lines.append(f"{N.label[n]}: {t.get('role', '')}, {photos[n].get('orient', '')}{', ' + t['note'] if t.get('note') else ''}"
                         + (" (chapter opener)" if n == c.get("opener") else ""))
    fact_lines = "\n".join(f"- {k}: {v}" for k, v in [
        ("Couple (as printed)", facts.get("couple") or pj["name"]), ("Date", facts.get("date")), ("Venue", facts.get("venue")),
        ("City / country", facts.get("city")), ("Bride's family", facts.get("bride_family")), ("Groom's family", facts.get("groom_family")),
        ("Photographer's notes", facts.get("notes"))] if v)
    word_lines = "\n".join(f"[{k}] {q}\n  their words: {raw}" + (f"\n  refined: {ref}" if ref != raw else "") for k, q, raw, ref in words)
    usage = {"input": 0, "output": 0}
    A = Asker(client, model, economy, an / "claude", usage, job)
    key = hashlib.md5(json.dumps([order, [c["title"] for c in chapters], facts, tone, lines, words, note, "v2"], sort_keys=True).encode()).hexdigest()[:10]
    def build():
        d = an / "story_sheets"
        import shutil; shutil.rmtree(d, ignore_errors=True)
        sh = []
        for i in range(0, len(order), 12):
            part = order[i:i + 12]
            sh.append(_sheet([(N.label[n], an / "proxies" / photos[n]["proxy"]) for n in part], d / f"story_{i // 12 + 1:02d}.jpg",
                             cols=4, tw=380, th=300, title=f"Magazine photos {i + 1}-{i + len(part)} of {len(order)}"))
        return [_img_block(s) for s in sh] + [{"type": "text", "text":
            "You are the feature writer of a wedding magazine made by ZAP Photography. Readers should READ this issue like a magazine story, "
            "not just look at pictures. The sheets show every photo in the issue, in order.\n"
            f"Tone: {TONES.get(tone, TONES['romantic'])}\n\n{RULES}\n"
            "- Tell a story that moves forward through the issue: who these two people are (from their own words), how they came here, "
            "the people around them, and how the day unfolded. Each part should lead into the next ('Later...', 'By the time...').\n"
            "- The photos are evidence for the story, not the subject of it. Do NOT describe photos ('she leans back', 'golden light settles'). "
            "Write about people, feelings they expressed, relationships and moments, the way a magazine journalist would.\n"
            "- Quotes: use ONLY the couple's own words given below, word for word (you may shorten a quote but never change or add words). "
            "Never invent a quote. If there are no answers, write no quotes.\n\n"
            f"Facts from the photographer (the only facts you may use):\n{fact_lines or '- (none given: do not name anyone)'}\n\n"
            f"In the couple's own words:\n{word_lines or '(no answers given: write from the photos only, without inventing a backstory)'}\n\n"
            + (f"The photographer's own note about this couple (his voice): {note}\n\n" if note else "")
            + f"The chapters (in order) and their photos, with earlier notes:{chr(10).join(lines)}\n\n"
            "Write:\n"
            "- opening: title (3-6 words), standfirst (one or two sentences, 20-35 words, that make people want to read), and body: "
            "3-4 paragraphs, 180-260 words in total, opening the story.\n"
            "- qa: 3-5 of the couple's answers for an 'In their words' page: q = a short question, a = their answer (refined version, "
            "trimmed to 25-60 words, their facts and phrases unchanged). Empty list if there are no answers.\n"
            "- for every chapter, with its exact title: intro (20-40 words, the next beat of the story; for chapters with 0 feature passages "
            "the intro carries that part of the story); features: exactly the number of passages asked for above (0 means none), each 90-150 words "
            "of narrative continuing the story, in 1-2 paragraphs, each paired with one photo of that chapter (prefer a portrait frame; never the "
            f"opener); quotes: pull quotes from the couple's words, at most {total_q} in the whole issue, placed where they fit the story best "
            "(text + who, e.g. 'Zainita' or 'Akbar and Zainita'); captions: story-like lines (8-18 words) for at most a quarter of the "
            "photos, only where a line adds something the story has not said.\n"
            + ("- note: the photographer's note as a short column titled 'From behind the camera' (80-140 words, first person, his facts only).\n" if note else "")
            + "- closing: title (2-5 words) and body: 1-2 paragraphs, 50-100 words, ending the story.\n"
            'Answer with JSON only: {"opening":{"title":"..","standfirst":"..","body":[".."]},"qa":[{"q":"..","a":".."}],'
            '"chapters":[{"title":"..","intro":"..","features":[{"photo":"file","body":[".."]}],"quotes":[{"text":"..","who":".."}],'
            '"captions":{"file":"line"}}],' + ('"note":{"title":"From behind the camera","body":[".."]},' if note else "")
            + '"closing":{"title":"..","body":[".."]}}'}]
    cid = f"story_{key}"
    try:
        ans = A.run([(cid, build, 16000)], "Claude is writing the story", 0.05, 0.9)[cid] or {}
    finally:
        cost = core.add_cost(slug, "Story" + (" (economy)" if economy else ""), model, usage, economy)
    def para(x): return [clean(p) for p in (x if isinstance(x, list) else [x]) if str(p).strip()]
    titles = [c["title"] for c in chapters]
    files_of = {c["title"]: set(c["files"]) for c in chapters}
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
            if nm and nm in files_of[t]: caps[nm] = clean(v)
        feats = []
        for f in ch.get("features") or []:
            if not isinstance(f, dict): continue
            nm = N.get(f.get("photo"))
            if not nm or nm not in files_of[t]: nm = None
            body = para(f.get("body", []))
            if body: feats.append({"photo": nm, "body": body})
        quotes = [{"text": clean(q.get("text", "")), "who": clean(q.get("who", ""))} for q in (ch.get("quotes") or [])
                  if isinstance(q, dict) and str(q.get("text", "")).strip() and words]
        out_ch[t] = {"intro": clean(ch.get("intro", "")), "features": feats, "quotes": quotes, "captions": caps}
    op = ans.get("opening") or {}; cl = ans.get("closing") or {}; nt = ans.get("note") or {}
    story = {"tone": tone, "model": model, "version": 2,
             "opening": {"label": "The Story", "title": clean(op.get("title", "")), "standfirst": clean(op.get("standfirst", "")), "body": para(op.get("body", []))},
             "qa": [{"q": clean(x.get("q", "")), "a": clean(x.get("a", ""))} for x in (ans.get("qa") or []) if isinstance(x, dict) and x.get("a") and words],
             "chapters": {t: out_ch.get(t, {"intro": "", "features": [], "quotes": [], "captions": {}}) for t in titles},
             "note": {"title": clean(nt.get("title") or "From behind the camera"), "body": para(nt.get("body", []))} if note else {},
             "closing": {"label": "With love", "title": clean(cl.get("title", "")), "body": para(cl.get("body", []))}}
    core.update_project(slug, lambda pj: pj.__setitem__("story", story))
    core.step(job, 1.0, "Story written")
    return {"usd": cost, "chapters": len(out_ch), "captions": sum(len(c["captions"]) for c in out_ch.values()),
            "features": sum(len(c["features"]) for c in out_ch.values()), "quotes": sum(len(c["quotes"]) for c in out_ch.values())}
