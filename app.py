
"""Job search assistant (single-user prototype). Run: streamlit run app.py"""

import io
import json
import os
import sqlite3
import urllib.parse

from ddgs import DDGS
from openai import OpenAI
import pandas as pd
import streamlit as st
from docx import Document
from pypdf import PdfReader

try:
    from playwright.sync_api import sync_playwright
    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False

os.environ["GROQ_API_KEY"] = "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"
MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")

client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=os.environ.get("GROQ_API_KEY"),
)

SESSION_DIR = os.path.abspath("./browser_session")

db = sqlite3.connect("jobs.db", check_same_thread=False)
db.execute("""CREATE TABLE IF NOT EXISTS jobs(
    id INTEGER PRIMARY KEY, title TEXT, company TEXT, link TEXT, description TEXT,
    score INTEGER, reason TEXT, status TEXT DEFAULT 'Saved',
    UNIQUE(title, company))""")


def ask(prompt):
    """Send one prompt to the model on Groq and return its text."""
    try:
        reply = client.chat.completions.create(
            model=MODEL,
            max_tokens=8000,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as e:
        st.error(f"AI request failed: {e}")
        st.stop()
    return reply.choices[0].message.content or ""


def ask_json(prompt):
    text = ask(prompt + "\nReply with one valid JSON object only. No markdown.")
    try:
        return json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:
        st.error("Could not read the AI reply. Please try again.")
        st.stop()


def load_job_sites(filename="Job sites.txt"):
    """Load job board domains from 'Job sites.txt'."""
    candidates = [filename, "job sites.txt", "jobs.txt", "Job_sites.txt"]
    filepath = next((f for f in candidates if os.path.exists(f)), None)
    sites = []
    if filepath:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                clean = line.strip()
                if not clean or clean.startswith("#"):
                    continue
                clean = clean.replace("https://", "").replace("http://", "").rstrip("/")
                sites.append(clean)
    if not sites:
        sites = ["https://linkedin.com", "naukri.com", "indeed.com", "boards.greenhouse.io", "jobs.lever.co"]
    return sites, filepath


def open_sites_for_login(selected_sites):
    """Launch a persistent Chromium browser with tabs for each selected site so the user can log in once."""
    if not HAS_PLAYWRIGHT:
        st.error("Playwright is not installed. Run: `pip install playwright && playwright install chromium`")
        return
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=SESSION_DIR,
            headless=False,
        )
        for idx, site in enumerate(selected_sites):
            url = site if site.startswith("http") else f"https://{site}"
            page = context.pages[0] if idx == 0 and context.pages else context.new_page()
            try:
                page.goto(url, timeout=20000)
            except Exception:
                pass
        # Keep browser open until user finishes logging in and closes the window
        while len(context.pages) > 0:
            try:
                context.pages[0].wait_for_timeout(1000)
            except Exception:
                break
        context.close()


def search_authenticated_and_public(queries, sites, location="Pune OR Bangalore OR Remote", max_per_query=4):
    """Search selected job sites using saved Playwright session where supported, plus public index fallback."""
    results = []
    seen = set()

    # 1. Authenticated browser search using saved persistent session (for LinkedIn / Naukri / etc.)
    if HAS_PLAYWRIGHT and os.path.exists(SESSION_DIR):
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=SESSION_DIR,
                headless=True,
            )
            page = context.new_page()
            for site in sites:
                for q in queries[:2]:
                    encoded_q = urllib.parse.quote(q)
                    encoded_loc = urllib.parse.quote(location.split("OR")[0].strip())
                    search_url = ""
                    if "linkedin.com" in site:
                        search_url = f"https://linkedin.com{encoded_q}&location={encoded_loc}"
                    elif "naukri.com" in site:
                        slug = q.lower().replace(" ", "-")
                        search_url = f"https://naukri.com{slug}-jobs"

                    if search_url:
                        try:
                            page.goto(search_url, timeout=20000)
                            page.wait_for_timeout(3000)
                            links = page.locator("a[href*='/jobs/view/'], a.title").all()
                            for a in links[:max_per_query]:
                                href = a.get_attribute("href") or ""
                                text = (a.inner_text() or "").strip()
                                if href.startswith("/"):
                                    href = f"https://{site.split('/')[0]}{href}"
                                if href and text and href not in seen:
                                    seen.add(href)
                                    results.append({
                                        "Query": f"{q} ({site})",
                                        "Title": text,
                                        "Snippet": f"Authenticated listing found on {site}",
                                        "Link": href,
                                    })
                        except Exception:
                            continue
            context.close()

    # 2. Public index search across all selected sites from Job sites.txt
    site_filter = "(" + " OR ".join(f"site:{s}" for s in sites) + ")"
    with DDGS() as ddgs:
        for q in queries:
            full_q = f'{q} "{location}" {site_filter}'
            try:
                for r in ddgs.text(full_q, max_results=max_per_query):
                    url = r.get("href", "")
                    if url and url not in seen:
                        seen.add(url)
                        results.append({
                            "Query": q,
                            "Title": r.get("title", ""),
                            "Snippet": r.get("body", ""),
                            "Link": url,
                        })
            except Exception:
                continue
    return results


