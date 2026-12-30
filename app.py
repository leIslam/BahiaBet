import streamlit as st
import sqlite3
import json
import uuid
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

st.set_page_config(
    page_title="BahiaBet V3.3",
    page_icon="⚽",
    layout="wide"
)

DB = "bahiabet.db"
API_BASE = "https://api.football-data.org/v4"

COMPETITION_CODES = {
    "Premier League": "PL",
    "La Liga": "PD",
    "Bundesliga": "BL1",
    "Serie A": "SA",
    "Ligue 1": "FL1",
    "Champions League": "CL",
    "International": "WC",
    "Other": None
}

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
        if "claims" not in columns:
            conn.execute(
                "ALTER TABLE matches ADD COLUMN claims TEXT DEFAULT '[]'"
            )


def save_match(mid, competition, home, away, match_date,
               research, sources, research_dates, claims):
    with connect() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO matches
        (id, competition, home, away, match_date,
         research, sources, updated, research_dates, claims)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            mid, competition, home, away, str(match_date),
            json.dumps(research),
            json.dumps(sources),
            datetime.now().isoformat(timespec="seconds"),
            json.dumps({k: str(v) for k, v in research_dates.items()}),
            json.dumps(claims)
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
            return any(host == d or host.endswith("." + d) for d in domains)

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
    quality = round(
        completed / total * 40 + sourced / total * 30 + fresh / total * 30
    )
    missing = [k for k in CATEGORIES if not research.get(k, "").strip()]
    missing_sources = [
        k for k in CATEGORIES
        if research.get(k, "").strip() and not valid_urls(sources.get(k, ""))
    ]
    stale = [
        k for k in CATEGORIES
        if research.get(k, "").strip()
        and (date.today() - research_dates[k]).days > 7
    ]
    future_dates = [
        k for k in CATEGORIES
        if research_dates[k] > date.today()
        and research.get(k, "").strip()
    ]
    return {
        "quality": quality, "completed": completed, "sourced": sourced,
        "fresh": fresh, "missing": missing,
        "missing_sources": missing_sources, "stale": stale,
        "future_dates": future_dates
    }


def detect_contradictions(research):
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
            if any(x in text for x in positive) and any(x in text for x in negative):
                warnings.append(
                    f"{category}: potentially conflicting statements. "
                    "Check the original sources and context."
                )
    return warnings


def football_api_request(path, token):
    """Small standard-library API client; token is never displayed."""
    url = API_BASE + path
    request = Request(
        url,
        headers={
            "X-Auth-Token": token,
            "User-Agent": "BahiaBet/3.3"
        },
        method="GET"
    )
    try:
        with urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8")), None
    except HTTPError as exc:
        if exc.code == 401:
            return None, "API rejected the token (401). Check Streamlit Secrets."
        if exc.code == 403:
            return None, (
                "This competition or endpoint is not included in your current "
                "API plan (403)."
            )
        if exc.code == 429:
            return None, "API request limit reached (429). Wait before trying again."
        try:
            detail = exc.read().decode("utf-8")[:300]
        except Exception:
            detail = ""
        return None, f"Football-data API error {exc.code}. {detail}"
    except (URLError, TimeoutError) as exc:
        return None, f"Could not reach football-data.org: {exc}"
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, "The API returned a response that could not be read."


def fetch_fixtures(competition_code, date_from, date_to, token):
    path = (
        f"/competitions/{competition_code}/matches"
        f"?dateFrom={date_from.isoformat()}&dateTo={date_to.isoformat()}"
    )
    return football_api_request(path, token)


def fetch_standings(competition_code, token):
    return football_api_request(
        f"/competitions/{competition_code}/standings", token
    )


def format_fixture(match):
    home = (match.get("homeTeam") or {}).get("name", "Home team")
    away = (match.get("awayTeam") or {}).get("name", "Away team")
    utc = match.get("utcDate", "")
    when = utc.replace("T", " ").replace("Z", " UTC") if utc else "Date unknown"
    status = match.get("status", "Unknown")
    score = match.get("score", {}).get("fullTime") or {}
    if score.get("home") is not None and score.get("away") is not None:
        score_text = f" | Score: {score['home']}-{score['away']}"
    else:
        score_text = ""
    return f"{when} | {home} vs {away} | {status}{score_text}"


