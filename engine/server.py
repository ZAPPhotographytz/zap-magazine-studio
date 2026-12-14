"""ZAP Magazine Studio local server. The app window talks to this on 127.0.0.1 only."""
from __future__ import annotations

import json, mimetypes, os, sys, threading, urllib.parse, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

import core, cull, plan, story, interview, glob, subprocess, shutil

UI = Path(os.environ.get("ZMS_UI", core.ENGINE / "ui" if (core.ENGINE / "ui").exists() else core.ENGINE.parent / "ui"))
TOKEN = os.environ.get("ZMS_TOKEN", "")   # set by the app shell so only the app window can call the engine

def jdump(o): return json.dumps(o, ensure_ascii=False).encode()

class H(BaseHTTPRequestHandler):
    server_version = "ZMS/1"
    def log_message(self, *a): pass

    def _send(self, code, body=b"", ctype="application/json", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if ctype == "application/json" else "max-age=3600")
        self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD": self.wfile.write(body)

    def _json(self, o, code=200): self._send(code, jdump(o))
    def _err(self, msg, code=400): self._json({"error": msg}, code)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _auth(self):
        if not TOKEN: return True
        return self.headers.get("X-ZMS-Token") == TOKEN or urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("t", [""])[0] == TOKEN

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-ZMS-Token")
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    # ------------------------------------------------------------------ GET
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); p = urllib.parse.unquote(u.path)
        try:
            if p.startswith("/api/") and not self._auth(): return self._err("not allowed", 403)
            if p == "/api/state":
                return self._json({"settings": core.public_settings(), "projects": core.list_projects(), "home": str(core.HOME),
                                   "log": str(core.LOG_FILE)})
            if p.startswith("/api/projects/"):
                slug = p.split("/")[3]
                pj = core.load_project(slug); pj.pop("originals", None)
                ph = core.photos_of(slug)
                pj.setdefault("ceremonies", list(core.DEFAULT_CEREMONIES)); pj.setdefault("markers", {}); pj.setdefault("assign", {})
                return self._json({"slug": slug, "project": pj, "photos": ph, "needs_prepare": core.needs_prepare(ph),
                                   "spent": round(sum(c.get("usd", 0) for c in pj.get("costs", [])), 2)})
            if p.startswith("/api/interview/"):
                pj = core.load_project(p.split("/")[3])
                return self._json({"questions": interview.questions(pj), "whatsapp": interview.whatsapp_text(pj)})
            if p.startswith("/api/pagecount/"):
                return self._json(plan.page_count(p.split("/")[3]))
            if p.startswith("/api/story_estimate/"):
                return self._json(story.estimate(p.split("/")[3]))
            if p.startswith("/api/estimate/"):
                q = urllib.parse.parse_qs(u.query)
                return self._json(cull.estimate(p.split("/")[3], int(q.get("pages", ["30"])[0])))
            if p.startswith("/api/jobs/"):
                j = core.JOBS.get(p.split("/")[3])
                return self._json({k: v for k, v in j.items() if k != "trace"} if j else {"error": "no job"})
            if p == "/api/browse":
                q = urllib.parse.parse_qs(u.query); d = Path(q.get("path", [str(Path.home())])[0]).expanduser()
                if not d.is_dir(): return self._err("not a folder")
                dirs = sorted([x.name for x in d.iterdir() if x.is_dir() and not x.name.startswith(".")], key=str.lower)
                n = sum(1 for x in d.iterdir() if x.suffix.lower() in core.IMAGE_EXTS)
                return self._json({"path": str(d), "parent": str(d.parent), "dirs": dirs, "images": n})
            if p.startswith("/files/"):
                parts = p.split("/", 3)     # /files/<slug>/<rel>
                root = core.pdir(parts[2]); f = (root / parts[3]).resolve()
                if root not in f.parents or not f.is_file(): return self._err("not found", 404)
                if "02_media" in f.relative_to(root).parts: return self._err("not served", 403)
                return self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")
            # static UI
            rel = "index.html" if p in ("/", "") else p.lstrip("/")
            f = (UI / rel).resolve()
            if UI.resolve() not in f.parents and f != UI.resolve() / "index.html" or not f.is_file(): return self._err("not found", 404)
            return self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "text/plain")
        except FileNotFoundError as e: self._err(str(e), 404)
        except Exception as e: core.log_exc("GET " + p); self._err(str(e), 500)

    # ------------------------------------------------------------------ POST / PATCH
    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        if not self._auth(): return self._err("not allowed", 403)
        try:
            b = self._body()
            if p == "/api/settings":
                return self._json(core.save_settings(b))
            if p == "/api/open":
                return self._json(open_path(b["path"], bool(b.get("reveal"))))
            if p == "/api/photoshop":
                return self._json(open_photoshop(b["path"]))
            if p == "/api/fonts/install":
                return self._json(install_fonts())
            if p == "/api/projects":
                slug = core.create_project(b["name"].strip() or "Untitled", b["source"], b.get("kind", "wedding"))
                jid = core.start_job("prepare", core.prepare, slug)
                return self._json({"slug": slug, "job": jid})
            parts = p.split("/")
            if len(parts) >= 5 and parts[2] == "projects":
                slug, action = parts[3], parts[4]
                if action == "prepare": return self._json({"job": core.start_job("prepare", core.prepare, slug)})
                if action == "cull": return self._json({"job": core.start_job("cull", cull.cull, slug, int(b.get("pages", 30)),
                                                                              bool(b.get("economy")), b.get("balance"))})
                if action == "preview": return self._json({"job": core.start_job("preview", plan.render_preview, slug)})
                if action == "cover_preview": return self._json(plan.cover_preview(slug, b.get("cover"), b.get("style")))
                if action == "style_previews": return self._json({"job": core.start_job("styles", plan.style_previews, slug)})
                if action == "story": return self._json({"job": core.start_job("story", story.write, slug, b.get("tone", "romantic"), bool(b.get("economy")))})
                if action == "export": return self._json({"job": core.start_job("export", plan.export, slug, bool(b.get("pdf", True)),
                                                                                bool(b.get("flipbook", True)), bool(b.get("psd")),
                                                                                bool(b.get("jpg_ig")), bool(b.get("jpg_full")))})
                if action == "suggest": return self._json({"job": core.start_job("suggest", cull.suggest, slug, b["chapter"], int(b.get("count", 6)))})
                if action == "interview_sort": return self._json({"job": core.start_job("sort", interview.sort_reply, slug, b.get("text", ""))})
                if action == "interview_refine": return self._json({"job": core.start_job("refine", interview.refine, slug)})
                if action == "update":
                    def upd(pj):
                        for k in ("issue", "facts", "selection", "story", "tags", "balance", "interview"):
                            if k in b:
                                if isinstance(b[k], dict) and isinstance(pj.get(k), dict): pj[k].update(b[k])
                                else: pj[k] = b[k]
                        for k in ("ceremonies", "markers", "assign"):   # replaced whole
                            if k in b: pj[k] = b[k]
                    pj = core.update_project(slug, upd); pj = dict(pj); pj.pop("originals", None)
                    return self._json({"ok": True})
            return self._err("unknown", 404)
        except KeyError as e: self._err(f"missing {e}")
        except (ValueError, FileNotFoundError) as e: self._err(str(e))
        except Exception as e: core.log_exc("POST " + p); self._err(str(e), 500)

