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
    candidates = [filename, "job sites.txt", "jobs.txt", "Job_sites.txt"]
    filepath = next((f for f in candidates if os.path.exists(f)), None)
    sites = []
    if filepath:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                clean = line.strip()
                if clean and not clean.startswith("#"):
                    sites.append(clean.replace("https://", "").replace("http://", "").rstrip("/"))
    if not sites:
        sites = ["linkedin.com", "naukri.com", "indeed.com", "boards.greenhouse.io", "jobs.lever.co"]
    return sites, filepath


def build_direct_search_url(site, query, location):
    q_enc = urllib.parse.quote(query)
    loc_enc = urllib.parse.quote(location.split("OR")[0].strip())
    if "linkedin.com" in site:
        return f"https://linkedin.com{q_enc}&location={loc_enc}"
    if "naukri.com" in site:
        return f"https://naukri.com{query.lower().replace(' ', '-')}-jobs"
    if "indeed.com" in site:
        return f"https://indeed.com{q_enc}&l={loc_enc}"
    if "iimjobs.com" in site:
        return f"https://iimjobs.com{query.lower().replace(' ', '-')}-jobs.html"
    if "wellfound.com" in site:
        return "https://wellfound.com"
    return site if site.startswith("http") else f"https://{site}"


def search_public_jobs(queries, sites, location="Pune OR Bangalore OR Remote", max_per_query=4):
    results, seen = [], set()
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
    rows = db.execute("SELECT id, title, company, description FROM jobs ORDER BY score DESC").fetchall()
    if not rows:
        st.info("Add a job first.")
        return None
    return st.selectbox("Job", rows, format_func=lambda r: f"{r[1]} at {r[2]}", key=key)


def render_resume_tab(state):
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


def render_search_sites_tab(state):
    pdata = state.get("profile_data", {})
    loaded_sites, found_file = load_job_sites("Job sites.txt")

    st.subheader("Step 1: Select Job Sites to Search")
    if found_file:
        st.caption(f"Loaded from `{found_file}`")
    else:
        st.warning("`Job sites.txt` not found; showing default job boards.")

    select_all = st.checkbox("Select / Deselect All Websites", value=True)
    selected_sites = []
    chk_cols = st.columns(min(len(loaded_sites), 4))
    for i, site in enumerate(loaded_sites):
        with chk_cols[i % 4]:
            if st.checkbox(site, value=select_all, key=f"chk_site_{i}"):
                selected_sites.append(site)

    st.subheader("Step 2: Log In to Selected Sites in Next Browser Tab (or Skip)")
    st.caption("Open the sites below in a new tab to sign in if required, or skip directly to Step 3 if already logged in.")
    if selected_sites:
        btn_cols = st.columns(min(len(selected_sites), 4))
        for i, site in enumerate(selected_sites):
            site_url = site if site.startswith("http") else f"https://{site}"
            with btn_cols[i % 4]:
                st.link_button(f"Open {site.split('/')[0]}", site_url, use_container_width=True)

    if st.button("Skip Login / Already Logged In -> Continue"):
        state.login_skipped = True
        st.toast("Connected! Ready to search selected sites.")

    st.divider()
    st.subheader("Step 3: Search Jobs by Role or Cross-Industry Skills")
    if not pdata:
        st.info("Analyze your resume in the Resume tab first to auto-populate recommended roles and skills.")

    search_type = st.radio(
        "Search Strategy",
        ["Relevant Roles (Same Industry)", "Skill-Specific Roles (Different Industries)"],
        horizontal=True,
    )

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

    loc = st.text_input("Location", value="Pune OR Bangalore OR Remote")

    if queries and selected_sites:
        with st.expander("Direct Logged-In Search Links (Opens in Next Browser Tab)"):
            for s in selected_sites:
                direct_url = build_direct_search_url(s, queries[0], loc)
                st.markdown(f"- Search **{queries[0]}** directly on **[{s}]({direct_url})**")

    if st.button("Find Recommended Jobs", type="primary"):
        if not queries or not selected_sites:
            st.warning("Select at least one site and one role.")
        else:
            with st.spinner("Searching selected sites..."):
                state.search_results = search_public_jobs(queries, sites=selected_sites, location=loc)

    if state.get("search_results"):
        st.success(f"Found {len(state.search_results)} listings")
