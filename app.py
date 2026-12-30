import streamlit as st
import sqlite3
import json
import uuid
import re
import math
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse, urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

st.set_page_config(page_title="BahiaBet V3.4", page_icon="⚽", layout="wide")

DB = "bahiabet.db"
API_BASE = "https://api.football-data.org/v4"
CACHE_HOURS = 6
HISTORY_DAYS = 365
MAX_GOALS = 10

COMPETITION_CODES = {
    "Premier League": "PL", "La Liga": "PD", "Bundesliga": "BL1",
    "Serie A": "SA", "Ligue 1": "FL1", "Champions League": "CL",
    "International": "WC", "Other": None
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
            id TEXT PRIMARY KEY, competition TEXT, home TEXT, away TEXT,
            match_date TEXT, research TEXT, sources TEXT, updated TEXT,
            research_dates TEXT, claims TEXT DEFAULT '[]'
        )""")
        columns = [r[1] for r in conn.execute("PRAGMA table_info(matches)").fetchall()]
        additions = {
            "research_dates": "TEXT",
            "claims": "TEXT DEFAULT '[]'"
        }
        for name, definition in additions.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE matches ADD COLUMN {name} {definition}")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS api_cache (
            cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL,
            fetched_at TEXT NOT NULL
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS predictions (
            id TEXT PRIMARY KEY, competition TEXT, home TEXT, away TEXT,
            match_date TEXT, created TEXT, model_version TEXT,
            home_prob REAL, draw_prob REAL, away_prob REAL,
            home_xg REAL, away_xg REAL, predicted_score TEXT,
            actual_home INTEGER, actual_away INTEGER, evaluated TEXT
        )""")


def save_match(mid, competition, home, away, match_date, research, sources, research_dates, claims):
    with connect() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO matches
        (id, competition, home, away, match_date, research, sources, updated, research_dates, claims)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            mid, competition, home, away, str(match_date), json.dumps(research),
            json.dumps(sources), datetime.now().isoformat(timespec="seconds"),
            json.dumps({k: str(v) for k, v in research_dates.items()}), json.dumps(claims)
        ))


def get_matches():
    with connect() as conn:
        return conn.execute("""
        SELECT id, competition, home, away, match_date, updated
        FROM matches ORDER BY updated DESC
        """).fetchall()


def get_match(mid):
    with connect() as conn:
        return conn.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()


def delete_match(mid):
    with connect() as conn:
        conn.execute("DELETE FROM matches WHERE id=?", (mid,))


def valid_urls(text):
    urls = re.findall(r'https?://[^\s,]+', text or "")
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
    urls = valid_urls(source_text)
    if not urls:
        return ["Unverified / no valid URL"]
    official = {"premierleague.com", "laliga.com", "bundesliga.com", "legaseriea.it", "ligue1.com", "uefa.com", "fifa.com", "thefa.com"}
    data = {"opta.com", "statsperform.com", "statsbomb.com", "sofascore.com", "fotmob.com", "fbref.com"}
    media = {"bbc.com", "bbc.co.uk", "skysports.com", "espn.com", "theguardian.com", "reuters.com", "apnews.com", "independent.co.uk", "nytimes.com", "theathletic.com"}
    results = []
    for url in urls:
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        def matches(domains):
            return any(host == d or host.endswith("." + d) for d in domains)
        if matches(official):
            label = "Official competition / governing body"
        elif matches(data):
            label = "Recognized data provider"
        elif matches(media):
            label = "Established media"
        else:
            label = "Secondary / unverified publisher"
        results.append(f"{host} — {label}")
    return results


def analyse_research(research, sources, research_dates):
    total = len(CATEGORIES)
    completed = sum(bool(research.get(k, "").strip()) for k in CATEGORIES)
    sourced = sum(bool(valid_urls(sources.get(k, ""))) for k in CATEGORIES)
    fresh = sum(
        bool(research.get(k, "").strip())
        and 0 <= (date.today() - research_dates[k]).days <= 7
        for k in CATEGORIES
    )
    quality = round(completed / total * 40 + sourced / total * 30 + fresh / total * 30)
    missing = [k for k in CATEGORIES if not research.get(k, "").strip()]
    missing_sources = [k for k in CATEGORIES if research.get(k, "").strip() and not valid_urls(sources.get(k, ""))]
    stale = [k for k in CATEGORIES if research.get(k, "").strip() and (date.today() - research_dates[k]).days > 7]
    future_dates = [k for k in CATEGORIES if research_dates[k] > date.today() and research.get(k, "").strip()]
    return {"quality": quality, "completed": completed, "sourced": sourced, "fresh": fresh,
            "missing": missing, "missing_sources": missing_sources, "stale": stale, "future_dates": future_dates}


def detect_contradictions(research):
    pairs = [
        (["available", "fit to play", "fully fit"], ["unavailable", "ruled out", "will miss"]),
        (["injured", "injury concern"], ["returned to training", "fully recovered"]),
        (["suspended", "suspension confirmed"], ["not suspended", "suspension overturned"]),
        (["home advantage", "strong at home"], ["poor home record", "struggles at home"])
    ]
    warnings = []
    for category, content in research.items():
        text = content.lower()
        for positive, negative in pairs:
            if any(x in text for x in positive) and any(x in text for x in negative):
                warnings.append(f"{category}: potentially conflicting statements. Check the original sources and context.")
    return warnings