def _inside_home(path: str) -> Path:
    f = Path(path).expanduser().resolve()
    if core.HOME.resolve() not in f.parents and f != core.HOME.resolve(): raise ValueError("Only files made by the app can be opened.")
    if not f.exists(): raise FileNotFoundError(str(f))
    return f

def open_path(path: str, reveal: bool) -> dict:
    f = _inside_home(path)
    if sys.platform == "darwin": subprocess.Popen(["open", "-R", str(f)] if reveal else ["open", str(f)])
    return {"ok": True}

def open_photoshop(path: str) -> dict:
    f = _inside_home(path)
    apps = sorted(glob.glob("/Applications/Adobe Photoshop*/Adobe Photoshop*.app") + glob.glob("/Applications/Adobe Photoshop*.app"))
    if sys.platform != "darwin": return {"ok": False, "error": "Photoshop opening works on the Mac only."}
    if not apps: return {"ok": False, "error": "Photoshop was not found in Applications. Open the script yourself: Photoshop > File > Scripts > Browse."}
    subprocess.Popen(["open", "-a", apps[-1], str(f)])
    core.log(f"photoshop: {apps[-1]} {f}")
    return {"ok": True, "app": Path(apps[-1]).stem}

def install_fonts() -> dict:
    """Copies the magazine fonts (open licence) into the user's Fonts folder, so PSD text uses the same typefaces."""
    dst = Path.home() / "Library" / "Fonts"
    dst.mkdir(parents=True, exist_ok=True)
    added = []
    for f in sorted((core.ENGINE / "magazine" / "fonts").glob("*.[ot]tf")):
        t = dst / ("ZAPMag-" + f.name)
        if not t.exists(): shutil.copy2(f, t); added.append(f.name)
    core.log(f"fonts installed: {added}")
    return {"ok": True, "added": added, "folder": str(dst)}

