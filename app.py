import streamlit as st
import sqlite3
import json
import uuid
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlparse

st.set_page_config(
    page_title="BahiaBet V3",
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
            updated TEXT,
            research_dates TEXT
        )
        """)

        columns = [
            row[1] for row in
            conn.execute("PRAGMA table_info(matches)").fetchall()
        ]

        if "research_dates" not in columns:
            conn.execute(
                "ALTER TABLE matches ADD COLUMN research_dates TEXT"
            )


def save_match(mid, competition, home, away, match_date,
               research, sources, research_dates):

    with connect() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO matches
        (id, competition, home, away, match_date,
         research, sources, updated, research_dates)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            mid, competition, home, away, str(match_date),
            json.dumps(research),
            json.dumps(sources),
            datetime.now().isoformat(timespec="seconds"),
            json.dumps({
                k: str(v) for k, v in research_dates.items()
            })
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


def valid_urls(text):
    urls = re.findall(r'https?://[^\s,]+', text)
    valid = []

    for url in urls:
        try:
            parsed = urlparse(url.rstrip(".,;"))
            if parsed.scheme in ("http", "https") and parsed.netloc:
                valid.append(url.rstrip(".,;"))
        except Exception:
            pass

    return valid


def classify_sources(source_text):
    """Heuristic publisher classification; it does not verify claims."""
    urls = valid_urls(source_text)

    if not urls:
        return ["Unverified / no valid URL"]

    official_domains = {
        "premierleague.com", "laliga.com", "bundesliga.com",
        "legaseriea.it", "ligue1.com", "uefa.com", "fifa.com",
        "thefa.com"
    }

    data_domains = {
        "opta.com", "statsperform.com", "statsbomb.com",
        "sofascore.com", "fotmob.com", "fbref.com"
    }

    media_domains = {
        "bbc.com", "bbc.co.uk", "skysports.com", "espn.com",
        "theguardian.com", "reuters.com", "apnews.com",
        "independent.co.uk", "nytimes.com", "theathletic.com"
    }

    results = []

    for url in urls:
        host = (urlparse(url).hostname or "").lower()

        if host.startswith("www."):
            host = host[4:]

        def matches(domains):
            return any(
                host == d or host.endswith("." + d)
                for d in domains
            )

        if matches(official_domains):
            label = "Official competition / governing body"

        elif matches(data_domains):
            label = "Recognized data provider"

        elif matches(media_domains):
            label = "Established media"

        else:
            label = "Secondary / unverified publisher"

        results.append(f"{host} — {label}")

    return results


def analyse_research(research, sources, research_dates):
    total = len(CATEGORIES)

    completed = sum(
        bool(research.get(k, "").strip()) for k in CATEGORIES
    )

    sourced = sum(
        bool(valid_urls(sources.get(k, ""))) for k in CATEGORIES
    )

    fresh = sum(
        bool(research.get(k, "").strip())
        and (date.today() - research_dates[k]).days <= 7
        and (date.today() - research_dates[k]).days >= 0
        for k in CATEGORIES
    )

    completeness_score = completed / total * 40
    source_score = sourced / total * 30
    freshness_score = fresh / total * 30

    quality = round(
        completeness_score + source_score + freshness_score
    )

    missing = [
        k for k in CATEGORIES
        if not research.get(k, "").strip()
    ]

    missing_sources = [
        k for k in CATEGORIES
        if research.get(k, "").strip()
        and not valid_urls(sources.get(k, ""))
    ]

    stale = [
        k for k in CATEGORIES
        if research.get(k, "").strip()
        and (
            date.today() - research_dates[k]
        ).days > 7
    ]

    future_dates = [
        k for k in CATEGORIES
        if research_dates[k] > date.today()
        and research.get(k, "").strip()
    ]

    return {
        "quality": quality,
        "completed": completed,
        "sourced": sourced,
        "fresh": fresh,
        "missing": missing,
        "missing_sources": missing_sources,
        "stale": stale,
        "future_dates": future_dates
    }


def detect_contradictions(research):
    # Basic keyword screening, not an AI fact-checker.
    pairs = [
        (["available", "fit to play", "fully fit"],
         ["unavailable", "ruled out", "will miss"]),
        (["injured", "injury concern"],
         ["returned to training", "fully recovered"]),
        (["suspended", "suspension confirmed"],
         ["not suspended", "suspension overturned"]),
        (["home advantage", "strong at home"],
         ["poor home record", "struggles at home"])
    ]

    warnings = []

    for category, content in research.items():
        text = content.lower()

        for positive, negative in pairs:
            found_positive = any(x in text for x in positive)
            found_negative = any(x in text for x in negative)

            if found_positive and found_negative:
                warnings.append(
                    f"{category}: potentially conflicting statements. "
                    "Check the original sources and context."
                )

    return warnings


init_db()

# Session state
defaults = {
    "mid": str(uuid.uuid4()),
    "home": "",
    "away": "",
    "competition": "Premier League",
    "match_date": date.today(),
    "generated_prompt": "",
    "loaded_id": None,
    "page_notice": False
}

for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value


if "research" not in st.session_state:
    st.session_state.research = {
        k: "" for k in CATEGORIES
    }


if "sources" not in st.session_state:
    st.session_state.sources = {
        k: "" for k in CATEGORIES
    }


if "research_dates" not in st.session_state:
    st.session_state.research_dates = {
        k: date.today() for k in CATEGORIES
    }


def sync_widgets():
    for name in CATEGORIES:
        st.session_state["research_" + name] = (
            st.session_state.research[name]
        )

        st.session_state["sources_" + name] = (
            st.session_state.sources[name]
        )

        st.session_state["date_" + name] = (
            st.session_state.research_dates[name]
        )


def new_match():
    st.session_state.mid = str(uuid.uuid4())
    st.session_state.home = ""
    st.session_state.away = ""
    st.session_state.competition = "Premier League"
    st.session_state.match_date = date.today()

    st.session_state.research = {
        k: "" for k in CATEGORIES
    }

    st.session_state.sources = {
        k: "" for k in CATEGORIES
    }

    st.session_state.research_dates = {
        k: date.today() for k in CATEGORIES
    }

    st.session_state.generated_prompt = ""
    st.session_state.loaded_id = None

    sync_widgets()


def load_match(mid):
    row = get_match(mid)

    if not row:
        return False

    st.session_state.mid = row[0]
    st.session_state.competition = row[1]
    st.session_state.home = row[2]
    st.session_state.away = row[3]
    st.session_state.match_date = date.fromisoformat(row[4])

    st.session_state.research = json.loads(row[5] or "{}")
    st.session_state.sources = json.loads(row[6] or "{}")

    saved_dates = json.loads(
        row[8] or "{}"
    ) if len(row) > 8 else {}

    st.session_state.research = {
        k: st.session_state.research.get(k, "")
        for k in CATEGORIES
    }

    st.session_state.sources = {
        k: st.session_state.sources.get(k, "")
        for k in CATEGORIES
    }

    st.session_state.research_dates = {}

    for k in CATEGORIES:
        try:
            st.session_state.research_dates[k] = date.fromisoformat(
                saved_dates.get(k, str(date.today()))
            )

        except ValueError:
            st.session_state.research_dates[k] = date.today()

    st.session_state.generated_prompt = ""
    st.session_state.loaded_id = mid

    sync_widgets()

    return True


# Design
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


# Navigation
with st.sidebar:
    st.title("⚽ BahiaBet")
    st.caption("RESEARCH INTELLIGENCE V3")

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
st.caption("VERSION 3 — RESEARCH INTELLIGENCE")


# MATCH RESEARCH
if page == "Match Research":

    st.subheader("01 — Match Selection")

    competitions = [
        "Premier League", "La Liga", "Bundesliga",
        "Serie A", "Ligue 1", "Champions League",
        "International", "Other"
    ]

    st.selectbox(
        "Competition",
        competitions,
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
                height=140
            )

            st.text_input(
                "Source URLs (include https://)",
                key="sources_" + name
            )

            classifications = classify_sources(
                st.session_state.get("sources_" + name, "")
            )

            st.caption(
                "Automatic publisher classification (domain-based):"
            )

            for classification in classifications:
                st.write("• " + classification)

            st.caption(
                "This identifies the publisher category only; it does not "
                "verify the article, its accuracy, or whether it supports the claim."
            )

            st.date_input(
                "Date this information was checked",
                key="date_" + name
            )

    # Synchronise research data
    for name in CATEGORIES:
        st.session_state.research[name] = st.session_state[
            "research_" + name
        ]

        st.session_state.sources[name] = st.session_state[
            "sources_" + name
        ]

        st.session_state.research_dates[name] = st.session_state[
            "date_" + name
        ]

    # Intelligence
    analysis = analyse_research(
        st.session_state.research,
        st.session_state.sources,
        st.session_state.research_dates
    )

    contradictions = detect_contradictions(
        st.session_state.research
    )

    st.divider()
    st.subheader("03 — Research Intelligence")

    st.metric(
        "Research Quality Score",
        f"{analysis['quality']}/100"
    )

    st.progress(analysis["quality"] / 100)

    c1, c2, c3 = st.columns(3)

    c1.metric("Completed", f"{analysis['completed']}/10")
    c2.metric("Sourced", f"{analysis['sourced']}/10")
    c3.metric("Fresh", f"{analysis['fresh']}/10")

    st.caption(
        "Score: 40% completeness + 30% source coverage "
        "+ 30% freshness. This is a research-process score, "
        "not a prediction-accuracy score."
    )

    if analysis["missing"]:
        st.warning(
            "Missing research: " + ", ".join(analysis["missing"])
        )

    else:
        st.success("All ten research categories are populated.")

    if analysis["missing_sources"]:
        st.warning(
            "Research without valid source URLs: "
            + ", ".join(analysis["missing_sources"])
        )

    if analysis["stale"]:
        st.warning(
            "Information older than 7 days: "
            + ", ".join(analysis["stale"])
        )

    if analysis["future_dates"]:
        st.warning(
            "Future research dates need checking: "
            + ", ".join(analysis["future_dates"])
        )

    if contradictions:
        st.warning("Potential contradictions detected:")

        for warning in contradictions:
            st.write("• " + warning)

    else:
        st.info(
            "No obvious keyword-based contradictions detected. "
            "This does not prove the research is consistent."
        )

    st.divider()

    # Save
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
                st.session_state.sources,
                st.session_state.research_dates
            )

            st.success("Research saved successfully!")

    st.divider()
    st.subheader("04 — Claude Prompt Generator")

    if st.button("Generate Claude Prompt", use_container_width=True):

        if not st.session_state.home.strip() or not st.session_state.away.strip():
            st.error("Enter both teams first.")

        else:

            prompt = f"""