def football_api_request(path, token):
    url = API_BASE + path
    request = Request(url, headers={"X-Auth-Token": token, "User-Agent": "BahiaBet/3.4"}, method="GET")
    try:
        with urlopen(request, timeout=25) as response:
            return json.loads(response.read().decode("utf-8")), None
    except HTTPError as exc:
        if exc.code == 401:
            return None, "API rejected the token (401). Check Streamlit Secrets."
        if exc.code == 403:
            return None, "This competition or endpoint is not included in your API plan (403)."
        if exc.code == 429:
            return None, "API request limit reached (429). Wait before trying again."
        try:
            detail = exc.read().decode("utf-8")[:250]
        except Exception:
            detail = ""
        return None, f"Football-data API error {exc.code}. {detail}"
    except (URLError, TimeoutError) as exc:
        return None, f"Could not reach football-data.org: {exc}"
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, "The API returned a response that could not be read."


def cache_get(key, max_age_hours=CACHE_HOURS):
    with connect() as conn:
        row = conn.execute("SELECT payload, fetched_at FROM api_cache WHERE cache_key=?", (key,)).fetchone()
    if not row:
        return None, None
    try:
        fetched = datetime.fromisoformat(row[1])
        if datetime.now() - fetched > timedelta(hours=max_age_hours):
            return None, fetched
        return json.loads(row[0]), fetched
    except (ValueError, json.JSONDecodeError):
        return None, None


def cache_put(key, payload):
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO api_cache(cache_key, payload, fetched_at) VALUES (?, ?, ?)",
            (key, json.dumps(payload), datetime.now().isoformat(timespec="seconds"))
        )


def cached_api_request(path, token, cache_key, force=False):
    if not force:
        payload, fetched = cache_get(cache_key)
        if payload is not None:
            return payload, None, True
    payload, error = football_api_request(path, token)
    if not error:
        cache_put(cache_key, payload)
    return payload, error, False


def fetch_fixtures(code, date_from, date_to, token):
    path = f"/competitions/{code}/matches?dateFrom={date_from.isoformat()}&dateTo={date_to.isoformat()}"
    return football_api_request(path, token)


def fetch_standings(code, token):
    return football_api_request(f"/competitions/{code}/standings", token)


def fetch_competition_history(code, token, force=False):
    end = date.today()
    start = end - timedelta(days=HISTORY_DAYS)
    query = urlencode({"dateFrom": start.isoformat(), "dateTo": end.isoformat(), "status": "FINISHED", "limit": 500})
    path = f"/competitions/{code}/matches?{query}"
    key = f"history:{code}:{start.isoformat()}:{end.isoformat()}"
    return cached_api_request(path, token, key, force=force)


def format_fixture(match):
    home = (match.get("homeTeam") or {}).get("name", "Home team")
    away = (match.get("awayTeam") or {}).get("name", "Away team")
    utc = match.get("utcDate", "")
    when = utc.replace("T", " ").replace("Z", " UTC") if utc else "Date unknown"
    status = match.get("status", "Unknown")
    score = match.get("score", {}).get("fullTime") or {}
    score_text = f" | Score: {score['home']}-{score['away']}" if score.get("home") is not None and score.get("away") is not None else ""
    return f"{when} | {home} vs {away} | {status}{score_text}"


def fixture_research_summary(match):
    home = (match.get("homeTeam") or {}).get("name", "Unknown")
    away = (match.get("awayTeam") or {}).get("name", "Unknown")
    utc = match.get("utcDate", "")
    status = match.get("status", "Unknown")
    competition = (match.get("competition") or {}).get("name", "Unknown")
    score = match.get("score", {}).get("fullTime") or {}
    score_text = f"{score.get('home')}-{score.get('away')}" if score.get("home") is not None and score.get("away") is not None else "Not available"
    return f"Fixture data retrieved from football-data.org.\nCompetition: {competition}\nHome: {home}\nAway: {away}\nKickoff (UTC): {utc or 'Not available'}\nStatus: {status}\nFull-time score if available: {score_text}\nSource: https://www.football-data.org/"


def norm_team(name):
    name = (name or "").lower()
    name = re.sub(r"\b(fc|cf|afc|sc|club|football|calcio)\b", " ", name)
    return re.sub(r"[^a-z0-9]+", "", name)


def team_name_matches(left, right):
    a, b = norm_team(left), norm_team(right)
    return bool(a and b and (a == b or a in b or b in a))


def team_matches(matches, team_name):
    exact = []
    partial = []
    target = norm_team(team_name)
    for m in matches:
        h = (m.get("homeTeam") or {}).get("name", "")
        a = (m.get("awayTeam") or {}).get("name", "")
        if norm_team(h) == target or norm_team(a) == target:
            exact.append(m)
        elif target and (team_name_matches(target, h) or team_name_matches(target, a)):
            partial.append(m)
    return exact if exact else partial


