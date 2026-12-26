
"""Job search assistant (single-user prototype). Run: streamlit run app.py"""

import io
import json
import os
import sqlite3

from ddgs import DDGS
from openai import OpenAI
import pandas as pd
import streamlit as st
from docx import Document
from pypdf import PdfReader

os.environ["GROQ_API_KEY"] = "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"
MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")

client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=os.environ.get("GROQ_API_KEY"),
)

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


def search_live_jobs(queries, location="Pune OR Bangalore OR Remote", max_per_query=4):
    """Search public job boards via DuckDuckGo."""
    results = []
    seen = set()
    sites = "(site:https://linkedin.com OR site:naukri.com OR site:indeed.com OR site:boards.greenhouse.io OR site:jobs.lever.co)"
    with DDGS() as ddgs:
        for q in queries:
            full_q = f'{q} "{location}" {sites}'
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

# TAB 1: JOBS (AUTOMATED SEARCH + EXACT MANUAL FORM + SCORED TABLE)
with tabs[1]:
    with st.expander("Auto-Search Recommended Jobs (By Relevant Role or Cross-Industry Skills)", expanded=False):
        pdata = state.get("profile_data", {})
        if not pdata:
            st.info("Analyze your resume in the Resume tab first to auto-populate roles and skills.")

        search_type = st.radio(
            "Search Strategy",
            ["Relevant Roles (Same Industry)", "Skill-Specific Roles (Different Industries)"],
            horizontal=True,
        )

        col1, col2 = st.columns([2, 1])
        with col1:
            if search_type.startswith("Relevant Roles"):
                d_roles = pdata.get("direct_roles", ["Data Science Project Leader", "Lead Data Scientist"])
                sel_roles = st.multiselect("Recommended Roles", d_roles, default=d_roles[:3])
                custom_r = st.text_input("Or add custom role", placeholder="e.g., Associate Director Data Science")
                queries = sel_roles + ([custom_r.strip()] if custom_r.strip() else [])
            else:
                c_roles = pdata.get("cross_industry_roles", ["AI/ML Engineering Lead", "Principal Data Scientist"])
                c_skills = pdata.get("top_skills", ["Python", "GenAI", "SQL"])
                c_ind = pdata.get("target_industries", ["FinTech", "Healthcare Tech", "E-commerce"])
                p_roles = st.multiselect("Cross-Industry Roles", c_roles, default=c_roles[:2])
                p_skills = st.multiselect("Core Skills", c_skills, default=c_skills[:3])
                p_ind = st.selectbox("Target Industry", ["Any Industry"] + c_ind + ["BFSI", "Retail", "SaaS"])
                skill_q = " ".join(p_skills[:2])
                ind_q = "" if p_ind == "Any Industry" else p_ind
                queries = [f"{r} {skill_q} {ind_q}".strip() for r in p_roles]

        with col2:
            loc = st.text_input("Location", value="Pune OR Bangalore OR Remote")

        if st.button("Find Recommended Jobs"):
            if not queries:
                st.warning("Select or enter at least one role.")
            else:
                with st.spinner("Searching job boards..."):
                    state.search_results = search_live_jobs(queries, location=loc)

        if state.get("search_results"):
            st.success(f"Found {len(state.search_results)} listings")
            for idx, item in enumerate(state.search_results):
                with st.container(border=True):
                    ca, cb = st.columns([4, 1])
                    with ca:
                        st.markdown(f"**[{item['Title']}]({item['Link']})**")
                        st.caption(f"Query: `{item['Query']}`")
                        st.write(item["Snippet"])
                    with cb:
                        if st.button("Save & Score", key=f"auto_{idx}"):
                            if not state.get("resume"):
                                st.warning("Analyze your resume first.")
                            else:
                                with st.spinner("Scoring..."):
                                    res = ask_json(
                                        "Extract job title and company, and score resume fit 0-100. "
                                        "Return JSON with keys: title, company, score, reason.\n"
                                        f"RESUME:\n{state.resume}\nLISTING:\n{item['Title']}\n{item['Snippet']}"
                                    )
                                    t_v = res.get("title", item["Title"][:60])
                                    c_v = res.get("company", "Unknown")
                                    d_v = f"{item['Title']}\n\n{item['Snippet']}"
                                    with db:
                                        db.execute(
                                            "INSERT OR REPLACE INTO jobs(title, company, link, description, score, reason) VALUES(?,?,?,?,?,?)",
                                            (t_v, c_v, item["Link"], d_v, res.get("score", 0), str(res.get("reason", ""))),
                                        )
                                st.rerun()

    # EXACT ORIGINAL MANUAL FORM
    with st.form("add_job", clear_on_submit=False):
        title = st.text_input("Job title")
        company = st.text_input("Company")
        link = st.text_input("Job link")
        description = st.text_area("Paste the job description")
        add = st.form_submit_button("Save and score")
    if add:
        if not (state.get("resume") and title and company and description):
            st.warning("Analyze a resume and fill in title, company and description.")
        else:
            result = ask_json()
