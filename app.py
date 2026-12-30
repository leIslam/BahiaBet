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
    return [row[0] for r