def match_goals(match):
    score = match.get("score") or {}
    full = score.get("fullTime") or {}
    h, a = full.get("home"), full.get("away")
    if h is None or a is None:
        return None
    try:
        return int(h), int(a)
    except (TypeError, ValueError):
        return None


def weighted_average(values, weights):
    if not values:
        return None
    return sum(v * w for v, w in zip(values, weights)) / sum(weights)


def summarize_team(matches, team_name):
    relevant = []
    for m in team_matches(matches, team_name):
        goals = match_goals(m)
        if goals is None:
            continue
        hname = (m.get("homeTeam") or {}).get("name", "")
        aname = (m.get("awayTeam") or {}).get("name", "")
        is_home = team_name_matches(team_name, hname)
        gf, ga = (goals[0], goals[1]) if is_home else (goals[1], goals[0])
        relevant.append({
            "date": (m.get("utcDate") or "")[:10],
            "opponent": aname if is_home else hname,
            "venue": "Home" if is_home else "Away",
            "gf": gf, "ga": ga,
            "result": "W" if gf > ga else ("D" if gf == ga else "L")
        })
    relevant.sort(key=lambda x: x["date"], reverse=True)
    recent = relevant[:10]
    home_games = [x for x in relevant if x["venue"] == "Home"]
    away_games = [x for x in relevant if x["venue"] == "Away"]
    def avg(items, key):
        return sum(x[key] for x in items) / len(items) if items else None
    weights = [0.90 ** i for i in range(len(recent))]
    weighted_gf = weighted_average([x["gf"] for x in recent], weights)
    weighted_ga = weighted_average([x["ga"] for x in recent], weights)
    return {
        "all": relevant, "recent": recent, "n": len(recent),
        "home_n": len(home_games), "away_n": len(away_games),
        "home_gf": avg(home_games, "gf"), "home_ga": avg(home_games, "ga"),
        "away_gf": avg(away_games, "gf"), "away_ga": avg(away_games, "ga"),
        "gf": avg(recent, "gf"), "ga": avg(recent, "ga"),
        "weighted_gf": weighted_gf, "weighted_ga": weighted_ga,
        "wins": sum(x["result"] == "W" for x in recent),
        "draws": sum(x["result"] == "D" for x in recent),
        "losses": sum(x["result"] == "L" for x in recent)
    }


def poisson_prob(k, lam):
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def poisson_model(matches, home_name, away_name):
    finished = []
    for m in matches:
        goals = match_goals(m)
        if goals is not None:
            finished.append((m, goals[0], goals[1]))
    if len(finished) < 20:
        return None, "Not enough completed competition matches to build a dependable league baseline (minimum 20)."

    league_home = sum(x[1] for x in finished) / len(finished)
    league_away = sum(x[2] for x in finished) / len(finished)
    if league_home <= 0 or league_away <= 0:
        return None, "The competition scoring baseline is invalid."

    hs = summarize_team(matches, home_name)
    aws = summarize_team(matches, away_name)
    if hs["n"] < 3 or aws["n"] < 3:
        return None, "Not enough recent results for both teams (at least 3 each are required)."

    # Blend each team's recent rates with league rates to reduce small-sample noise.
    # Venue rates are used when available; overall recent rates remain the fallback.
    def blend(observed, baseline, n, prior=6):
        if observed is None:
            return baseline
        return (observed * n + baseline * prior) / (n + prior)

    h_attack = blend(hs["home_gf"], league_home, hs["home_n"])
    h_defence = blend(hs["home_ga"], league_away, hs["home_n"])
    a_attack = blend(aws["away_gf"], league_away, aws["away_n"])
    a_defence = blend(aws["away_ga"], league_home, aws["away_n"])

    # Recent weighted form adds a limited adjustment; it cannot dominate the venue baseline.
    h_form_attack = blend(hs["weighted_gf"], league_home, hs["n"], prior=8)
    h_form_defence = blend(hs["weighted_ga"], league_away, hs["n"], prior=8)
    a_form_attack = blend(aws["weighted_gf"], league_away, aws["n"], prior=8)
    a_form_defence = blend(aws["weighted_ga"], league_home, aws["n"], prior=8)

    home_attack_ratio = 0.70 * (h_attack / league_home) + 0.30 * (h_form_attack / league_home)
    home_def_ratio = 0.70 * (h_defence / league_away) + 0.30 * (h_form_defence / league_away)
    away_attack_ratio = 0.70 * (a_attack / league_away) + 0.30 * (a_form_attack / league_away)
    away_def_ratio = 0.70 * (a_defence / league_home) + 0.30 * (a_form_defence / league_home)

    # Multiplicative expected-goal model based on league scoring and venue-adjusted attack/defence.
    home_xg = league_home * home_attack_ratio * away_def_ratio
    away_xg = league_away * away_attack_ratio * home_def_ratio
    home_xg = min(4.5, max(0.15, home_xg))
    away_xg = min(4.5, max(0.15, away_xg))

    matrix = [[poisson_prob(i, home_xg) * poisson_prob(j, away_xg) for j in range(MAX_GOALS + 1)] for i in range(MAX_GOALS + 1)]
    total = sum(sum(row) for row in matrix)
    matrix = [[v / total for v in row] for row in matrix]
    home_win = sum(matrix[i][j] for i in range(MAX_GOALS + 1) for j in range(MAX_GOALS + 1) if i > j)
    draw = sum(matrix[i][i] for i in range(MAX_GOALS + 1))
    away_win = sum(matrix[i][j] for i in range(MAX_GOALS + 1) for j in range(MAX_GOALS + 1) if i < j)
    btts = sum(matrix[i][j] for i in range(1, MAX_GOALS + 1) for j in range(1, MAX_GOALS + 1))
    over = {}
    for line in (1.5, 2.5, 3.5):
        threshold = int(line + 0.5)
        over[line] = sum(matrix[i][j] for i in range(MAX_GOALS + 1) for j in range(MAX_GOALS + 1) if i + j >= threshold)
    scores = sorted(
        [(matrix[i][j], i, j) for i in range(MAX_GOALS + 1) for j in range(MAX_GOALS + 1)],
        reverse=True
    )[:5]
    sample = min(hs["n"], 10) + min(aws["n"], 10)
    confidence = "Low" if sample < 10 else ("Moderate" if sample < 16 else "Better sample")
    result = {
        "home_xg": home_xg, "away_xg": away_xg,
        "home_prob": home_win, "draw_prob": draw, "away_prob": away_win,
        "btts": btts, "over": over, "scores": scores,
        "home_stats": hs, "away_stats": aws,
        "league_home_avg": league_home, "league_away_avg": league_away,
        "finished_count": len(finished), "confidence": confidence,
        "matrix": matrix
    }
    return result, None