def _watch_parent():
    """Quit when the app that started us is gone (so no engine is left running)."""
    import time
    ppid = os.getppid()
    while True:
        time.sleep(2)
        if os.getppid() != ppid: os._exit(0)

def selftest() -> int:
    """Run by the build server on the packaged engine: every Mac-specific piece must work before an app is published."""
    import tempfile, json as _j
    from PIL import Image
    ok = True
    def check(name, fn):
        nonlocal ok
        try: print("OK  ", name, fn() or ""); 
        except Exception as e: ok = False; print("FAIL", name, type(e).__name__, e)
    import cv2
    check("opencv face detector (skill eye review)", lambda: (cv2.__version__, cv2.CascadeClassifier(str(core.CASCADE)).empty() is False or (_ for _ in ()).throw(RuntimeError("cascade empty"))))
    check("onnxruntime (cover cut-out)", lambda: __import__("onnxruntime").__version__)
    check("anthropic", lambda: __import__("anthropic").__version__)
    check("keyring", lambda: type(__import__("keyring").get_keyring()).__name__)
    check("certifi", lambda: __import__("certifi").where())
    def flow():
        d = Path(tempfile.mkdtemp()); src = d / "src"; src.mkdir()
        for i in range(12):
            Image.new("RGB", (1200 + i, 800), (40 * (i % 6), 90, 140)).save(src / f"T{i:03d}.jpg")
        os.environ["ZMS_HOME"] = str(d / "home")
        core.HOME = d / "home"; core.PROJECTS = core.HOME / "Projects"
        slug = core.create_project("Self Test", str(src)); core.prepare(None, slug)
        core._run_script("photo_quality_scan", ["--input", str(core.pdir(slug) / "03_analysis" / "proxies"), "--output", str(d / "m.json"),
                                                 "--eye-review-dir", str(d / "eyes"), "--cascade-path", str(core.CASCADE)])
        r = cull.cull(None, slug, 20); p = plan.render_preview(None, slug)
        import wedding_magazine as wm
        files = [str(core.pdir(slug) / "04_plan" / "preview" / x["file"]) for x in p["pages"]]
        wm.jpegs_to_pdf(files, str(d / "t.pdf"), 576, 720, "t", "t")
        cp = plan.cover_preview(slug, {"template": "bold", "fit": "border", "masthead": "#SelfTest"})
        core.update_project(slug, lambda pj: pj.__setitem__("story", {"opening": {"title": "Test", "standfirst": "A test standfirst.", "body": ["One.", "Two."]},
            "qa": [{"q": "How did you meet?", "a": "At a test."}], "note": {"title": "From behind the camera", "body": ["A note."]},
            "chapters": {c["title"]: {"intro": "x", "features": [{"photo": None, "body": ["A story page."]}], "quotes": [{"text": "A quote.", "who": "Us"}], "captions": {}}
                         for c in core.load_project(slug)["issue"]["chapters"]}}))
        e = plan.export(None, slug, True, True, True, True, True)
        return (f"{len(p['pages'])} pages, eye sheets {len(list((d / 'eyes').glob('*.jpg')))}, pdf {os.path.getsize(d / 't.pdf')} bytes, "
                f"cover preview ok, export {e['pages']} pages (with story pages) / {e['pdf_mb']} MB / psd script {os.path.getsize(e['psd_script'])} bytes / instagram {e['instagram_posts']} post(s)")
    check("prepare, skill scan, eye review, demo cull, layout, cover, export (PDF, flipbook, PSD script)", flow)
    print("SELFTEST", "PASSED" if ok else "FAILED")
    return 0 if ok else 1

def main():
    if "--selftest" in sys.argv: sys.exit(selftest())
    if TOKEN: threading.Thread(target=_watch_parent, daemon=True).start()
    port = int(os.environ.get("ZMS_PORT", "8765"))
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    print(f"ZMS engine on http://127.0.0.1:{port}", flush=True)
    if "--open" in sys.argv: threading.Timer(0.6, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    srv.serve_forever()

if __name__ == "__main__":
    main()