You are an independent expert football statistical analyst.

MATCH INFORMATION
Competition: {st.session_state.competition}
Date: {st.session_state.match_date}
Home: {st.session_state.home}
Away: {st.session_state.away}

IMPORTANT RULES

- Never invent missing data.
- Never present assumptions as verified facts.
- Evaluate source reliability and recency.
- Identify contradictions between sources.
- Distinguish confirmed lineups from predicted lineups.
- Explain missing information.
- Do not assume that empty research means zero.
- Probabilities must be estimates, not guarantees.
- Home win, draw and away win probabilities must total 100%.
- Avoid false precision.
- Explain uncertainty.
- Do not recommend gambling or treat predictions as guaranteed outcomes.

RESEARCH QUALITY
Quality score: {analysis['quality']}/100
Completed categories: {analysis['completed']}/10
Categories with sources: {analysis['sourced']}/10
Fresh categories: {analysis['fresh']}/10

MISSING CATEGORIES:
{', '.join(analysis['missing']) or 'None'}

POTENTIAL CONTRADICTIONS:
{chr(10).join(contradictions) or 'None detected by basic keyword screening'}

RESEARCH MATERIAL
"""

            for name in CATEGORIES:

                prompt += f"\n\n## {name}\n"

                prompt += (
                    st.session_state.research[name] or "NOT PROVIDED"
                )

                prompt += "\nResearch date: "
                prompt += str(st.session_state.research_dates[name])

                prompt += "\nSources: "

                prompt += (
                    st.session_state.sources[name] or "NOT PROVIDED"
                )

                prompt += "\nAutomatic publisher classification: "

                prompt += "; ".join(
                    classify_sources(st.session_state.sources[name])
                )

                prompt += (
                    "\nClassification is domain-based and is not proof "
                    "of claim accuracy or source relevance."
                )

            prompt += """