def fixture_research_summary(match):
    home = (match.get("homeTeam") or {}).get("name", "Unknown")
    away = (match.get("awayTeam") or {}).get("name", "Unknown")
    utc = match.get("utcDate", "")
    status = match.get("status", "Unknown")
    competition = (match.get("competition") or {}).get("name", "Unknown")
    score = match.get("score", {}).get("fullTime") or {}
    score_text = (
        f"{score.get('home')}-{score.get('away')}"
        if score.get("home") is not None and score.get("away") is not None
        else "Not available"
    )
    return (
        f"Fixture data retrieved from football-data.org.\n"
        f"Competition: {competition}\nHome: {home}\nAway: {away}\n"
        f"Kickoff (UTC): {utc or 'Not available'}\n"
        f"Status: {status}\nFull-time score if available: {score_text}\n"
        f"Source: https://www.football-data.org/"
    )


init_db()

defaults = {
    "mid": str(uuid.uuid4()), "home": "", "away": "",
    "competition": "Premier League", "match_date": date.today(),
    "generated_prompt": "", "loaded_id": None, "page_notice": False,
    "api_fixtures": [], "api_fixture_labels": []
}
for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value

if "research" not in st.session_state:
    st.session_state.research = {k: "" for k in CATEGORIES}
if "sources" not in st.session_state:
    st.session_state.sources = {k: "" for k in CATEGORIES}
if "research_dates" not in st.session_state:
    st.session_state.research_dates = {k: date.today() for k in CATEGORIES}
if "claims" not in st.session_state:
    st.session_state.claims = []


def sync_widgets():
    for name in CATEGORIES:
        st.session_state["research_" + name] = st.session_state.research[name]
        st.session_state["sources_" + name] = st.session_state.sources[name]
        st.session_state["date_" + name] = st.session_state.research_dates[name]


