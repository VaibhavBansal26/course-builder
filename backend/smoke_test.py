"""End-to-end smoke test against a running API: accounts and permissions, upload (incl. OCR),
generation, related passages, study, progress.

    uv run python smoke_test.py [base_url] [pdf]

Run it against a scratch database: it creates accounts. On an empty database the first
account it registers becomes admin; otherwise set ADMIN_EMAIL / ADMIN_PASSWORD.
"""
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8710"
PDF = sys.argv[2] if len(sys.argv) > 2 else "../samples/hydrology.pdf"


class Client:
    def __init__(self):
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method, path, body=None, raw=None, ctype="application/json", expect=200):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(BASE + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", ctype)
        try:
            with self.opener.open(req, timeout=900) as r:
                status, payload = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, payload = e.code, e.read()
        assert status == expect, f"{method} {path}: expected {expect}, got {status} {payload[:200]!r}"
        return json.loads(payload) if payload else None

    def upload(self, path, expect=200):
        boundary = uuid.uuid4().hex
        with open(path, "rb") as f:
            content = f.read()
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{os.path.basename(path)}\"\r\n"
                "Content-Type: application/pdf\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
        return self.call("POST", "/api/courses", raw=body, ctype=f"multipart/form-data; boundary={boundary}", expect=expect)


tag = uuid.uuid4().hex[:6]
anon, admin, learner = Client(), Client(), Client()

# --- accounts and permissions ---
anon.call("GET", "/api/courses", expect=401)
if os.environ.get("ADMIN_EMAIL"):
    me = admin.call("POST", "/api/auth/login", {"email": os.environ["ADMIN_EMAIL"], "password": os.environ["ADMIN_PASSWORD"]})
else:
    me = admin.call("POST", "/api/auth/register", {"name": f"Admin {tag}", "email": f"admin-{tag}@example.com", "password": "admin-pass-123"})
assert me["role"] == "admin", f"expected the first account to be admin, got {me}"
lu = learner.call("POST", "/api/auth/register", {"name": f"Learner {tag}", "email": f"learner-{tag}@example.com", "password": "learner-pass-123"})
assert lu["role"] == "learner"
anon.call("POST", "/api/auth/register", {"name": "Dup", "email": f"learner-{tag}@example.com", "password": "whatever-123"}, expect=409)
anon.call("POST", "/api/auth/register", {"name": "Short", "email": f"s-{tag}@example.com", "password": "short"}, expect=400)
anon.call("POST", "/api/auth/login", {"email": f"learner-{tag}@example.com", "password": "wrong-password"}, expect=401)
learner.upload(PDF, expect=403)
learner.call("GET", "/api/learners", expect=403)
print("auth + permissions: ok")

# --- upload and generation ---
course = admin.upload(PDF)
cid = course["id"]
for _ in range(900):
    c = admin.call("GET", f"/api/courses/{cid}")
    if c["status"] in ("ready", "failed"):
        break
    time.sleep(1)
print("status:", c["status"], c["status_detail"] or "", f"| pages {c['page_count']}, OCR pages {c['ocr_pages']}")
assert c["status"] == "ready", c
for ch in c["chapters"]:
    print(" ", ch["title"])
    for s in ch["sections"]:
        print("    ", s["title"], f"accepted={s['accepted']} rejected={s['rejected']}")

first = c["chapters"][0]["sections"][0]["id"]
sec = learner.call("GET", f"/api/sections/{first}")
assert sec["rejected"] == [], "learners must not see rejected questions"
print("summary:", (sec["summary"] or "")[:160])
rel = learner.call("GET", f"/api/passages/{sec['passages'][0]['id']}/related")
print("related:", [(r["title"], r["score"], r["method"]) for r in rel])

# --- study as the learner ---
q = learner.call("GET", f"/api/me/courses/{cid}/queue?new_limit=6")
print("queue:", q["due"], "due,", q["new"], "new")
for item in q["items"]:
    body = {"question_id": item["id"]}
    body.update({"mcq": {"choice_index": 0}, "short": {"response": "evaporation"}, "flashcard": {"self_rating": 3}}[item["kind"]])
    res = learner.call("POST", "/api/me/answer", body)
    print(f"  [{item['kind']}] {res['verdict']:9} rating={res['rating']} next in {res['interval_days']}d (p.{res['source']['page']})")

p = learner.call("GET", f"/api/me/courses/{cid}/progress")
print("learner totals:", p["totals"])
learner.call("GET", f"/api/courses/{cid}/progress", expect=403)
learner.call("GET", f"/api/learners/{lu['id']}/courses/{cid}/progress", expect=403)
cp = admin.call("GET", f"/api/courses/{cid}/progress")
print("course learners:", [(l["name"], l["reviews"]) for l in cp["learners"]])
assert admin.call("GET", f"/api/learners/{lu['id']}/courses/{cid}/progress")["totals"]["reviews"] == len(q["items"])

learner.call("POST", "/api/auth/logout", {})
learner.call("GET", "/api/courses", expect=401)
print("OK")
