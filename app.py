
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

# Set your Groq API key
os.environ["GROQ_API_KEY"] = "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"

MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")

client = OpenAI(
    base_url="https://groq.com",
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
    text = ask(prompt + "\nReply with one valid JSON object only. No markdown fences.")
    try:
        return json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:
        st.error("Could not read the AI reply. Please try again.")
        st.stop()


def search_live_jobs(queries, location="Pune OR Bangalore OR Remote", max_per_query=4):
    """Search public job boards (LinkedIn, Naukri, Indeed, Greenhouse, Lever) via DuckDuckGo."""
    results = []
    seen_urls = set()
    job_sites = "(site:https://linkedin.com OR site:naukri.com OR site:indeed.com OR site:boards.greenhouse.io OR site:jobs.lever.co)"
    with DDGS() as ddgs:
        for q in queries:
            full_query = f'{q} "{location}" {job_sites}'
            try:
                for r in ddgs.text(full_query, max_results=max_per_query):
                    url = r.get("href", "")
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        results.append({
                            "Query": q,
                            "Title / Listing": r.get("title", ""),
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
    """LinkedIn's Connections.csv can have notes above the header row."""
    lines = file.getvalue().decode("utf-8-sig", errors="ignore").splitlines()
    start = next((i for i, l in enumerate(lines) if l.startswith("First Name")), 0)
    return pd.read_csv(io.StringIO("\n".join(lines[start:]))).fillna("")


def pick_job(key):
    rows = db.execute("SELECT id, title, company, description FROM jobs "
                      "ORDER BY score DESC").fetchall()
    if not rows:
        st.info("Add a job first.")
        return None
    return st.selectbox("Job", rows, format_func=lambda r: f"{r[1]} at {r[2]}", key=key)


st.set_page_config(page_title="Job Search Assistant", layout="wide")
st.title("Job Search Assistant")
state = st.session_state
tabs = st.tabs(["Resume", "Find Jobs", "Jobs", "Tailor", "Referrals", "Tracker", "Help"])

# TAB 0: RESUME ANALYSIS
with tabs[0]:
    upload = st.file_uploader("Upload resume", type=["pdf", "docx", "txt"])
    if upload and st.button("Analyze"):
        state.resume = read_resume(upload)
        if not state.resume.strip():
            st.error("No text found. Scanned PDFs are not supported.")
        else:
            parsed = ask_json(
                "Analyze this resume and return a JSON object with these exact keys:\n"
                "- 'summary': Markdown summary of skills, years of experience, industries, and key achievements.\n"
                "- 'top_skills': list of 6 core technical/functional skills.\n"
                "- 'direct_roles': list of 4 job titles matching their exact role and current industry.\n"
                "- 'cross_industry_roles': list of 4 job titles in DIFFERENT industries where their skills transfer strongly.\n"
                "- 'target_industries': list of 4 alternative industries that hire for these skills.\n\n"
                f"RESUME:\n{state.resume}"
            )
            state.profile_data = parsed
            state.profile = parsed.get("summary", "")

    if state.get("profile_data"):
        data = state.profile_data
        st.markdown(data.get("summary", ""))
        col1, col2 = st.columns(2)
        with col1:
            st.subheader("Relevant Domain Roles")
            st.write(", ".join(data.get("direct_roles", [])))
        with col2:
            st.subheader("Skill-Specific Cross-Industry Roles")
            st.write(", ".join(data.get("cross_industry_roles", [])))
            st.caption("Target industries: " + ", ".join(data.get("target_industries", [])))

# TAB 1: SEARCH JOBS (Role-Based OR Skill-Specific Cross-Industry)
with tabs[1]:
    st.subheader("Search Open Jobs")
    if not state.get("profile_data"):
        st.info("Analyze your resume in the first tab to auto-fill roles and skills, or enter custom values below.")

    search_mode = st.radio(
        "Choose Search Mode",
        [
            "Relevant Role Search (Same domain & core job titles)",
            "Skill-Specific Cross-Industry Search (Transferable skills in different industries)",
        ],
        horizontal=True,
    )

    pdata = state.get("profile_data", {})
    col1, col2 = st.columns([2, 1])

    with col1:
        if search_mode.startswith("Relevant Role"):
            default_roles = pdata.get("direct_roles", ["Data Science Project Leader", "Lead Data Scientist"])
            selected_roles = st.multiselect("Select Target Roles", default_roles, default=default_roles[:3])
            custom_role = st.text_input("Or add a custom role", placeholder="e.g., Associate Director Data Science")
            queries = selected_roles + ([custom_role.strip()] if custom_role.strip() else [])
        else:
            default_cross = pdata.get("cross_industry_roles", ["AI/ML Engineering Lead", "Principal Data Scientist"])
            default_skills = pdata.get("top_skills", ["Python", "GenAI", "SQL"])
            default_ind = pdata.get("target_industries", ["FinTech", "Healthcare Tech", "E-commerce"])

            picked_roles = st.multiselect("Cross-Industry Roles", default_cross, default=default_cross[:2])
            picked_skills = st.multiselect("Core Skills to Include", default_skills, default=default_skills[:3])
            picked_industry = st.selectbox(
                "Target Industry",
                ["Any Industry"] + default_ind + ["BFSI", "Retail", "SaaS", "Consulting"]
            )

            skill_str = " ".join(picked_skills[:2])
            ind_str = "" if picked_industry == "Any Industry" else picked_industry
            queries = [f"{r} {skill_str} {ind_str}".strip() for r in picked_roles]

    with col2:
        location = st.text_input("Location", value="Pune OR Bangalore OR Remote")
        if queries:
            st.caption("Search queries to run:")
            for q in queries:
                st.code(q, language=None)

    if st.button("Search Jobs", type="primary"):
        if not queries:
            st.warning("Please select or enter at least one role or skill query.")
        else:
            with st.spinner("Searching job boards..."):
                state.search_results = search_live_jobs(queries, location=location)

    if state.get("search_results"):
        st.success(f"Found {len(state.search_results)} job listings")
        for idx, item in enumerate(state.search_results):
            with st.container(border=True):
                c1, c2 = st.columns([4, 1])
                with c1:
                    st.markdown(f"**[{item['Title / Listing']}]({item['Link']})**")
                    st.caption(f"Matched query: `{item['Query']}`")
                    st.write(item["Snippet"])
                with c2:
                    if st.button("Save & Score", key=f"save_job_{idx}"):
                        if not state.get("resume"):
                            st.warning("Analyze your resume first.")
                        else:
                            with st.spinner("Scoring fit..."):
                                res = ask_json(
                                    "Extract job title and company from this listing, and score how well the resume fits from 0 to 100. "
                                    "Return JSON with keys: title, company, score, reason.\n"
                                    f"RESUME:\n{state.resume}\nLISTING:\n{item['Title / Listing']}\n{item['Snippet']}"
                                )
                                title_val = res.get("title", item["Title / Listing"][:60])
                                comp_val = res.get("company", "Unknown")
                                desc_val = f"{item['Title / Listing']}\n\n{item['Snippet']}"
                                score_val = res.get("score", 0)
                                reason_val = str(res.get("reason", ""))
