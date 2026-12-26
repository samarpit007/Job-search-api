
"""Job search assistant (single-user prototype). Run: streamlit run app.py"""

import io
import json
import os
import sqlite3

from openai import OpenAI
import pandas as pd
import streamlit as st
from docx import Document
from pypdf import PdfReader

curl https://api.groq.com/openai/v1/chat/completions -s \
-H "Content-Type: application/json" \
-H "Authorization: Bearer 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" \
-d '{
"model": "openai/gpt-oss-120b",
"messages": [{
    "role": "user",
    "content": "Please briefly explain the importance of fast AI inference."
}]
}'

# Replace with your free Groq API key (or set GROQ_API_KEY in your environment)
os.environ["GROQ_API_KEY"] = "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"

MODEL = os.getenv("LLM_MODEL", "llama-3.3-70b-versatile")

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
    """Send one prompt to the open-source model on Groq and return its text."""
    try:
        reply = client.chat.completions.create(
            model=MODEL,
            max_tokens=4000,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as e:
        st.error(f"AI request failed: {e}")
        st.stop()
    return reply.choices[0].message.content or ""


def ask_json(prompt):
    text = ask(prompt + "\nReply with one JSON object only.")
    try:
        return json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:
        st.error("Could not read the AI reply. Please try again.")
        st.stop()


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
tabs = st.tabs(["Resume", "Jobs", "Tailor", "Referrals", "Tracker", "Help"])

with tabs[0]:
    upload = st.file_uploader("Upload resume", type=["pdf", "docx", "txt"])
    if upload and st.button("Analyze"):
        state.resume = read_resume(upload)
        if not state.resume.strip():
            st.error("No text found. Scanned PDFs are not supported.")
        else:
            state.profile = ask(
                "Summarize this resume: skills, years of experience, industries, "
                "key achievements and suitable job titles.\n\n" + state.resume)
    if state.get("profile"):
        st.markdown(state.profile)

with tabs[1]:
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
            result = ask_json(
                "Score how well the resume fits the job from 0 to 100. Use keys "
                f"score and reason.\nRESUME:\n{state.resume}\nJOB:\n{description}")
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO jobs(title, company, link, description, "
                    "score, reason) VALUES(?,?,?,?,?,?)",
                    (title.strip(), company.strip(), link, description,
                     result.get("score", 0), str(result.get("reason", ""))))
    st.dataframe(pd.read_sql(
        "SELECT score, title, company, reason, link FROM jobs ORDER BY score DESC", db),
        hide_index=True)

with tabs[2]:
    job = pick_job("tailor")
    if job and st.button("Tailor resume"):
        if not state.get("resume"):
            st.warning("Analyze a resume first.")
        else:
            state.tailored = (job[0], ask(
                "Rewrite this resume for the job. Use only facts in the resume; never "
                "invent skills, numbers, employers or dates. Plain text, resume only.\n"
                f"RESUME:\n{state.resume}\nJOB:\n{job[3]}"))
    if job and state.get("tailored", (None,))[0] == job[0]:
        edited = st.text_area("Review and edit", state.tailored[1], height=450)
        st.download_button("Download Word file", to_docx(edited), "resume.docx")

with tabs[3]:
    job = pick_job("referral")
    csv = st.file_uploader("Your LinkedIn Connections.csv", type="csv")
    if job:
        name, role = "", ""
        if csv:
            people = read_connections(csv)
            if {"First Name", "Last Name", "Company", "Position"} <= set(people.columns):
                found = people[people["Company"].astype(str).str.contains(
                    job[2], case=False, regex=False)]
                st.write(f"{len(found)} connection(s) at {job[2]}")
                if len(found):
                    person = st.selectbox(
                        "Person", found.to_dict("records"),
                        format_func=lambda p: f"{p['First Name']} {p['Last Name']}, {p['Position']}")
                    name, role = person["First Name"], person["Position"]
            else:
                st.error("This does not look like a LinkedIn connections file.")
        name = st.text_input("Recipient name", name)
        if st.button("Draft message"):
            if not (state.get("resume") and name):
                st.warning("Analyze a resume and enter a name.")
            else:
                state.message = ask(
                    "Write a referral request under 80 words. Be polite, use only resume "
                    "facts, and do not claim a relationship. Message only.\n"
                    f"To: {name} ({role}) at {job[2]}\nRole: {job[1]}\n{state.resume}")
        if state.get("message"):
            st.code(state.message, language=None, wrap_lines=True)
            st.caption("Check it, copy it and send it yourself on LinkedIn.")

with tabs[4]:
    job = pick_job("tracker")
    if job:
        status = st.selectbox("Status", ["Saved", "Referral asked", "Applied",
                                         "Interview", "Offer", "Rejected"])
        if st.button("Update status"):
            with db:
                db.execute("UPDATE jobs SET status=? WHERE id=?", (status, job[0]))
        st.dataframe(pd.read_sql("SELECT title, company, status FROM jobs", db),
                     hide_index=True)

with tabs[5]:
    question = st.text_area("What problem are you facing?",
                            placeholder="I apply often but get no replies")
    if st.button("Get help") and question:
        st.markdown(ask(
            "You are a job search coach. Give short, practical steps.\n"
            f"Profile: {state.get('profile', 'not provided')}\nProblem: {question}"))
