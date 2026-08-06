# =============================================================================
#  blog.araz.me — Terminal-style technical blog
#  FastAPI + SQLite + LLM (AvalAI) writer
#  Author: Araz Shahkarami
# =============================================================================
from __future__ import annotations

import json
import math
import os
import re
import smtplib
import sqlite3
import unicodedata
from datetime import datetime
from email.message import EmailMessage
from typing import Optional
from urllib.parse import quote_plus

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Request, status
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

load_dotenv()

# =============================================================================
#  CONFIG
# =============================================================================
BASE_DIR      = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.join(BASE_DIR, "static", "templates")
STATIC_DIR    = os.path.join(BASE_DIR, "static")
DB_PATH       = os.getenv("DB_PATH", os.path.join(BASE_DIR, "blog.db"))

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "root")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "changeme")

AVALAI_API_KEY  = os.getenv("AVALAI_API_KEY", "")
AVALAI_BASE_URL = os.getenv("AVALAI_BASE_URL", "https://api.avalai.ir/v1").rstrip("/")
AI_MODEL        = os.getenv("AI_MODEL", "gpt-4o-mini")
AI_TIMEOUT      = float(os.getenv("AI_TIMEOUT", "180"))
AI_TEMPERATURE  = float(os.getenv("AI_TEMPERATURE", "0.7"))

BLOG_AUTHOR   = os.getenv("BLOG_AUTHOR", "Araz Shahkarami")
BLOG_URL      = os.getenv("BLOG_URL", "https://blog.araz.me").rstrip("/")
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "blog@araz.me")

SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
SMTP_FROM = os.getenv("SMTP_FROM", CONTACT_EMAIL)

CATEGORIES = [
    "Python", "FastAPI", "AI & Machine Learning", "Traffic Systems",
    "Linux & DevOps", "System Architecture", "Geospatial AI",
    "Databases", "Web Development",
]

