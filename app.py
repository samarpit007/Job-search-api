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
client = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=os.environ.get("GROQ_API_KEY"))

db = sqlite3.connect("jobs.db", check_same_thread=False)
db.execute("""CREATE TABLE IF NOT EXISTS jobs(
    id INTEGER PRIMARY KEY, title TEXT, company TEXT, link TEXT, description TEXT,
    score INTEGER, reason TEXT, status TEXT DEFAULT 'Saved', UNIQUE(title, company))""")


def ask(prompt):
    try:
        r = client.chat.completions.create(model=MODEL, max_tokens=8000, messages=[{"role": "user", "content": prompt}])
        return r.choices[0].message.content or ""
    except Exception as e:
        st.error(f"AI request failed: {e}")
        st.stop()


def ask_json(prompt):
    text = ask(prompt + "\nReply with one valid JSON object only. No markdown.")
    try:
        return json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:
        st.error("Could not read the AI reply. Please try again.")
        st.stop()


def load_job_sites():
    for fn in ["Job sites.txt", "job sites.txt", "jobs.txt", "Job_sites.txt"]:
        if os.path.exists(fn):
            with open(fn, "r", encoding="utf-8", errors="ignore") as f:
                sites = [l.strip().replace("https://", "").replace("http://", "").rstrip("/") for l in f if l.strip() and not l.startswith("#")]
            if sites:
                return sites, fn
    return ["linkedin.com", "naukri.com", "indeed.com", "boards.greenhouse.io", "jobs.lever.co"], None


def direct_url(site, query, loc):
    q, l = urllib.parse.quote(query), urllib.parse.quote(loc.split("OR")[0].strip())
    if "linkedin.com" in site:
        return f"https://linkedin.com{q}&location={l}"
    if "naukri.com" in site:
        return f"https://naukri.com{query.lower().replace(' ', '-')}-jobs"
    if "indeed.com" in site:
        return f"https://indeed.com{q}&l={l}"
    if "iimjobs.com" in site:
        return f"https://iimjobs.com{query.lower().replace(' ', '-')}-jobs.html"
    return site if site.startswith("http") else f"https://{site}"


def search_jobs(queries, sites, loc):
    results, seen = [], set()
    sf = "(" + " OR ".join(f"site:{s}" for s in sites) + ")"
    with DDGS() as ddgs:
        for q in queries:
            try:
                for r in ddgs.text(f'{q} "{loc}" {sf}', max_results=4):
                    u = r.get("href", "")
                    if u and u not in seen:
                        seen.add(u)
                        results.append({"Query": q, "Title": r.get("title", ""), "Snippet": r.get("body", ""), "Link": u})
            except Exception:
                continue
    return results


def read_resume(file):
    n = file.name.lower()
    if n.endswith(".pdf"):
        return "\n".join(p.extract_text() or "" for p in PdfReader(file).pages)
    if n.endswith(".docx"):
        d = Document(file)
        return "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])
    return file.read().decode("utf-8", errors="ignore")


def to_docx(text):
    d = Document()
    for line in text.splitlines():
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def pick_job(key):
    rows = db.execute("SELECT id, title, company, description FROM jobs ORDER BY score DESC").fetchall()
    if not rows:
        st.info("Add a job first.")
        return None
    return st.selectbox("Job", rows, format_func=lambda r: f"{r[1]} at {r[2]}", key=key)


st.set_page_config(page_title="Job Search Assistant", layout="wide")
st.title("Job Search Assistant")
state = st.session_state
tabs = st.tabs(["Resume", "Search Sites", "Jobs", "Tailor", "Referrals", "Tracker", "Help"])

with tabs[0]:
    up = st.file_uploader("Upload resume", type=["pdf", "docx", "txt"])
    if up and st.button("Analyze"):
        state.resume = read_resume(up)
        if not state.resume.strip():
            st.error("No text found. Scanned PDFs are not supported.")
        else:
            with st.spinner("Analyzing resume..."):
                state.profile = ask("Summarize this resume: skills, years of experience, industries, key achievements and suitable job titles.\n\n" + state.resume)
                state.pdata = ask_json(
                    "Extract JSON with keys: 'top_skills' (6 skills), 'direct_roles' (4 roles in same industry), "
                    "'cross_industry_roles' (4 roles in other industries), 'target_industries' (4 industries).\nRESUME:\n" + state.resume
                )
    if state.get("profile"):
        st.markdown(state.profile)

