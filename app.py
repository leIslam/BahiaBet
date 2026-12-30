
import streamlit as st
import sqlite3
import json
import uuid
from datetime import date, datetime

st.set_page_config(
    page_title="BahiaBet",
    page_icon="⚽",
    layout="wide"
)

DB = "bahiabet.db"

CATEGORIES = {
    "Recent form": "Last 5–10 matches, results and opponents.",
    "Home and away performance": "Home/away records, goals scored and conceded.",
    "Expected goals": "xG, xGA, shot quality and chances created.",
    "Injuries and suspensions": "Unavailable players and their importance.",
    "Expected lineups": "Probable starting XI and formations.",
    "Tactical analysis": "Playing style, pressing and weaknesses.",
    "Head-to-head": "Historical meetings and relevant patterns.",
    "Rest and schedule": "Rest days, travel and fixture congestion.",
    "Managers": "Manager changes and tactical adjustments.",
    "Competition context": "League position and competition circumstances."
}

def connect():
    return sqlite3.connect(DB)

def init_db():
    with connect() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS matches (
            id TEXT PRIMARY KEY,
            competition TEXT,
            home TEXT,
            away TEXT,
            match_date TEXT,
            research TEXT,
            sources TEXT,
            updated TEXT
        )
        """)

def save_match(mid, competition, home, away, match_date, research, sources):
    with connect() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO matches
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            mid, competition, home, away, str(match_date),
            json.dumps(research),
            json.dumps(sources),
            datetime.now().isoformat(timespec="seconds")
        ))

def get_matches():
    with connect() as conn:
        return conn.execute("""
        SELECT id, competition, home, away, match_date, updated
        FROM matches ORDER BY updated DESC
        """).fetchall()

def get_match(mid):
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM matches WHERE id=?", (mid,)
        ).fetchone()

def delete_match(mid):
    with connect() as conn:
        conn.execute("DELETE FROM matches WHERE id=?", (mid,))

init_db()

if "mid" not in st.session_state:
    st.session_state.mid = str(uuid.uuid4())

if "research" not in st.session_state:
    st.session_state.research = {k: "" for k in CATEGORIES}

if "sources" not in st.session_state:
    st.session_state.sources = {k: "" for k in CATEGORIES}

if "home" not in st.session_state:
    st.session_state.home = ""

if "away" not in st.session_state:
    st.session_state.away = ""

if "competition" not in st.session_state:
    st.session_state.competition = "Premier League"

if "match_date" not in st.session_state:
    st.session_state.match_date = date.today()

if "generated_prompt" not in st.session_state:
    st.session_state.generated_prompt = ""

if "loaded_id" not in st.session_state:
    st.session_state.loaded_id = None

def new_match():
    st.session_state.mid = str(uuid.uuid4())
    st.session_state.home = ""
    st.session_state.away = ""
    st.session_state.competition = "Premier League"
    st.session_state.match_date = date.today()
    st.session_state.research = {k: "" for k in CATEGORIES}
    st.session_state.sources = {k: "" for k in CATEGORIES}
    st.session_state.generated_prompt = ""
    st.session_state.loaded_id = None

def load_match(mid):
    row = get_match(mid)
    if not row:
        return
    st.session_state.mid = row[0]
    st.session_state.competition = row[1]
    st.session_state.home = row[2]
    st.session_state.away = row[3]
    st.session_state.match_date = date.fromisoformat(row[4])
    st.session_state.research = json.loads(row[5])
    st.session_state.sources = json.loads(row[6])
    st.session_state.generated_prompt = ""
    st.session_state.loaded_id = mid

st.markdown("""
<style>
.stApp {background:#0b0e13;color:#f1f5f9;}
.block-container {max-width:1150px;padding-top:2rem;}
h1,h2,h3 {color:#f8fafc;}
section[data-testid="stSidebar"] {background:#111722;}
div.stButton>button {
    background:#16a36a;color:white;border:0;
    border-radius:9px;min-height:42px;font-weight:600;
}
div.stButton>button:hover {background:#128454;color:white;}
</style>
""", unsafe_allow_html=True)

with st.sidebar:
    st.title("⚽ BahiaBet")
    st.caption("FOOTBALL RESEARCH HUB")
    page = st.radio(
        "Navigation",
        ["Match Research", "Research History"]
    )
    st.divider()
    if st.button("＋ New Match", use_container_width=True):
        new_match()
        st.rerun()

st.title("⚽ BahiaBet")
st.caption("FOOTBALL RESEARCH & STATISTICAL ANALYSIS")

if page == "Match Research":

    st.subheader("01 — Match Selection")

    competitions = [
        "Premier League", "La Liga", "Bundesliga",
        "Serie A", "Ligue 1", "Champions League",
        "International", "Other"
    ]

    st.selectbox(
        "Competition", competitions,
        key="competition"
    )

    col1, col2 = st.columns(2)

    with col1:
        st.text_input("Home team", key="home")

    with col2:
        st.text_input("Away team", key="away")

    st.date_input("Match date", key="match_date")

    st.divider()
    st.subheader("02 — Research Workspace")

    for name, description in CATEGORIES.items():
        with st.expander(name):
            st.caption(description)
            st.text_area(
                "Research information",
                key="research_" + name,
                value=st.session_state.research[name],
                height=140
            )
            st.text_input(
                "Source URLs",
                key="sources_" + name,
                value=st.session_state.sources[name]
            )

    # Synchronise widget values with research dictionaries.
    for name in CATEGORIES:
        st.session_state.research[name] = st.session_state[
            "research_" + name
        ]
        st.session_state.sources[name] = st.session_state[
            "sources_" + name
        ]

    st.divider()
    st.subheader("03 — Research Completeness")

    completed = sum(
        bool(v.strip()) for v in st.session_state.research.values()
    )
    missing = [
        k for k, v in st.session_state.research.items()
        if not v.strip()
    ]

    st.progress(completed / len(CATEGORIES))
    st.write(f"Completed: **{completed}/{len(CATEGORIES)}**")

    if missing:
        st.warning("Missing information: " + ", ".join(missing))
    else:
        st.success("All research categories contain information.")

    st.divider()

    if st.button("💾 Save Match Research", use_container_width=True):
        if not st.session_state.home.strip() or not st.session_state.away.strip():
            st.error("Enter both teams before saving.")
        elif st.session_state.home.strip().lower() == st.session_state.away.strip().lower():
            st.error("Choose two different teams.")
        else:
            save_match(
                st.session_state.mid,
                st.session_state.competition,
                st.session_state.home,
                st.session_state.away,
                st.session_state.match_date,
                st.session_state.research,
                st.session_state.sources
            )
            st.success("Research saved!")

    st.divider()
    st.subheader("04 — Claude Prompt Generator")

    if st.button("Generate Claude Prompt", use_container_width=True):
        if not st.session_state.home.strip() or not st.session_state.away.strip():
            st.error("Enter both teams first.")
        else:
            prompt = f"""
You are an expert football statistical analyst.

MATCH
Competition: {st.session_state.competition}
Date: {st.session_state.match_date}
Home: {st.session_state.home}
Away: {st.session_state.away}

RULES
- Never invent missing data.
- Distinguish facts from assumptions.
- Identify contradictions and missing information.
- Explain statistical methodology.
- Probabilities must be estimates, not guarantees.
- Home win, draw and away win probabilities must total 100%.
- Explain uncertainty and avoid false precision.

RESEARCH
"""
            for name in CATEGORIES:
                prompt += f"\n\n## {name}\n"
                prompt += st.session_state.research[name] or "NOT PROVIDED"
                prompt += "\nSources: "
                prompt += st.session_state.sources[name] or "NOT PROVIDED"

            prompt += """

REQUIRED OUTPUT

1. Data quality assessment.
2. Recent form.
3. Home and away performance.
4. xG and xGA analysis.
5. Injuries and expected lineups.
6. Tactical matchup.
7. Head-to-head context.
8. Rest and fixture congestion.
9. Home win, draw and away win probabilities.
10. Most likely scorelines.
11. Expected goals for both teams.
12. Over/under 1.5, 2.5 and 3.5 probabilities.
13. Both teams to score probability.
14. Key factors.
15. Alternative scenarios.
16. Confidence and uncertainty assessment.

Show assumptions and calculations. Do not manufacture precision.
"""
            st.session_state.generated_prompt = prompt

    if st.session_state.generated_prompt:
        st.text_area(
            "Generated prompt",
            value=st.session_state.generated_prompt,
            height=350
        )
        st.download_button(
            "Download Claude Prompt",
            st.session_state.generated_prompt,
            file_name="bahiabet_claude_prompt.txt"
        )

elif page == "Research History":

    st.subheader("📚 Saved Research Sessions")
    matches = get_matches()

    if not matches:
        st.info("No saved matches yet. Start researching a match first.")
    else:
        for row in matches:
            mid, competition, home, away, match_date, updated = row

            with st.expander(f"{home} vs {away} — {match_date}"):
                st.caption(f"{competition} | Last saved: {updated}")

                col1, col2 = st.columns(2)

                with col1:
                    if st.button("Open Research", key="open_" + mid):
                        load_match(mid)
                        st.session_state.page_notice = True
                        st.rerun()

                with col2:
                    if st.button("Delete", key="delete_" + mid):
                        delete_match(mid)
                        st.rerun()

    if st.session_state.get("page_notice"):
        st.info("Research loaded. Select Match Research in the sidebar.")
        st.session_state.page_notice = False

st.divider()
st.caption("BahiaBet | Football Research & Analytics")