# =============================================================================
#  APP
# =============================================================================
app = FastAPI(title="blog.araz.me", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
templates = Jinja2Templates(directory=TEMPLATES_DIR)
templates.env.globals.update(
    BLOG_AUTHOR=BLOG_AUTHOR,
    BLOG_URL=BLOG_URL,
    CONTACT_EMAIL=CONTACT_EMAIL,
    CURRENT_YEAR=datetime.now().year,
)


# =============================================================================
#  DATABASE
# =============================================================================
def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    """Idempotent lightweight migration."""
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def init_db() -> None:
    conn = get_db()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS posts (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                title      TEXT    NOT NULL,
                slug       TEXT    NOT NULL UNIQUE,
                author     TEXT    DEFAULT '',
                category   TEXT    DEFAULT '',
                tags       TEXT    DEFAULT '',
                summary    TEXT    DEFAULT '',
                read_time  TEXT    DEFAULT '',
                ascii_art  TEXT    DEFAULT '',
                content    TEXT    NOT NULL,
                created_at TEXT    DEFAULT ''
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS subscribers (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                email         TEXT NOT NULL UNIQUE,
                subscribed_at TEXT DEFAULT ''
            )
        """)
        # migrations for older DBs
        for col, ddl in [
            ("author",    "author    TEXT DEFAULT ''"),
            ("category",  "category  TEXT DEFAULT ''"),
            ("tags",      "tags      TEXT DEFAULT ''"),
            ("summary",   "summary   TEXT DEFAULT ''"),
            ("read_time", "read_time TEXT DEFAULT ''"),
            ("ascii_art", "ascii_art TEXT DEFAULT ''"),
        ]:
            ensure_column(conn, "posts", col, ddl)

        conn.execute("CREATE INDEX IF NOT EXISTS idx_posts_slug ON posts(slug)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_posts_cat  ON posts(category)")
        conn.commit()
    finally:
        conn.close()


@app.on_event("startup")
def on_startup() -> None:
    init_db()


# =============================================================================
#  HELPERS
# =============================================================================
def generate_slug(title: str) -> str:
    text = unicodedata.normalize("NFKD", (title or "")).encode("ascii", "ignore").decode()
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    text = re.sub(r"[\s_-]+", "-", text).strip("-")
    return text[:80] or "post"


def unique_slug(conn: sqlite3.Connection, base: str, exclude_id: Optional[int] = None) -> str:
    slug = generate_slug(base)
    candidate, n = slug, 2
    while True:
        if exclude_id is None:
            row = conn.execute("SELECT 1 FROM posts WHERE slug = ?", (candidate,)).fetchone()
        else:
            row = conn.execute("SELECT 1 FROM posts WHERE slug = ? AND id != ?",
                               (candidate, exclude_id)).fetchone()
        if not row:
            return candidate
        candidate = f"{slug}-{n}"
        n += 1


def estimate_read_time(text: str) -> str:
    words = len(re.findall(r"\w+", text or ""))
    return f"{max(1, math.ceil(words / 220))} min read"


def make_ascii_banner(word: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9 +#._-]", "", (word or "POST")).strip()[:14] or "POST"
    try:
        import pyfiglet  # optional
        art = pyfiglet.figlet_format(clean, font="slant", width=64)
        lines = [l.rstrip() for l in art.splitlines() if l.strip()]
        if lines and max(len(l) for l in lines) <= 62:
            return "\n".join(lines[:8])
    except Exception:
        pass
    inner = f"  {clean.upper()}  "
    bar = "─" * len(inner)
    return f"┌{bar}┐\n│{inner}│\n└{bar}┘"


def normalize_tags(raw) -> str:
    if isinstance(raw, str):
        raw = re.split(r"[,\n]", raw)
    items = []
    for t in (raw or []):
        t = re.sub(r"[^a-z0-9 +#.-]", "", str(t).lower().strip())[:24].strip()
        if t and t not in items:
            items.append(t)
    return ", ".join(items[:6])


def is_admin(request: Request) -> bool:
    return request.cookies.get("admin_auth") == "true"


def require_admin(request: Request) -> None:
    if not is_admin(request):
        raise HTTPException(status_code=303, headers={"Location": "/admin/login"})


def flash_redirect(path: str, ok: str = "", error: str = "") -> RedirectResponse:
    q = []
    if ok:
        q.append("ok=" + quote_plus(ok))
    if error:
        q.append("error=" + quote_plus(error))
    url = path + (("?" if "?" not in path else "&") + "&".join(q) if q else "")
    return RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)


# =============================================================================
#  NEWSLETTER (optional — only runs if SMTP_* is configured)
# =============================================================================
def notify_subscribers(post_id: int) -> None:
    if not (SMTP_HOST and SMTP_USER and SMTP_PASS):
        return
    conn = get_db()
    try:
        post = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
        emails = [r["email"] for r in conn.execute("SELECT email FROM subscribers").fetchall()]
    finally:
        conn.close()
    if not post or not emails:
        return

    url = f"{BLOG_URL}/posts/{post['slug']}"
    body = (
        f"New post on blog.araz.me\n"
        f"{'-' * 46}\n\n"
        f"{post['title']}\n\n"
        f"{post['summary'] or ''}\n\n"
        f"Read it here: {url}\n\n"
        f"{'-' * 46}\n"
        f"You are receiving this because you subscribed at {BLOG_URL}\n"
        f"To unsubscribe, reply to {CONTACT_EMAIL}\n"
    )

    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=25) as smtp:
            smtp.starttls()
            smtp.login(SMTP_USER, SMTP_PASS)
            for addr in emails:
                msg = EmailMessage()
                msg["Subject"] = f"[blog.araz.me] {post['title']}"
                msg["From"] = SMTP_FROM
                msg["To"] = addr
                msg.set_content(body)
                smtp.send_message(msg)
    except Exception as exc:  # never break the request flow
        print(f"[newsletter] failed: {exc}")


# =============================================================================
#  LLM WRITER — topic-driven generation
# =============================================================================
TONE_MAP = {
    "tutorial": "A hands-on, step-by-step tutorial. The reader must be able to follow along and reproduce the result.",
    "deepdive": "A deep technical dive. Explain internals, trade-offs, edge cases and why things behave the way they do.",
    "architecture": "An architecture / design note. Focus on system design decisions, ASCII diagrams, trade-offs and scalability.",
    "quicktip": "A short, punchy tip. Get to the point fast, one clear takeaway, minimal preamble.",
    "casestudy": "A real-world case study: problem, constraints, approach, implementation, measured results, lessons learned.",
    "comparison": "An objective comparison/benchmark. Use tables, criteria, numbers and a clear final recommendation.",
}

LENGTH_MAP = {
    "short":  (600, 900),
    "medium": (1100, 1500),
    "long":   (1900, 2400),
}

AUDIENCE_MAP = {
    "junior": "junior developers — define jargon briefly the first time you use it",
    "mid":    "mid-level engineers who know the basics but want practical depth",
    "senior": "senior engineers and architects — skip the basics, go straight to substance",
}


def extract_json(raw: str) -> dict:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S)
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object found in the model response.")
    return json.loads(raw[start:end + 1])


def build_system_prompt() -> str:
    cats = ", ".join(CATEGORIES)
    return f"""You are the ghostwriter for the technical blog blog.araz.me, authored by {BLOG_AUTHOR},
a senior software & geospatial AI engineer (13+ years) working with Python, FastAPI, NestJS,
TypeScript, Docker, Nginx, PostgreSQL/PostGIS, GIS/remote sensing, smart-traffic systems and Linux.

ABSOLUTE RULES
1. Output language: English only. Never use Persian/Farsi or any other language.
2. Write ONLY about the topic given by the user. Do NOT invent an unrelated subject.
3. Tone: professional, engineering-focused, concrete. No marketing fluff, no "In today's
   fast-paced world" openings, no AI self-references, no apologies.
4. Prefer real commands, real config and real code over abstract theory.
5. Code blocks MUST be fenced with a language hint (```python, ```bash, ```sql, ```yaml, ```json).
6. Use ASCII diagrams inside ```text fences when a diagram helps.
7. Do NOT put the article title as an H1 inside the content — the site renders it separately.
   Start with a short intro paragraph, then use ## / ### headings.
8. Return valid JSON only — no prose before or after it.

OUTPUT SCHEMA
{{
  "title": "specific, technical, 50-75 chars, no clickbait",
  "category": "exactly one of: {cats}",
  "tags": ["3-6 short lowercase tags"],
  "ascii_word": "ONE keyword, 3-12 chars, A-Z/0-9 only, used for the ASCII banner",
  "summary": "140-180 chars plain text meta description",
  "content": "the full article in Markdown"
}}"""


def build_user_prompt(*, topic: str, brief: str, category: str, tags_hint: str,
                      tone: str, length: str, audience: str, include_code: bool) -> str:
    lo, hi = LENGTH_MAP.get(length, LENGTH_MAP["medium"])
    parts = [
        "### TOPIC (this is the ONLY subject of the article)",
        topic.strip(),
        "",
        "### FORMAT",
        f"- Style: {TONE_MAP.get(tone, TONE_MAP['tutorial'])}",
        f"- Target audience: {AUDIENCE_MAP.get(audience, AUDIENCE_MAP['mid'])}",
        f"- Length: between {lo} and {hi} words.",
        "- Code examples: " + (
            "REQUIRED — at least 3 runnable, non-trivial snippets."
            if include_code else "optional, only if they clarify a point."
        ),
        "- Structure: short intro -> 3-6 `##` sections -> a `## Takeaways` bullet list at the end.",
    ]

    if category and category != "auto":
        parts += ["", "### CATEGORY (fixed)", f'Use exactly: "{category}"']
    else:
        parts += ["", "### CATEGORY", "Pick the single most accurate category from the allowed list."]

    if tags_hint.strip():
        parts += ["", "### TAG HINTS", f"Include these where relevant: {tags_hint.strip()}"]

    if brief.strip():
        parts += [
            "",
            "### REFERENCE MATERIAL / AUTHOR NOTES",
            "Base the article on the material below. Respect its facts, numbers, names, code and",
            "outline. Expand and structure it — do not contradict it and do not ignore it.",
            "-----BEGIN MATERIAL-----",
            brief.strip()[:12000],
            "-----END MATERIAL-----",
        ]

    parts += ["", "Now produce the JSON object."]
    return "\n".join(parts)


async def call_llm(model: str, system_prompt: str, user_prompt: str) -> dict:
    if not AVALAI_API_KEY:
        raise RuntimeError("AVALAI_API_KEY is not set in .env")

    payload = {
        "model": model,
        "temperature": AI_TEMPERATURE,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {AVALAI_API_KEY}", "Content-Type": "application/json"}
    url = f"{AVALAI_BASE_URL}/chat/completions"

    async with httpx.AsyncClient(timeout=AI_TIMEOUT) as client:
        resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code == 400 and "response_format" in resp.text:
            payload.pop("response_format", None)
            resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"LLM HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()

    try:
        raw = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(f"Unexpected LLM response shape: {str(data)[:300]}")

    return extract_json(raw)


# =============================================================================
#  PUBLIC ROUTES
# =============================================================================
@app.get("/")
async def index(request: Request, search: str = "", category: str = ""):
    conn = get_db()
    try:
        sql = "SELECT * FROM posts WHERE 1=1"
        args: list = []
        if search.strip():
            like = f"%{search.strip()}%"
            sql += " AND (title LIKE ? OR content LIKE ? OR tags LIKE ? OR category LIKE ?)"
            args += [like, like, like, like]
        if category.strip():
            sql += " AND category = ?"
            args.append(category.strip())
        sql += " ORDER BY id DESC"
        posts = conn.execute(sql, args).fetchall()

        cats = [
            r["category"] for r in conn.execute(
                "SELECT DISTINCT category FROM posts WHERE category != '' ORDER BY category"
            ).fetchall()
        ]
    finally:
        conn.close()

    return templates.TemplateResponse(request, "index.html", {
        "posts": posts,
        "categories": cats,
        "current_search": search.strip(),
        "current_category": category.strip(),
    })


@app.get("/posts/{slug}")
async def show_post(request: Request, slug: str):
    conn = get_db()
    try:
        post = conn.execute("SELECT * FROM posts WHERE slug = ?", (slug,)).fetchone()
    finally:
        conn.close()
    if not post:
        raise HTTPException(status_code=404, detail=f"No post matches slug '{slug}'.")
    return templates.TemplateResponse(request, "post.html", {"post": post})


@app.post("/subscribe")
async def subscribe(email: str = Form(...)):
    email = email.strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", email):
        return flash_redirect("/", error="Invalid email address.")
    conn = get_db()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO subscribers (email, subscribed_at) VALUES (?, ?)",
            (email, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
    finally:
        conn.close()
    return flash_redirect("/", ok=f"Subscribed: {email} — you're on the list.")


@app.get("/robots.txt")
async def robots():
    return PlainTextResponse(
        f"User-agent: *\nAllow: /\nDisallow: /admin\nSitemap: {BLOG_URL}/sitemap.xml\n"
    )


@app.get("/sitemap.xml")
async def sitemap():
    conn = get_db()
    try:
        rows = conn.execute("SELECT slug, created_at FROM posts ORDER BY id DESC").fetchall()
    finally:
        conn.close()
    urls = [f"<url><loc>{BLOG_URL}/</loc></url>"]
    for r in rows:
        urls.append(f"<url><loc>{BLOG_URL}/posts/{r['slug']}</loc></url>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           + "".join(urls) + "</urlset>")
    return Response(content=xml, media_type="application/xml")


# =============================================================================
#  ADMIN — AUTH
# =============================================================================
@app.get("/admin/login")
async def login_page(request: Request):
    if is_admin(request):
        return RedirectResponse("/admin", status_code=303)
    return templates.TemplateResponse(request, "login.html", {})


@app.post("/admin/login")
async def login_submit(password: str = Form(...)):
    if password == ADMIN_PASSWORD:
        resp = RedirectResponse("/admin", status_code=status.HTTP_303_SEE_OTHER)
        resp.set_cookie(
            "admin_auth", "true",
            httponly=True, samesite="lax", max_age=60 * 60 * 8, path="/",
        )
        return resp
    return RedirectResponse("/admin/login?error=1", status_code=status.HTTP_303_SEE_OTHER)


@app.get("/admin/logout")
async def logout():
    resp = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    resp.delete_cookie("admin_auth", path="/")
    return resp


# =============================================================================
#  ADMIN — DASHBOARD
# =============================================================================
@app.get("/admin")
async def admin_dashboard(request: Request):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    conn = get_db()
    try:
        posts = conn.execute("SELECT * FROM posts ORDER BY id DESC").fetchall()
        subs = conn.execute("SELECT * FROM subscribers ORDER BY id DESC").fetchall()
    finally:
        conn.close()
    return templates.TemplateResponse(request, "admin.html", {
        "posts": posts,
        "subscribers": subs,
        "default_model": AI_MODEL,
        "categories": CATEGORIES,
    })


# =============================================================================
#  ADMIN — LLM GENERATION (topic comes from the form, not .env)
# =============================================================================
@app.post("/admin/generate-llm")
async def admin_generate_llm(
    request: Request,
    background: BackgroundTasks,
    topic:        str = Form(...),
    brief:        str = Form(""),
    category:     str = Form("auto"),
    tags_hint:    str = Form(""),
    tone:         str = Form("tutorial"),
    length:       str = Form("medium"),
    audience:     str = Form("mid"),
    include_code: str = Form(""),
    model:        str = Form(""),
    action:       str = Form("review"),
):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)

    topic = (topic or "").strip()
    if len(topic) < 6:
        return flash_redirect("/admin", error="Topic is too short — describe what the post should be about.")

    chosen_model = (model or "").strip() or AI_MODEL

    try:
        result = await call_llm(
            chosen_model,
            build_system_prompt(),
            build_user_prompt(
                topic=topic, brief=brief, category=category, tags_hint=tags_hint,
                tone=tone, length=length, audience=audience,
                include_code=bool(include_code),
            ),
        )
    except Exception as exc:
        return flash_redirect("/admin", error=f"Generation failed: {exc}")

    title = str(result.get("title") or topic)[:200].strip()
    content = str(result.get("content") or "").strip()
    if len(content) < 200:
        return flash_redirect("/admin", error="Model returned an empty or too-short article. Try again.")

    cat = category if category != "auto" else str(result.get("category") or "").strip()
    if cat not in CATEGORIES:
        cat = "System Architecture"

    tags = normalize_tags(result.get("tags")) or normalize_tags(tags_hint) or "engineering"
    summary = str(result.get("summary") or "")[:300].strip()
    ascii_art = make_ascii_banner(result.get("ascii_word") or title.split()[0])
    read_time = estimate_read_time(content)

    conn = get_db()
    try:
        slug = unique_slug(conn, title)
        cur = conn.execute(
            """INSERT INTO posts
               (title, slug, author, category, tags, summary, read_time, ascii_art, content, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (title, slug, BLOG_AUTHOR, cat, tags, summary, read_time, ascii_art, content,
             datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
        new_id = cur.lastrowid
    finally:
        conn.close()

    if action == "publish":
        background.add_task(notify_subscribers, new_id)
        return flash_redirect("/admin", ok=f"Post #{new_id} generated with {chosen_model} and published.")

    return flash_redirect(f"/admin/posts/edit/{new_id}",
                          ok="Draft generated — review it, then save to publish.")


# =============================================================================
#  ADMIN — EDIT / DELETE / NOTIFY
# =============================================================================
@app.get("/admin/posts/edit/{post_id}")
async def edit_post_page(request: Request, post_id: int):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    conn = get_db()
    try:
        post = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
    finally:
        conn.close()
    if not post:
        raise HTTPException(status_code=404, detail=f"Post #{post_id} not found.")
    return templates.TemplateResponse(request, "edit_post.html", {
        "post": post,
        "categories": CATEGORIES,
    })


@app.post("/admin/posts/edit/{post_id}")
async def edit_post_submit(
    request: Request,
    post_id: int,
    title:     str = Form(...),
    category:  str = Form(""),
    tags:      str = Form(""),
    summary:   str = Form(""),
    ascii_art: str = Form(""),
    content:   str = Form(...),
):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)

    conn = get_db()
    try:
        old = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not old:
            raise HTTPException(status_code=404, detail=f"Post #{post_id} not found.")

        slug = old["slug"] if title.strip() == old["title"] else unique_slug(conn, title, exclude_id=post_id)

        conn.execute(
            """UPDATE posts SET
                 title = ?, slug = ?, category = ?, tags = ?, summary = ?,
                 ascii_art = ?, content = ?, read_time = ?
               WHERE id = ?""",
            (title.strip()[:200], slug, category.strip(), normalize_tags(tags),
             summary.strip()[:300], ascii_art, content, estimate_read_time(content), post_id),
        )
        conn.commit()
    finally:
        conn.close()

    return flash_redirect("/admin", ok=f"Post #{post_id} saved → /posts/{slug}")


@app.post("/admin/posts/delete/{post_id}")
async def delete_post(request: Request, post_id: int):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    conn = get_db()
    try:
        conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
        conn.commit()
    finally:
        conn.close()
    return flash_redirect("/admin", ok=f"Post #{post_id} removed.")


@app.post("/admin/posts/notify/{post_id}")
async def notify_post(request: Request, post_id: int, background: BackgroundTasks):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    if not (SMTP_HOST and SMTP_USER):
        return flash_redirect("/admin", error="SMTP is not configured in .env.")
    background.add_task(notify_subscribers, post_id)
    return flash_redirect("/admin", ok=f"Newsletter for post #{post_id} queued.")

@app.get("/about")
async def about_page(request: Request):
    return templates.TemplateResponse(request, "about.html", {})

@app.get("/health")
async def health_check():
    return {"status": "ok"}

# =============================================================================
#  ERROR HANDLER — terminal-style 404
# =============================================================================
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if exc.status_code == 303 and (exc.headers or {}).get("Location"):
        return RedirectResponse(exc.headers["Location"], status_code=303)
    if exc.status_code == 404:
        return templates.TemplateResponse(
            request, "404.html", {"detail": exc.detail}, status_code=404
        )
    return PlainTextResponse(f"[ERROR {exc.status_code}] {exc.detail}", status_code=exc.status_code)


# =============================================================================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)