def read_resume(file):
    name = file.name.lower()
    if name.endswith(".pdf"):
        return "\n".join(p.extract_text() or "" for p in PdfReader(file).pages)
    if name.endswith(".docx"):
        doc = Document(file)
        lines = [p.text for p in doc.paragraphs]
        lines += [c.text for t in doc.tables for r in t.rows for c in r.cells]
        return "\n".join(lines)
    return file.read().decode("utf-8", errors="ignore")


def to_docx(text):
    doc = Document()
    for line in text.splitlines():
        doc.add_paragraph(line)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def read_connections(file):
    lines = file.getvalue().decode("utf-8-sig", errors="ignore").splitlines()
    start = next((i for i, l in enumerate(lines) if l.startswith("First Name")), 0)
    return pd.read_csv(io.StringIO("\n".join(lines[start:]))).fillna("")


def pick_job(key):
    rows = db.execute(
        "SELECT id, title, company, description FROM jobs ORDER BY score DESC"
    ).fetchall()
    if not rows:
        st.info("Add a job first.")
        return None
    return st.selectbox("Job", rows, format_func=lambda r: f"{r[1]} at {r[2]}", key=key)


st.set_page_config(page_title="Job Search Assistant", layout="wide")
st.title("Job Search Assistant")
state = st.session_state
tabs = st.tabs(["Resume", "Jobs", "Tailor", "Referrals", "Tracker", "Help"])

# TAB 0: RESUME ANALYZER
with tabs[0]:
    upload = st.file_uploader("Upload resume", type=["pdf", "docx", "txt"])
    if upload and st.button("Analyze"):
        state.resume = read_resume(upload)
        if not state.resume.strip():
            st.error("No text found. Scanned PDFs are not supported.")
        else:
            with st.spinner("Analyzing resume..."):
                state.profile = ask(
                    "Summarize this resume: skills, years of experience, industries, "
                    "key achievements and suitable job titles.\n\n" + state.resume
                )
                state.profile_data = ask_json(
                    "Extract job search parameters from this resume as JSON with keys:\n"
                    "- 'top_skills': list of 6 core technical/functional skills.\n"
                    "- 'direct_roles': list of 4 job titles matching their exact role and industry.\n"
                    "- 'cross_industry_roles': list of 4 job titles in DIFFERENT industries where their skills apply.\n"
                    "- 'target_industries': list of 4 alternative industries hiring for these skills.\n\n"
                    f"RESUME:\n{state.resume}"
                )
    if state.get("profile"):
        st.markdown(state.profile)

# TAB 1: JOBS (SITE SELECTION + LOGIN/SKIP FLOW + SEARCH + MANUAL ENTRY)
with tabs[1]:
    with st.expander("Auto-Search Recommended Jobs (Select Sites & Connect Login)", expanded=True):
        pdata = state.get("profile_data", {})
        loaded_sites, found_file = load_job_sites("Job sites.txt")

        # STEP 1: SELECT JOB SITES FROM FILE
        st.markdown("**Step 1: Select Job Sites to Search**")
        if found_file:
            st.caption(f"Loaded from `{found_file}`")