def save_prediction(competition, home, away, match_date, model):
    pid = str(uuid.uuid4())
    best = model["scores"][0]
    with connect() as conn:
        conn.execute("""
        INSERT INTO predictions
        (id, competition, home, away, match_date, created, model_version,
         home_prob, draw_prob, away_prob, home_xg, away_xg, predicted_score)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            pid, competition, home, away, str(match_date),
            datetime.now().isoformat(timespec="seconds"), "V3.4-Poisson",
            model["home_prob"], model["draw_prob"], model["away_prob"],
            model["home_xg"], model["away_xg"], f"{best[1]}-{best[2]}"
        ))
    return pid


def list_predictions():
    with connect() as conn:
        return conn.execute("""
        SELECT id, competition, home, away, match_date, created,
               home_prob, draw_prob, away_prob, predicted_score,
               actual_home, actual_away, evaluated, home_xg, away_xg
        FROM predictions ORDER BY created DESC
        """).fetchall()


def competitions_needing_evaluation():
    with connect() as conn:
        rows = conn.execute("""
        SELECT DISTINCT competition FROM predictions
        WHERE actual_home IS NULL
        """).fetchall()
    return [row[0] for row in rows]


def evaluate_predictions(matches):
    updates = 0
    with connect() as conn:
        rows = conn.execute("""
        SELECT id, competition, home, away, match_date
        FROM predictions WHERE actual_home IS NULL
        """).fetchall()
        for pid, competition, home, away, match_date in rows:
            code = COMPETITION_CODES.get(competition)
            if not code:
                continue
            for m in matches:
                if (m.get("competition") or {}).get("code") != code:
                    continue
                if (m.get("homeTeam") or {}).get("name") != home or (m.get("awayTeam") or {}).get("name") != away:
                    continue
                if (m.get("utcDate") or "")[:10] != match_date:
                    continue
                goals = match_goals(m)
                if goals is not None:
                    conn.execute(
                        "UPDATE predictions SET actual_home=?, actual_away=?, evaluated=? WHERE id=?",
                        (goals[0], goals[1], datetime.now().isoformat(timespec="seconds"), pid)
                    )
                    updates += 1
    return updates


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
    st.session_state.model_result = None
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
    st.session_state.research = {k: st.session_state.research.get(k, "") for k in CATEGORIES}
    st.session_state.sources = {k: st.session_state.sources.get(k, "") for k in CATEGORIES}
    st.session_state.research_dates = {}
    for k in CATEGORIES:
        try:
            st.session_state.research_dates[k] = date.fromisoformat(saved_dates.get(k, str(date.today())))
        except ValueError:
            st.session_state.research_dates[k] = date.today()
    st.session_state.generated_prompt = ""
    st.session_state.loaded_id = mid
    st.session_state.model_result = None
    sync_widgets()
    return True


init_db()
defaults = {
    "mid": str(uuid.uuid4()), "home": "", "away": "",
    "competition": "Premier League", "match_date": date.today(),
    "generated_prompt": "", "loaded_id": None, "page_notice": False,
    "api_fixtures": [], "api_fixture_labels": [], "model_result": None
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

st.markdown("""
<style>
.stApp {background:#0b0e13;color:#f1f5f9;}
.block-container {max-width:1150px;padding-top:2rem;}
h1,h2,h3 {color:#f8fafc;}
section[data-testid="stSidebar"] {background:#111722;}
div.stButton>button {background:#16a36a;color:white;border:0;border-radius:9px;min-height:42px;font-weight:600;}
div.stButton>button:hover {background:#128454;color:white;}
</style>
""", unsafe_allow_html=True)

with st.sidebar:
    st.title("⚽ BahiaBet")
    st.caption("PREDICTION INTELLIGENCE V3.4")
    page = st.radio("Navigation", ["Match Research", "Research History", "Prediction Tracker"])
    st.divider()
    if st.button("＋ New Match", use_container_width=True):
        new_match()
        st.rerun()

st.title("⚽ BahiaBet")
st.caption("FOOTBALL RESEARCH, EVIDENCE & STATISTICAL PREDICTIONS")
st.caption("VERSION 3.4 — POISSON MODEL + CACHED MATCH HISTORY")

if page == "Match Research":
    st.subheader("01 — Match Selection")
    competitions = ["Premier League", "La Liga", "Bundesliga", "Serie A", "Ligue 1", "Champions League", "International", "Other"]
    st.selectbox("Competition", competitions, key="competition")
    col1, col2 = st.columns(2)
    with col1:
        st.text_input("Home team", key="home")
    with col2:
        st.text_input("Away team", key="away")
    st.date_input("Match date", key="match_date")

    st.divider()
    st.subheader("01B — Automatic Fixture Data")
    token = st.secrets.get("FOOTBALL_DATA_TOKEN", "")
    if not token:
        st.warning("Football-data API token not found. Add FOOTBALL_DATA_TOKEN to Streamlit Cloud → App settings → Secrets.")
    else:
        st.caption("Fixture and standings requests are made only when you press their buttons.")
        code = COMPETITION_CODES.get(st.session_state.competition)
        if not code:
            st.info("Automatic fixture lookup is not mapped for this competition. Choose a supported competition.")
        else:
            d1, d2 = st.columns(2)
            with d1:
                lookup_from = st.date_input("Search from", value=st.session_state.match_date - timedelta(days=3), key="fixture_date_from")
            with d2:
                lookup_to = st.date_input("Search to", value=st.session_state.match_date + timedelta(days=3), key="fixture_date_to")
            if lookup_from > lookup_to:
                st.error("The start date must be before the end date.")
            elif st.button("⬇ Fetch Fixtures", use_container_width=True):
                with st.spinner("Retrieving fixtures..."):
                    payload, error = fetch_fixtures(code, lookup_from, lookup_to, token)
                if error:
                    st.error(error)
                    st.session_state.api_fixtures = []
                    st.session_state.api_fixture_labels = []
                else:
                    fixtures = payload.get("matches", [])
                    st.session_state.api_fixtures = fixtures
                    st.session_state.api_fixture_labels = [format_fixture(m) for m in fixtures]
                    st.success(f"Retrieved {len(fixtures)} fixture(s).")
            if st.session_state.api_fixtures:
                labels = st.session_state.api_fixture_labels
                selected_label = st.selectbox("Retrieved fixtures", labels, key="selected_api_fixture")
                if st.button("Use selected fixture", use_container_width=True):
                    idx = labels.index(selected_label)
                    selected = st.session_state.api_fixtures[idx]
                    st.session_state.home = (selected.get("homeTeam") or {}).get("name", "")
                    st.session_state.away = (selected.get("awayTeam") or {}).get("name", "")
                    raw_date = selected.get("utcDate", "")
                    if raw_date:
                        try:
                            st.session_state.match_date = datetime.fromisoformat(raw_date.replace("Z", "+00:00")).date()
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
                            rows.append({
                                "Position": item.get("position"),
                                "Team": (item.get("team") or {}).get("name", "Unknown"),
                                "Played": item.get("playedGames"), "Won": item.get("won"),
                                "Drawn": item.get("draw"), "Lost": item.get("lost"),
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
            st.caption("Automatic publisher classification (domain-based):")
            for classification in classify_sources(st.session_state.get("sources_" + name, "")):
                st.write("• " + classification)
            st.caption("This identifies publisher category only; it does not verify the article, its accuracy, or whether it supports the claim.")
            st.date_input("Date this information was checked", key="date_" + name)

    for name in CATEGORIES:
        st.session_state.research[name] = st.session_state["research_" + name]
        st.session_state.sources[name] = st.session_state["sources_" + name]
        st.session_state.research_dates[name] = st.session_state["date_" + name]

    st.divider()
    st.subheader("02B — Claim-Level Evidence Register")
    st.caption("Record one factual claim at a time and attach its own source. Statuses are researcher labels, not automatic verification.")
    with st.form("claim_evidence_form", clear_on_submit=True):
        claim_category = st.selectbox("Research category", list(CATEGORIES.keys()))
        claim_text = st.text_area("Specific claim / finding", placeholder="Example: The club confirmed that the player is unavailable.", height=90)
        claim_status = st.selectbox("Evidence status", ["Confirmed", "Reported", "Projected", "Predicted", "Inferred", "Unknown", "Disputed"])
        claim_sources = st.text_input("Source URL(s) for this claim", placeholder="https://...")
        publication_known = st.checkbox("I know the publication date")
        publication_date = st.date_input("Publication date", value=date.today(), disabled=not publication_known)
        claim_checked_date = st.date_input("Date checked", value=date.today())
        add_claim = st.form_submit_button("＋ Add Evidence Claim", use_container_width=True)
    if add_claim:
        if not claim_text.strip():
            st.error("Enter the claim before adding it.")
        else:
            st.session_state.claims.append({
                "id": str(uuid.uuid4()), "category": claim_category, "text": claim_text.strip(),
                "status": claim_status, "sources": claim_sources.strip(),
                "publication_date": str(publication_date) if publication_known else "Unknown",
                "checked_date": str(claim_checked_date)
            })
            st.success("Evidence claim added.")
            st.rerun()
    if st.session_state.claims:
        st.caption(f"Saved in this session: {len(st.session_state.claims)} evidence claim(s)")
        for claim in st.session_state.claims:
            with st.container():
                st.markdown(f"**{claim.get('category', 'Uncategorised')} — {claim.get('status', 'Unknown')}**")
                st.write(claim.get("text", ""))
                st.caption("Source(s): " + (claim.get("sources") or "NOT PROVIDED"))
                st.caption("Published: " + claim.get("publication_date", "Unknown") + " | Checked: " + claim.get("checked_date", "Unknown"))
                if claim.get("sources"):
                    for classification in classify_sources(claim["sources"]):
                        st.caption("Publisher classification: " + classification)
                if st.button("Remove claim", key="remove_claim_" + claim.get("id", str(uuid.uuid4()))):
                    st.session_state.claims = [item for item in st.session_state.claims if item.get("id") != claim.get("id")]
                    st.rerun()
    else:
        st.info("No individual evidence claims added yet. Your category research still works as before.")
    st.caption("A status such as Confirmed is researcher-entered. BahiaBet does not independently verify the article or prove that it supports the claim.")

    analysis = analyse_research(st.session_state.research, st.session_state.sources, st.session_state.research_dates)
    contradictions = detect_contradictions(st.session_state.research)
    st.divider()
    st.subheader("03 — Research Intelligence")
    st.metric("Research Quality Score", f"{analysis['quality']}/100")
    st.progress(analysis["quality"] / 100)
    c1, c2, c3 = st.columns(3)
    c1.metric("Completed", f"{analysis['completed']}/10")
    c2.metric("Sourced", f"{analysis['sourced']}/10")
    c3.metric("Fresh", f"{analysis['fresh']}/10")
    st.caption("Score: 40% completeness + 30% source coverage + 30% freshness. This measures research process, not prediction accuracy.")
    if analysis["missing"]:
        st.warning("Missing research: " + ", ".join(analysis["missing"]))
    else:
        st.success("All ten research categories are populated.")
    if analysis["missing_sources"]:
        st.warning("Research without valid source URLs: " + ", ".join(analysis["missing_sources"]))
    if analysis["stale"]:
        st.warning("Information older than 7 days: " + ", ".join(analysis["stale"]))
    if analysis["future_dates"]:
        st.warning("Future research dates need checking: " + ", ".join(analysis["future_dates"]))
    if contradictions:
        st.warning("Potential contradictions detected:")
        for warning in contradictions:
            st.write("• " + warning)
    else:
        st.info("No obvious keyword-based contradictions detected. This does not prove research is consistent.")

    # V3.4 Statistical prediction engine
    st.divider()
    st.subheader("04 — V3.4 Statistical Prediction Engine")
    st.write("Uses completed match scores from the selected competition, venue-specific scoring rates, recent form, shrinkage and a Poisson score model.")
    st.caption("This model does not use xG, injuries, lineups or live tactical data. It must not be treated as a guarantee.")
    if not token:
        st.warning("Add the existing FOOTBALL_DATA_TOKEN secret to enable automatic match-history retrieval.")
    elif not code:
        st.info("Choose a supported competition to run the model.")
    elif not st.session_state.home.strip() or not st.session_state.away.strip():
        st.info("Enter both teams or select a fixture above before generating a prediction.")
    else:
        cache_key = f"history:{code}:{(date.today()-timedelta(days=HISTORY_DAYS)).isoformat()}:{date.today().isoformat()}"
        cached_payload, cached_at = cache_get(cache_key)
        if cached_payload:
            st.caption(f"Cached competition history available. Last retrieved: {cached_at.strftime('%Y-%m-%d %H:%M')}.")
        else:
            st.caption("No cached competition history yet. The first analysis will make one API request.")
        force_refresh = st.checkbox("Refresh historical results now (uses one API request)", value=False)
        if st.button("⚽ Generate Statistical Prediction", use_container_width=True):
            with st.spinner("Loading completed matches and calculating probabilities..."):
                history_payload, history_error, was_cached = fetch_competition_history(code, token, force=force_refresh)
            if history_error:
                st.error(history_error)
                st.session_state.model_result = None
            else:
                history_matches = history_payload.get("matches", [])
                model, model_error = poisson_model(history_matches, st.session_state.home, st.session_state.away)
                if model_error:
                    st.error(model_error)
                    st.session_state.model_result = None
                else:
                    st.session_state.model_result = model
                    st.session_state.model_meta = {
                        "cached": was_cached, "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        "matches": len(history_matches), "competition": st.session_state.competition
                    }
        model = st.session_state.model_result
        if model:
            meta = st.session_state.get("model_meta", {})
            st.success("Prediction calculated from available completed match results.")
            st.caption(f"Data source: football-data.org | Matches returned: {meta.get('matches', 'cached')} | Cache used: {'Yes' if meta.get('cached') else 'No'}")
            p1, p2, p3 = st.columns(3)
            p1.metric(f"{st.session_state.home} win", f"{model['home_prob']*100:.1f}%")
            p2.metric("Draw", f"{model['draw_prob']*100:.1f}%")
            p3.metric(f"{st.session_state.away} win", f"{model['away_prob']*100:.1f}%")
            st.subheader("Expected goals (model estimates, not xG)")
            x1, x2 = st.columns(2)
            x1.metric(st.session_state.home, f"{model['home_xg']:.2f}")
            x2.metric(st.session_state.away, f"{model['away_xg']:.2f}")
            st.markdown("**Most likely scorelines**")
            score_cols = st.columns(5)
            for i, (prob, hg, ag) in enumerate(model["scores"]):
                score_cols[i].metric(f"{hg} – {ag}", f"{prob*100:.1f}%")
            st.markdown("**Goal markets (model probabilities)**")
            g1, g2, g3, g4 = st.columns(4)
            g1.metric("BTTS — Yes", f"{model['btts']*100:.1f}%")
            g2.metric("Over 1.5", f"{model['over'][1.5]*100:.1f}%")
            g3.metric("Over 2.5", f"{model['over'][2.5]*100:.1f}%")
            g4.metric("Over 3.5", f"{model['over'][3.5]*100:.1f}%")
            st.markdown("**Recent form (last 10 completed competition matches)**")
            for label, stats in ((st.session_state.home, model["home_stats"]), (st.session_state.away, model["away_stats"])):
                st.write(f"**{label}:** {stats['wins']}W – {stats['draws']}D – {stats['losses']}L | Goals: {stats['gf']:.2f} scored / {stats['ga']:.2f} conceded per match | Sample: {stats['n']}")
                st.caption("Latest results: " + " · ".join(f"{x['result']} vs {x['opponent']} ({x['gf']}-{x['ga']})" for x in stats["recent"][:5]))
            st.caption(f"Competition baseline: {model['league_home_avg']:.2f} home goals and {model['league_away_avg']:.2f} away goals per match. Completed matches in model sample: {model['finished_count']}.")
            st.info(f"Sample-based confidence label: {model['confidence']}. This is not a calibrated probability of being correct. Model uncertainty remains substantial, especially with few home/away matches.")
            if st.button("💾 Save This Prediction", use_container_width=True):
                pid = save_prediction(st.session_state.competition, st.session_state.home, st.session_state.away, st.session_state.match_date, model)
                st.success("Prediction saved to the Prediction Tracker.")
            st.caption("Method: independent Poisson goal distributions based on competition scoring rates, venue-specific attack/defence, and recency-weighted recent goals. No xG adjustment, player availability adjustment, bookmaker odds or calibration has been applied.")

    st.divider()
    if st.button("💾 Save Match Research", use_container_width=True):
        if not st.session_state.home.strip() or not st.session_state.away.strip():
            st.error("Enter both teams before saving.")
        elif st.session_state.home.strip().lower() == st.session_state.away.strip().lower():
            st.error("Choose two different teams.")
        else:
            save_match(st.session_state.mid, st.session_state.competition, st.session_state.home, st.session_state.away,
                       st.session_state.match_date, st.session_state.research, st.session_state.sources,
                       st.session_state.research_dates, st.session_state.claims)
            st.success("Research saved successfully!")

    st.divider()
    st.subheader("05 — Claude Prompt Generator")
    if st.button("Generate Claude Prompt", use_container_width=True):
        if not st.session_state.home.strip() or not st.session_state.away.strip():
            st.error("Enter both teams first.")
        else:
            prompt = f"""You are an independent expert football statistical analyst.

MATCH INFORMATION
Competition: {st.session_state.competition}
Date: {st.session_state.match_date}
Home: {st.session_state.home}
Away: {st.session_state.away}

IMPORTANT RULES
- Never invent missing data or present assumptions as verified facts.
- Evaluate source reliability and recency; identify contradictions.
- Distinguish confirmed lineups from predicted lineups.
- Home/draw/away probabilities must total 100%; explain uncertainty.
- Do not recommend gambling or treat predictions as guaranteed outcomes.

RESEARCH QUALITY
Quality score: {analysis['quality']}/100
Completed: {analysis['completed']}/10 | Sourced: {analysis['sourced']}/10 | Fresh: {analysis['fresh']}/10
Missing: {', '.join(analysis['missing']) or 'None'}
Potential contradictions: {chr(10).join(contradictions) or 'None detected by basic keyword screening'}

RESEARCH MATERIAL
"""
            for name in CATEGORIES:
                prompt += f"\n\n## {name}\n{st.session_state.research[name] or 'NOT PROVIDED'}\nResearch date: {st.session_state.research_dates[name]}\nSources: {st.session_state.sources[name] or 'NOT PROVIDED'}\nPublisher classification: {'; '.join(classify_sources(st.session_state.sources[name]))}"
            prompt += "\n\nCLAIM-LEVEL EVIDENCE REGISTER\n"
            for claim in st.session_state.claims:
                prompt += f"\n- {claim.get('category')}: {claim.get('text')}\n  Status (researcher-entered): {claim.get('status')}\n  Sources: {claim.get('sources') or 'NOT PROVIDED'}\n  Publication date: {claim.get('publication_date', 'Unknown')}\n  Checked: {claim.get('checked_date', 'Unknown')}\n"
            if not st.session_state.claims:
                prompt += "No individual claims recorded.\n"
            prompt += """
AUTOMATIC API DATA
The app can retrieve fixtures, standings and completed match results from football-data.org when available. Do not assume retrieval succeeded unless the data is shown. This source does not provide all required items such as xG, injuries, lineups or tactics.

REQUIRED ANALYSIS
Assess recent form, home/away performance, xG if genuinely sourced, injuries, lineups, tactics, head-to-head, rest, competition context, 1X2 probabilities, expected goals, likely scores, goal totals, BTTS, scenarios, confidence and uncertainty.
Explain methods. Do not calculate unsupported statistics. Separate statistical model outputs from tactical judgment.

FINAL CONCLUSION
Give a balanced match assessment and explain what could change it. Do not manufacture certainty.
"""
            st.session_state.generated_prompt = prompt
    if st.session_state.generated_prompt:
        st.text_area("Generated Claude Prompt", value=st.session_state.generated_prompt, height=400)
        st.download_button("Download Claude Prompt", st.session_state.generated_prompt, file_name="bahiabet_claude_prompt.txt")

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
        st.info("Research loaded. Select Match Research in the sidebar to view and edit it.")
        st.session_state.page_notice = False

elif page == "Prediction Tracker":
    st.subheader("📈 Prediction Tracker")
    st.caption("Saved forecasts are compared with completed results when the same match appears in the retrieved competition history.")
    token = st.secrets.get("FOOTBALL_DATA_TOKEN", "")
    if st.button("Refresh results and evaluate saved predictions", use_container_width=True):
        if not token:
            st.error("Football-data API token is missing.")
        else:
            total_updates = 0
            errors = []
            competitions_to_check = competitions_needing_evaluation()
            for competition in competitions_to_check:
                code = COMPETITION_CODES.get(competition)
                if not code:
                    continue
                payload, error, _ = fetch_competition_history(code, token, force=True)
                if error:
                    errors.append(f"{competition}: {error}")
                else:
                    total_updates += evaluate_predictions(payload.get("matches", []))
            st.success(f"Newly evaluated predictions: {total_updates}")
            for err in errors:
                st.warning(err)
    predictions = list_predictions()
    if not predictions:
        st.info("No saved predictions yet. Generate and save a prediction from Match Research.")
    else:
        evaluated = [r for r in predictions if r[10] is not None and r[11] is not None]
        correct = 0
        brier_values = []
        for r in evaluated:
            actual_outcome = "H" if r[10] > r[11] else ("D" if r[10] == r[11] else "A")
            predicted_outcome = max(zip((r[6], r[7], r[8]), ("H", "D", "A")))[1]
            correct += predicted_outcome == actual_outcome
            outcomes = (1 if actual_outcome == "H" else 0, 1 if actual_outcome == "D" else 0, 1 if actual_outcome == "A" else 0)
            brier_values.append(sum((p - o) ** 2 for p, o in zip((r[6], r[7], r[8]), outcomes)))
        a, b, c = st.columns(3)
        a.metric("Saved predictions", len(predictions))
        b.metric("Evaluated", len(evaluated))
        c.metric("1X2 accuracy", f"{correct/len(evaluated)*100:.1f}%" if evaluated else "—")
        if brier_values:
            st.metric("Mean Brier score (lower is better)", f"{sum(brier_values)/len(brier_values):.3f}")
        for r in predictions:
            pid, comp, home, away, match_date, created, hp, dp, ap, score, ah, aa, evaluated_at = r
            with st.expander(f"{home} vs {away} — {match_date}"):
                st.caption(f"{comp} | Saved {created} | Model V3.4-Poisson")
                st.write(f"Forecast: Home {hp*100:.1f}% · Draw {dp*100:.1f}% · Away {ap*100:.1f}%")
                st.write(f"Expected goals: {home} {r[13]:.2f} · {away} {r[14]:.2f}")
                st.write(f"Most likely score: {score}")
                if ah is not None:
                    st.success(f"Actual result: {ah}-{aa}")
                else:
                    st.info("Not evaluated yet.")
                if st.button("Delete prediction", key="delete_prediction_" + pid):
                    with connect() as conn:
                        conn.execute("DELETE FROM predictions WHERE id=?", (pid,))
                    st.rerun()

st.divider()
st.caption("BahiaBet V3.4 | Statistical Prediction & Evidence Intelligence")