REQUIRED ANALYSIS

1. Data quality and reliability.
2. Recent form and opponent strength.
3. Home and away performance.
4. xG and xGA analysis.
5. Injuries, suspensions and lineup uncertainty.
6. Tactical matchup.
7. Head-to-head context.
8. Rest and fixture congestion.
9. Home win, draw and away win probabilities.
10. Most likely scorelines.
11. Expected goals for both teams.
12. Over/under 1.5, 2.5 and 3.5 probabilities.
13. Both teams to score probability.
14. First-half analysis where evidence permits.
15. Key factors influencing the assessment.
16. Alternative match scenarios.
17. Confidence and uncertainty assessment.

STATISTICAL REQUIREMENTS

- Explain the methods used.
- Make probability distributions coherent.
- Do not calculate unsupported statistics.
- Clearly label estimates and assumptions.
- State when evidence is insufficient.
- Separate statistical model outputs from tactical judgment.

FINAL CONCLUSION

Give a balanced match assessment.
Explain what could change the assessment.
Do not manufacture certainty.
"""

            st.session_state.generated_prompt = prompt

    if st.session_state.generated_prompt:

        st.text_area(
            "Generated Claude Prompt",
            value=st.session_state.generated_prompt,
            height=400
        )

        st.download_button(
            "Download Claude Prompt",
            st.session_state.generated_prompt,
            file_name="bahiabet_claude_prompt.txt"
        )


# RESEARCH HISTORY
elif page == "Research History":

    st.subheader("📚 Saved Research Sessions")

    matches = get_matches()

    if not matches:

        st.info("No saved matches yet.")

    else:

        for row in matches:

            mid, competition, home, away, match_date, updated = row

            with st.expander(f"{home} vs {away} — {match_date}"):

                st.caption(
                    f"{competition} | Last saved: {updated}"
                )

                col1, col2 = st.columns(2)

                with col1:

                    if st.button("Open Research", key="open_" + mid):

                        if load_match(mid):
                            st.session_state.page_notice = True
                            st.rerun()

                with col2:

                    if st.button("Delete", key="delete_" + mid):

                        delete_match(mid)
                        st.success("Match deleted.")
                        st.rerun()

    if st.session_state.page_notice:

        st.info(
            "Research loaded. Select Match Research "
            "in the sidebar to view and edit it."
        )

        st.session_state.page_notice = False


st.divider()
st.caption("BahiaBet V3 | Football Research & Analytics")