def new_match():
    st.session_state.mid = str(uuid.uuid4())
    st.session_state.home = ""
    st.session_state.away = ""
    st.session_state.competition = "Premier League"
    st.session_state.match_date = date.today()
    st.session_state.research = {k: "" for k in CATEGORIES}
    st.session_state.sources = {k: "" for k in CATEGORIES}
    st.session_state.research_dates = {k: date.today() for k in CATEGORIES}
    st.session_state.claims = []
    st.session_state.generated_prompt = ""
    st.session_state.loaded_id = None
    st.session_state.api_fixtures = []
    st.session_state.api_fixture_labels = []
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
    saved_dates = json.loads(row[8] or "{}") if len(row) > 8 else {}
    try:
        st.session_state.claims = json.loads(row[9] or "[]") if len(row) > 9 else []
    except (TypeError, json.JSONDecodeError):
        st.session_state.claims = []
    st.session_state.research = {
        k: st.session_state.research.get(k, "") for k in CATEGORIES
    }
    st.session_state.sources = {
        k: st.session_state.sources.get(k, "") for k in CATEGORIES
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
    st.caption("RESEARCH INTELLIGENCE V3.3")
    page = st.radio("Navigation", ["Match Research", "Research History"])
    st.divider()
    if st.button("＋ New Match", use_container_width=True):
        new_match()
        st.rerun()

st.title("⚽ BahiaBet")
st.caption("FOOTBALL RESEARCH & STATISTICAL ANALYSIS")
st.caption("VERSION 3.3 — AUTOMATIC FIXTURE DATA")

if page == "Match Research":
    st.subheader("01 — Match Selection")
    competitions = [
        "Premier League", "La Liga", "Bundesliga", "Serie A",
        "Ligue 1", "Champions League", "International", "Other"
    ]
    st.selectbox("Competition", competitions, key="competition")
    col1, col2 = st.columns(2)
    with col1:
        st.text_input("Home team", key="home")
    with col2:
        st.text_input("Away team", key="away")
    st.date_input("Match date", key="match_date")

    # V3.3 automatic data collection
    st.divider()
    st.subheader("01B — Automatic Fixture Data")
    token = st.secrets.get("FOOTBALL_DATA_TOKEN", "")
    if not token:
        st.warning(
            "Football-data API token not found. Add FOOTBALL_DATA_TOKEN "
            "to Streamlit Cloud → App settings → Secrets."
        )
    else:
        st.caption(
            "Searches football-data.org for fixtures around the selected date. "
            "This does not yet collect injuries, xG, lineups or tactical data."
        )
        code = COMPETITION_CODES.get(st.session_state.competition)
        if not code:
            st.info(
                "Automatic fixture lookup is not mapped for this competition. "
                "Choose one of the supported competitions."
            )
        else:
            date_col1, date_col2 = st.columns(2)
            with date_col1:
                lookup_from = st.date_input(
                    "Search from", value=st.session_state.match_date - timedelta(days=3),
                    key="fixture_date_from"
                )
            with date_col2:
                lookup_to = st.date_input(
                    "Search to", value=st.session_state.match_date + timedelta(days=3),
                    key="fixture_date_to"
                )
            if lookup_from > lookup_to:
                st.error("The start date must be before the end date.")
            elif st.button("⬇ Fetch Fixtures", use_container_width=True):
                with st.spinner("Retrieving fixtures..."):
                    payload, error = fetch_fixtures(
                        code, lookup_from, lookup_to, token
                    )
                if error:
                    st.error(error)
                    st.session_state.api_fixtures = []
                    st.session_state.api_fixture_labels = []
                else:
                    fixtures = payload.get("matches", [])
                    st.session_state.api_fixtures = fixtures
                    st.session_state.api_fixture_labels = [
                        format_fixture(m) for m in fixtures
                    ]
                    st.success(f"Retrieved {len(fixtures)} fixture(s).")
            if st.session_state.api_fixtures:
                labels = st.session_state.api_fixture_labels
                selected_label = st.selectbox(
                    "Retrieved fixtures", labels, key="selected_api_fixture"
                )
                if st.button("Use selected fixture", use_container_width=True):
                    idx = labels.index(selected_label)
                    selected = st.session_state.api_fixtures[idx]
                    st.session_state.home = (
                        selected.get("homeTeam") or {}
                    ).get("name", "")
                    st.session_state.away = (
                        selected.get("awayTeam") or {}
                    ).get("name", "")
                    raw_date = selected.get("utcDate", "")
                    if raw_date:
                        try:
                            st.session_state.match_date = datetime.fromisoformat(
                                raw_date.replace("Z", "+00:00")
                            ).date()
                        except ValueError:
                            pass
                    st.success("Teams and date filled from the API fixture.")
                    st.rerun()
                with st.expander("View retrieved fixture data"):
                    for match in st.session_state.api_fixtures:
                        st.write(format_fixture(match))

            if st.button("Fetch Competition Standings", use_container_width=True):
                with st.spinner("Retrieving standings..."):
                    standings_payload, standings_error = fetch_standings(code, token)
                if standings_error:
                    st.error(standings_error)
                else:
                    tables = standings_payload.get("standings", [])
                    if not tables:
                        st.info("No standings table was returned for this competition.")
                    for table in tables:
                        st.markdown(f"**{table.get('type', 'Standings')}**")
                        rows = []
                        for item in table.get("table", []):
                            team = (item.get("team") or {}).get("name", "Unknown")
                            rows.append({
                                "Position": item.get("position"),
                                "Team": team,
                                "Played": item.get("playedGames"),
                                "Won": item.get("won"),
                                "Drawn": item.get("draw"),
                                "Lost": item.get("lost"),
                                "Points": item.get("points"),
                                "Goals": f"{item.get('goalsFor', 0)}-{item.get('goalsAgainst', 0)}"
                            })
                        if rows:
                            st.dataframe(rows, use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("02 — Research Workspace")
    for name, description in CATEGORIES.items():
        with st.expander(name):
            st.caption(description)
            st.text_area("Research information", key="research_" + name, height=140)
            st.text_input("Source URLs (include https://)", key="sources_" + name)
            classifications = classify_sources(
                st.session_state.get("sources_" + name, "")
            )
            st.caption("Automatic publisher classification (domain-based):")
            for classification in classifications:
                st.write("• " + classification)
            st.caption(
                "This identifies the publisher category only; it does not "
                "verify the article, its accuracy, or whether it supports the claim."
            )
            st.date_input(
                "Date this information was checked", key="date_" + name
            )

    for name in CATEGORIES:
        st.session_state.research[name] = st.session_state["research_" + name]
        st.session_state.sources[name] = st.session_state["sources_" + name]
        st.session_state.research_dates[name] = st.session_state["date_" + name]

    st.divider()
    st.subheader("02B — Claim-Level Evidence Register")
    st.caption(
        "Record one factual claim at a time and attach its own source. "
        "Statuses are researcher labels, not automatic verification."
    )
    with st.form("claim_evidence_form", clear_on_submit=True):
        claim_category = st.selectbox("Research category", list(CATEGORIES.keys()))
        claim_text = st.text_area(
            "Specific claim / finding",
            placeholder="Example: The club confirmed that the player is unavailable.",
            height=90
        )
        claim_status = st.selectbox(
            "Evidence status",
            ["Confirmed", "Reported", "Projected", "Predicted", "Inferred", "Unknown", "Disputed"]
        )
        claim_sources = st.text_input(
            "Source URL(s) for this claim", placeholder="https://..."
        )
        publication_known = st.checkbox("I know the publication date")
        publication_date = st.date_input(
            "Publication date", value=date.today(), disabled=not publication_known
        )
        claim_checked_date = st.date_input("Date checked", value=date.today())
        add_claim = st.form_submit_button(
            "＋ Add Evidence Claim", use_container_width=True
        )
    if add_claim:
        if not claim_text.strip():
            st.error("Enter the claim before adding it.")
        else:
            st.session_state.claims.append({
                "id": str(uuid.uuid4()), "category": claim_category,
                "text": claim_text.strip(), "status": claim_status,
                "sources": claim_sources.strip(),
                "publication_date": str(publication_date) if publication_known else "Unknown",
                "checked_date": str(claim_checked_date)
            })
            st.success("Evidence claim added.")
            st.rerun()

    if st.session_state.claims:
        st.caption(
            f"Saved in this session: {len(st.session_state.claims)} evidence claim(s)"
        )
        for claim in st.session_state.claims:
            with st.container():
                st.markdown(
                    f"**{claim.get('category', 'Uncategorised')} — "
                    f"{claim.get('status', 'Unknown')}**"
                )
                st.write(claim.get("text", ""))
                st.caption("Source(s): " + (claim.get("sources") or "NOT PROVIDED"))
                st.caption(
                    "Published: " + claim.get("publication_date", "Unknown")
                    + " | Checked: " + claim.get("checked_date", "Unknown")
                )
                if claim.get("sources"):
                    for classification in classify_sources(claim["sources"]):
                        st.caption("Publisher classification: " + classification)
                if st.button("Remove claim", key="remove_claim_" + claim.get("id", str(uuid.uuid4()))):
                    st.session_state.claims = [
                        item for item in st.session_state.claims
                        if item.get("id") != claim.get("id")
                    ]
                    st.rerun()
    else:
        st.info(
            "No individual evidence claims added yet. Your existing category research still works as before."
        )
    st.caption(
        "Important: a status such as Confirmed is a label entered by the researcher. "
        "BahiaBet does not independently verify the article or prove that it supports the claim."
    )

    analysis = analyse_research(
        st.session_state.research, st.session_state.sources,
        st.session_state.research_dates
    )
    contradictions = detect_contradictions(st.session_state.research)
    st.divider()
    st.subheader("03 — Research Intelligence")
    st.metric("Research Quality Score", f"{analysis['quality']}/100")
    st.progress(analysis["quality"] / 100)
    c1, c2, c3 = st.columns(3)
    c1.metric("Completed", f"{analysis['completed']}/10")
    c2.metric("Sourced", f"{analysis['sourced']}/10")
    c3.metric("Fresh", f"{analysis['fresh']}/10")
    st.caption(
        "Score: 40% completeness + 30% source coverage + 30% freshness. "
        "This is a research-process score, not a prediction-accuracy score."
    )
    if analysis["missing"]:
        st.warning("Missing research: " + ", ".join(analysis["missing"]))
    else:
        st.success("All ten research categories are populated.")
    if analysis["missing_sources"]:
        st.warning(
            "Research without valid source URLs: "
            + ", ".join(analysis["missing_sources"])
        )
    if analysis["stale"]:
        st.warning("Information older than 7 days: " + ", ".join(analysis["stale"]))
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
    if st.button("💾 Save Match Research", use_container_width=True):
        if not st.session_state.home.strip() or not st.session_state.away.strip():
            st.error("Enter both teams before saving.")
        elif st.session_state.home.strip().lower() == st.session_state.away.strip().lower():
            st.error("Choose two different teams.")
        else:
            save_match(
                st.session_state.mid, st.session_state.competition,
                st.session_state.home, st.session_state.away,
                st.session_state.match_date, st.session_state.research,
                st.session_state.sources, st.session_state.research_dates,
                st.session_state.claims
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
                prompt += st.session_state.research[name] or "NOT PROVIDED"
                prompt += "\nResearch date: " + str(st.session_state.research_dates[name])
                prompt += "\nSources: " + (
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
            prompt += "\n\nCLAIM-LEVEL EVIDENCE REGISTER\n"
            if st.session_state.claims:
                for claim in st.session_state.claims:
                    prompt += (
                        f"\n- Category: {claim.get('category', 'Unknown')}"
                        f"\n  Claim: {claim.get('text', 'NOT PROVIDED')}"
                        f"\n  Evidence status (researcher-entered): {claim.get('status', 'Unknown')}"
                        f"\n  Source(s): {claim.get('sources') or 'NOT PROVIDED'}"
                        f"\n  Publisher classification: "
                        f"{'; '.join(classify_sources(claim.get('sources', '')))}"
                        f"\n  Publication date: {claim.get('publication_date', 'Unknown')}"
                        f"\n  Date checked: {claim.get('checked_date', 'Unknown')}\n"
                    )
            else:
                prompt += "\nNo individual claims recorded. Do not infer claim-level evidence.\n"
            prompt += """
EVIDENCE HANDLING RULES
- Treat evidence statuses as researcher-entered labels, not independently verified facts.
- Check whether each cited source actually supports the exact claim.
- Do not treat publisher classification as proof of article accuracy or claim support.
- Keep reported, projected, predicted and inferred information distinct from confirmed information.
- Treat Unknown as missing information, not as a negative finding.
- Investigate Disputed claims and explain the disagreement without silently choosing a side.
- Publication date and date checked are different; use both when judging recency.

AUTOMATIC API DATA
Football-data.org fixture and standings data may be retrieved in the app.
Do not assume data was retrieved unless it appears in the supplied research.
The API does not provide all required items such as injuries, xG, lineups or tactics.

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
            value=st.session_state.generated_prompt, height=400
        )
        st.download_button(
            "Download Claude Prompt", st.session_state.generated_prompt,
            file_name="bahiabet_claude_prompt.txt"
        )

elif page == "Research History":
    st.subheader("📚 Saved Research Sessions")
    matches = get_matches()
    if not matches:
        st.info("No saved matches yet.")
    else:
        for row in matches:
            mid, competition, home, away, match_date, updated = row
            with st.expander(f"{home} vs {away} — {match_date}"):
                st.caption(f"{competition} | Last saved: {updated}")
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
            "Research loaded. Select Match Research in the sidebar to view and edit it."
        )
        st.session_state.page_notice = False

st.divider()
st.caption("BahiaBet V3.3 | Football Research & Evidence Intelligence")