with tabs[1]:
    pdata = state.get("pdata", {})
    sites, fn = load_job_sites()
    st.subheader("Step 1: Select Job Sites to Search")
    st.caption(f"Loaded from `{fn}`" if fn else "Using default job boards")
    sel_all = st.checkbox("Select / Deselect All Websites", value=True)
    chosen = []
    cols = st.columns(min(len(sites), 4))
    for i, s in enumerate(sites):
        with cols[i % 4]:
            if st.checkbox(s, value=sel_all, key=f"s_{i}"):
                chosen.append(s)

    st.subheader("Step 2: Log In to Selected Sites in Next Browser Tab (or Skip)")
    if chosen:
        bcols = st.columns(min(len(chosen), 4))
        for i, s in enumerate(chosen):
            with bcols[i % 4]:
                st.link_button(f"Open {s.split('/')[0]}", s if s.startswith("http") else f"https://{s}", use_container_width=True)
    if st.button("Skip Login / Already Logged In -> Continue"):
        st.toast("Ready to search selected sites.")

    st.divider()
    st.subheader("Step 3: Search Jobs by Role or Cross-Industry Skills")
    mode = st.radio("Search Strategy", ["Relevant Roles (Same Industry)", "Skill-Specific Roles (Different Industries)"], horizontal=True)
    if mode.startswith("Relevant"):
        d_roles = pdata.get("direct_roles", ["Data Science Project Leader", "Lead Data Scientist"])
        sel_r = st.multiselect("Recommended Roles", d_roles, default=d_roles[:3])
        cust_r = st.text_input("Or add custom role")
        queries = sel_r + ([cust_r.strip()] if cust_r.strip() else [])
    else:
        c_roles = pdata.get("cross_industry_roles", ["AI/ML Engineering Lead", "Principal Data Scientist"])
        c_skills = pdata.get("top_skills", ["Python", "GenAI", "SQL"])
        c_ind = pdata.get("target_industries", ["FinTech", "Healthcare Tech", "E-commerce"])
        pr = st.multiselect("Cross-Industry Roles", c_roles, default=c_roles[:2])
        ps = st.multiselect("Core Skills", c_skills, default=c_skills[:3])
        pi = st.selectbox("Target Industry", ["Any Industry"] + c_ind + ["BFSI", "Retail", "SaaS"])
        queries = [f"{r} {' '.join(ps[:2])} {'' if pi == 'Any Industry' else pi}".strip() for r in pr]

    loc = st.text_input("Location", value="Pune OR Bangalore OR Remote")
    if queries and chosen:
        with st.expander("Direct Logged-In Search Links (Opens in Next Tab)"):
            for s in chosen:
                st.markdown(f"- Search **{queries[0]}** on **[{s}]({direct_url(s, queries[0], loc)})**")

    if st.button("Find Recommended Jobs", type="primary"):
        if queries and chosen:
            with st.spinner("Searching..."):
                state.results = search_jobs(queries, chosen, loc)
        else:
            st.warning("Select at least one site and one role.")

    for idx, item in enumerate(state.get("results", [])):
        with st.container(border=True):
            st.markdown(f"**[{item['Title']}]({item['Link']})**")
            st.caption(f"Query: `{item['Query']}`")
            st.write(item["Snippet"])
            if st.button("Save & Score", key=f"sv_{idx}"):
                if state.get("resume"):
                    res = ask_json(f"Extract title, company and score resume fit 0-100 as JSON (keys: title, company, score, reason).\nRESUME:\n{state.resume}\nJOB:\n{item['Title']}\n{item['Snippet']}")
                    with db:
                        db.execute("INSERT OR REPLACE INTO jobs(title, company, link, description, score, reason) VALUES(?,?,?,?,?,?)",
                                   (res.get("title", item["Title"][:60]), res.get("company", "Unknown"), item["Link"], f"{item['Title']}\n\n{item['Snippet']}", res.get("score", 0), str(res.get("reason", ""))))
                    st.toast("Saved to Jobs tab!")
                else:
                    st.warning("Analyze your resume first.")

with tabs[2]:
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
            result = ask_json(f"Score how well the resume fits the job from 0 to 100. Use keys score and reason.\nRESUME:\n{state.resume}\nJOB:\n{description}")
            with db:
                db.execute("INSERT OR REPLACE INTO jobs(title, company, link, description, score, reason) VALUES(?,?,?,?,?,?)",
                           (title.strip(), company.strip(), link, description, result.get("score", 0), str(result.get("reason", ""))))
    st.dataframe(pd.read_sql("SELECT score, title, company, reason, link FROM jobs ORDER BY score DESC", db), hide_index=True)

with tabs[3]:
    job = pick_job("tailor")
    if job and st.button("Tailor resume"):
