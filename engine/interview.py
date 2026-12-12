"""'Their story': questions for the couple (answered by them via WhatsApp or typed in by the photographer),
sorting a pasted reply into answers, and refining short answers into paragraphs. Facts are never added."""
from __future__ import annotations

import hashlib, json, re

import core
from cull import Asker, CullError, _client
from story import clean

QUESTIONS = [
    ("met", "How did you meet?"),
    ("first", "What did you first notice about each other?"),
    ("proposal", "Tell us about the proposal."),
    ("love", "What do you love most about each other? (one answer from each of you)"),
    ("moment", "A funny, emotional or unexpected moment from the day?"),
    ("family", "What did the day mean to you and your families?"),
    ("tradition", "A tradition, ritual or detail that mattered to you?"),
    ("future", "One thing you are looking forward to together?"),
]
QIDS = [q for q, _ in QUESTIONS]

def questions(pj: dict) -> list:
    return QUESTIONS + [(f"custom{i}", q) for i, q in enumerate((pj.get("interview") or {}).get("custom", [])) if q]

def whatsapp_text(pj: dict) -> str:
    f = pj.get("facts") or {}
    names = f.get("couple") or pj["name"]
    first = " & ".join(n.strip().split()[0] for n in re.split(r"&| and ", names) if n.strip()) or names
    lines = [f"Hi {first}! We are creating your wedding magazine at ZAP Photography, and we would love to tell your story in your own words.",
             "Could you answer these questions? Short answers are perfect, and you can answer together or each of you separately.", ""]
    for i, (_, q) in enumerate(questions(pj), 1):
        lines.append(f"{i}. {q}")
    lines += ["", "Thank you! ZAP Photography"]
    return "\n".join(lines)

def _asker(slug, model, usage, job):
    client = _client()
    if client is None: raise CullError("Add your Anthropic API key in Settings (⚙) to use Claude here, or type the answers yourself.")
    return Asker(client, model, False, core.pdir(slug) / "03_analysis" / "claude", usage, job)

def sort_reply(job, slug: str, text: str) -> dict:
    """Splits a pasted WhatsApp reply into the questions. Uses the small, cheap model."""
    pj = core.load_project(slug); qs = questions(pj)
    model = "claude-haiku-5-5"; usage = {"input": 0, "output": 0}
    A = _asker(slug, model, usage, job)
    key = hashlib.md5((text + json.dumps(qs)).encode()).hexdigest()[:10]
    def build():
        return [{"type": "text", "text":
            "A couple replied to these numbered questions (in a WhatsApp message, maybe in a different order, maybe with emojis or typos):\n"
            + "\n".join(f"{i}. [{qid}] {q}" for i, (qid, q) in enumerate(qs, 1))
            + f"\n\nTheir reply:\n<<<\n{text}\n>>>\n\n"
            "Put each part of the reply under the question it answers. Keep their exact words (you may fix obvious typos and remove emojis). "
            "If they answer the same question twice (one from each), keep both, labelled with their names if given. Leave out questions they did not answer. "
            'Answer with JSON only: {"answers":{"question id":"their words"}}'}]
    try:
        ans = A.run([(f"sort_{key}", build, 4000)], "Sorting the couple's reply", 0.1, 0.9)[f"sort_{key}"] or {}
    finally:
        cost = core.add_cost(slug, "Sort couple's reply", model, usage, False)
    got = {k: str(v).strip() for k, v in (ans.get("answers") or {}).items() if k in dict(qs) and str(v).strip()}
    def upd(pj):
        iv = pj.setdefault("interview", {}); a = iv.setdefault("answers", {})
        for k, v in got.items(): a[k] = v
        iv["source"] = "couple"
    core.update_project(slug, upd)
    return {"answers": len(got), "usd": cost}

def refine(job, slug: str) -> dict:
    """Turns short answers into short paragraphs in the couple's voice, and the photographer's note in his voice.
    Every fact stays as given; nothing is added."""
    pj = core.load_project(slug); qs = dict(questions(pj))
    iv = pj.get("interview") or {}; answers = {k: v for k, v in (iv.get("answers") or {}).items() if v and v.strip() and k in qs}
    note = (iv.get("note") or "").strip()
    if not answers and not note: raise CullError("Add some answers (or your note) first.")
    f = pj.get("facts") or {}
    model = core.load_settings().get("story_model", "claude-opus-5-5"); usage = {"input": 0, "output": 0}
    A = _asker(slug, model, usage, job)
    key = hashlib.md5(json.dumps([answers, note, f.get("couple")], sort_keys=True).encode()).hexdigest()[:10]
    def build():
        return [{"type": "text", "text":
            f"These are answers from a couple ({f.get('couple') or pj['name']}) for their wedding magazine, and a note from their photographer.\n\n"
            + "\n".join(f"[{k}] Q: {qs[k]}\nA: {v}" for k, v in answers.items())
            + (f"\n\n[note] Photographer's note: {note}" if note else "")
            + "\n\nRefine each answer into a short, natural paragraph (30-80 words) that reads well in a magazine, in the couple's own voice "
            "(first person: 'we', or 'I' with the speaker's name if one of them is speaking). Rules: keep every fact exactly as given; add NO new facts, "
            "names, places, feelings they did not express or events; keep their most memorable phrases word for word; do not exaggerate; "
            "no em-dashes or en-dashes; no cliches (fairytale, magical, happily ever after, match made in heaven). "
            "If an answer is very short, keep the paragraph short rather than inventing detail. "
            + ("Refine the photographer's note into 60-130 words in his voice (first person 'I'), same rules. " if note else "")
            + 'Answer with JSON only: {"refined":{"question id":"paragraph"}' + (',"note":"paragraph"' if note else "") + "}"}]
    try:
        ans = A.run([(f"refine_{key}", build, 6000)], "Claude is refining the answers", 0.1, 0.9)[f"refine_{key}"] or {}
    finally:
        cost = core.add_cost(slug, "Refine answers", model, usage, False)
    ref = {k: clean(v) for k, v in (ans.get("refined") or {}).items() if k in answers and str(v).strip()}
    def upd(pj):
        iv = pj.setdefault("interview", {})
        iv.setdefault("refined", {}).update(ref)
        if note and ans.get("note"): iv["note_refined"] = clean(ans["note"])
    core.update_project(slug, upd)
    return {"refined": len(ref), "note": bool(note and ans.get("note")), "usd": cost}
