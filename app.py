import html
import streamlit as st
import sqlite3
import json
import uuid
import re
import math
import csv
import io
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse, urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

st.set_page_config(page_title="BahiaBet", page_icon="⚽", layout="centered")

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
        columns = [r[1] for r in conn.execute("PRAGMA table_info(predictions)")]
        missing = [c for c in ("kickoff_utc", "created_utc", "fixture_id") if c not in columns]
        if missing:
            if any(conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in ("matches", "api_cache", "predictions")):
                stamp = datetime.now().strftime("%Y%m%d%H%M%S")
                with open(f"{DB}.pre_timing_{stamp}.bak", "wb") as f:
                    f.write(db_backup_bytes())
            for column in missing:
                conn.execute(f"ALTER TABLE predictions ADD COLUMN {column} TEXT")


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
    return bool(a) and a == b


def team_key(team):
    return team.get("id") or "name:" + norm_team(team.get("name"))


def resolve_team(matches, name):
    """Return exactly one team ID, or None. Never guesses from part of a name."""
    if isinstance(name, int):
        return name
    target = norm_team(name)
    if not target:
        return None
    for field in ("name", "shortName", "tla"):
        keys = {team_key(t) for m in matches
                for t in (m.get("homeTeam") or {}, m.get("awayTeam") or {})
                if norm_team(t.get(field)) == target}
        if keys:
            return keys.pop() if len(keys) == 1 else None
    return None


def team_matches(matches, team_name):
    key = resolve_team(matches, team_name)
    if key is None:
        return []
    return [m for m in matches if key in (team_key(m.get("homeTeam") or {}), team_key(m.get("awayTeam") or {}))]


def match_goals(match):
    """Goals after 90 minutes; extra time and shootouts are excluded."""
    if match.get("status", "FINISHED") != "FINISHED":
        return None
    score = match.get("score") or {}
    field = "fullTime" if score.get("duration", "REGULAR") == "REGULAR" else "regularTime"
    goals = score.get(field) or {}
    try:
        return int(goals["home"]), int(goals["away"])
    except (KeyError, TypeError, ValueError):
        return None


# Optional match-xG blend (football-data.co.uk Premier League file). Off by default.
XG_WEIGHT = 0.5
# Optional "calmer goals" test: halfway to the league goal total, plus a low-score (draw) correction.
CALM_TOTAL = 0.5
CALM_RHO = -0.1
XG_CSV_NAMES = {
    "Arsenal": "Arsenal FC", "Aston Villa": "Aston Villa FC", "Bournemouth": "AFC Bournemouth",
    "Brentford": "Brentford FC", "Brighton": "Brighton & Hove Albion FC", "Burnley": "Burnley FC",
    "Chelsea": "Chelsea FC", "Coventry": "Coventry City FC", "Crystal Palace": "Crystal Palace FC",
    "Everton": "Everton FC", "Fulham": "Fulham FC", "Hull": "Hull City AFC", "Ipswich": "Ipswich Town FC",
    "Leeds": "Leeds United FC", "Liverpool": "Liverpool FC", "Man City": "Manchester City FC",
    "Man United": "Manchester United FC", "Newcastle": "Newcastle United FC",
    "Nott'm Forest": "Nottingham Forest FC", "Sunderland": "Sunderland AFC",
    "Tottenham": "Tottenham Hotspur FC", "West Ham": "West Ham United FC",
    "Wolves": "Wolverhampton Wanderers FC"
}


def parse_xg_csv(raw):
    """Read match xG from a football-data.co.uk file. Unknown team names are reported, never guessed."""
    rows, unknown = [], set()
    for line in csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="replace"))):
        try:
            day = datetime.strptime(line["Date"].strip(), "%d/%m/%Y").date()
            xg = (float(line["HxG"]), float(line["AxG"]))
            names = (line["HomeTeam"].strip(), line["AwayTeam"].strip())
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if not all(math.isfinite(v) and v >= 0 for v in xg):
            continue
        unknown.update(n for n in names if n not in XG_CSV_NAMES)
        if all(n in XG_CSV_NAMES for n in names):
            home, away = (norm_team(XG_CSV_NAMES[n]) for n in names)
            rows.append((home, away, day, xg))
    return rows, sorted(unknown)


def attach_xg(matches, rows):
    """Return copies of finished matches with their xG added (same teams, date within one day)."""
    index = {}
    for home, away, day, xg in rows:
        index.setdefault((home, away), []).append((day, xg))
    out = []
    for m in matches:
        key = tuple(norm_team((m.get(side) or {}).get("name")) for side in ("homeTeam", "awayTeam"))
        try:
            played = date.fromisoformat((m.get("utcDate") or "")[:10])
        except ValueError:
            played = None
        found = [xg for day, xg in index.get(key, []) if played and abs((day - played).days) <= 1]
        if len(found) == 1 and match_goals(m) is not None:
            m = dict(m, xg=found[0])
        out.append(m)
    return out


def weighted_average(values, weights):
    if not values:
        return None
    return sum(v * w for v, w in zip(values, weights)) / sum(weights)


def summarize_team(matches, team_name, goals_of=None):
    relevant = []
    key = resolve_team(matches, team_name)
    for m in team_matches(matches, team_name):
        goals = (goals_of or match_goals)(m)
        if goals is None:
            continue
        hname = (m.get("homeTeam") or {}).get("name", "")
        aname = (m.get("awayTeam") or {}).get("name", "")
        is_home = team_key(m.get("homeTeam") or {}) == key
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


def poisson_model(matches, home_name, away_name, before=None, neutral=False, xg_weight=0.0, calm=False):
    if before:
        cut = str(before)[:10]
        eve = str(date.fromisoformat(cut) - timedelta(days=1))
        matches = [m for m in matches if "" < (m.get("utcDate") or "")[:10] < cut]
        pair = {resolve_team(matches, home_name), resolve_team(matches, away_name)}
        matches = [m for m in matches if not (m["utcDate"][:10] >= eve and
                   {team_key(m.get("homeTeam") or {}), team_key(m.get("awayTeam") or {})} == pair)]
    finished = []
    for m in matches:
        goals = match_goals(m)
        if goals is not None:
            finished.append((m, goals[0], goals[1]))
    if len(finished) < 20:
        return None, "Not enough completed competition matches to build a dependable league baseline (minimum 20)."

    # With xg_weight 0 (the default) every rate below uses real goals only.
    with_xg = [x for x in finished if xg_weight and x[0].get("xg")]
    xg_total = sum(sum(x[0]["xg"]) for x in with_xg)
    rate_goals = match_goals
    if xg_total > 0:
        conversion = sum(x[1] + x[2] for x in with_xg) / xg_total  # earlier matches only

        def rate_goals(m):
            goals = match_goals(m)
            if goals is None or not m.get("xg"):
                return goals
            return tuple((1 - xg_weight) * g + xg_weight * conversion * x for g, x in zip(goals, m["xg"]))
    else:
        with_xg = []

    real_home = sum(x[1] for x in finished) / len(finished)
    real_away = sum(x[2] for x in finished) / len(finished)
    league_home = sum(rate_goals(x[0])[0] for x in finished) / len(finished)
    league_away = sum(rate_goals(x[0])[1] for x in finished) / len(finished)
    if league_home <= 0 or league_away <= 0:
        return None, "The competition scoring baseline is invalid."

    keys = (resolve_team(matches, home_name), resolve_team(matches, away_name))
    if None in keys or keys[0] == keys[1]:
        return None, "A team could not be matched exactly in the earlier competition history. Use the fixture's full team names."
    hs = summarize_team(matches, home_name)
    aws = summarize_team(matches, away_name)
    if hs["n"] < 3 or aws["n"] < 3:
        return None, "Not enough recent results for both teams (at least 3 each are required)."
    # Rates for the calculation; hs and aws keep the real scores shown on screen.
    rate_hs, rate_aws = hs, aws
    if with_xg:
        rate_hs = summarize_team(matches, home_name, rate_goals)
        rate_aws = summarize_team(matches, away_name, rate_goals)

    if neutral:
        league_home = league_away = (league_home + league_away) / 2
        real_home = real_away = (real_home + real_away) / 2
        for st_ in (rate_hs, rate_aws):
            n = len(st_["all"])
            gf = sum(x["gf"] for x in st_["all"]) / n
            ga = sum(x["ga"] for x in st_["all"]) / n
            st_.update(home_gf=gf, away_gf=gf, home_ga=ga, away_ga=ga, home_n=n, away_n=n)

    # Blend each team's recent rates with league rates to reduce small-sample noise.
    # Venue rates are used when available; overall recent rates remain the fallback.
    def blend(observed, baseline, n, prior=6):
        if observed is None:
            return baseline
        return (observed * n + baseline * prior) / (n + prior)

    h_attack = blend(rate_hs["home_gf"], league_home, rate_hs["home_n"])
    h_defence = blend(rate_hs["home_ga"], league_away, rate_hs["home_n"])
    a_attack = blend(rate_aws["away_gf"], league_away, rate_aws["away_n"])
    a_defence = blend(rate_aws["away_ga"], league_home, rate_aws["away_n"])

    # Recent weighted form adds a limited adjustment; it cannot dominate the venue baseline.
    h_form_attack = blend(rate_hs["weighted_gf"], league_home, rate_hs["n"], prior=8)
    h_form_defence = blend(rate_hs["weighted_ga"], league_away, rate_hs["n"], prior=8)
    a_form_attack = blend(rate_aws["weighted_gf"], league_away, rate_aws["n"], prior=8)
    a_form_defence = blend(rate_aws["weighted_ga"], league_home, rate_aws["n"], prior=8)

    home_attack_ratio = 0.70 * (h_attack / league_home) + 0.30 * (h_form_attack / league_home)
    home_def_ratio = 0.70 * (h_defence / league_away) + 0.30 * (h_form_defence / league_away)
    away_attack_ratio = 0.70 * (a_attack / league_away) + 0.30 * (a_form_attack / league_away)
    away_def_ratio = 0.70 * (a_defence / league_home) + 0.30 * (a_form_defence / league_home)

    # Multiplicative expected-goal model based on league scoring and venue-adjusted attack/defence.
    home_xg = league_home * home_attack_ratio * away_def_ratio
    away_xg = league_away * away_attack_ratio * home_def_ratio
    home_xg = min(4.5, max(0.15, home_xg))
    away_xg = min(4.5, max(0.15, away_xg))

    if calm:
        # Same share of goals for each side; only the expected total moves.
        total_goals, league_total = home_xg + away_xg, real_home + real_away
        scale = max(0.3, league_total + CALM_TOTAL * (total_goals - league_total)) / total_goals
        home_xg, away_xg = home_xg * scale, away_xg * scale

    matrix = [[poisson_prob(i, home_xg) * poisson_prob(j, away_xg) for j in range(MAX_GOALS + 1)] for i in range(MAX_GOALS + 1)]
    if calm:
        matrix[0][0] *= 1 - home_xg * away_xg * CALM_RHO
        matrix[0][1] *= 1 + home_xg * CALM_RHO
        matrix[1][0] *= 1 + away_xg * CALM_RHO
        matrix[1][1] *= 1 - CALM_RHO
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
        "league_home_avg": real_home, "league_away_avg": real_away, "xg_matches": len(with_xg), "calm": calm,
        "finished_count": len(finished), "confidence": confidence,
        "matrix": matrix
    }
    return result, None



MARKETS = {
    "btts": lambda h, a: h > 0 and a > 0, "over1.5": lambda h, a: h + a > 1,
    "over2.5": lambda h, a: h + a > 2, "over3.5": lambda h, a: h + a > 3
}


def calibration_table(rows):
    pairs = {"1X2": [(r[k], r["actual_outcome"] == o) for r in rows
                     for k, o in (("home_prob", "H"), ("draw_prob", "D"), ("away_prob", "A"))]}
    for m in MARKETS:
        pairs[m] = [(r[m + "_prob"], r[m + "_actual"]) for r in rows]
    table = []
    for market, values in pairs.items():
        for b in range(10):
            group = [(p, o) for p, o in values if min(int(p * 10), 9) == b]
            if group:
                table.append({"Market": market, "Range": f"{b*10}-{b*10+10}%", "N": len(group),
                              "Mean predicted %": round(100 * sum(p for p, _ in group) / len(group), 1),
                              "Observed %": round(100 * sum(o for _, o in group) / len(group), 1)})
    return table


def rows_to_csv(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def db_backup_bytes():
    handle, path = tempfile.mkstemp()
    os.close(handle)
    source, target = connect(), sqlite3.connect(path)
    source.backup(target)
    source.close()
    target.close()
    with open(path, "rb") as f:
        data = f.read()
    os.remove(path)
    return data


def walk_forward_backtest(matches, xg_weight=0.0, calm=False):
    """Evaluate the existing Poisson model on past matches without future-data leakage.

    For each target match, the model only receives completed matches from strictly
    earlier calendar dates. Same-day matches are excluded to avoid relying on
    kickoff ordering or results that may not have been available at prediction time.
    """
    finished = []
    for match in matches:
        goals = match_goals(match)
        kickoff = (match.get("utcDate") or "")
        match_day = kickoff[:10]
        if goals is not None and len(match_day) == 10:
            finished.append((match_day, match, goals[0], goals[1]))

    finished.sort(key=lambda item: (item[0], item[1].get("utcDate", "")))
    evaluated = []
    skipped = 0
    for match_day, target, actual_home, actual_away in finished:
        # Strictly earlier dates only: never train on the target or same-day results.
        prior_matches = [item[1] for item in finished if item[0] < match_day]
        home_name = (target.get("homeTeam") or {}).get("name", "")
        away_name = (target.get("awayTeam") or {}).get("name", "")
        model, error = poisson_model(
            prior_matches, team_key(target.get("homeTeam") or {}), team_key(target.get("awayTeam") or {}),
            neutral=(target.get("competition") or {}).get("code") == "WC", xg_weight=xg_weight, calm=calm)
        if error or not model:
            skipped += 1
            continue

        probs = (model["home_prob"], model["draw_prob"], model["away_prob"])
        actual_index = 0 if actual_home > actual_away else (1 if actual_home == actual_away else 2)
        predicted_index = max(range(3), key=lambda index: probs[index])
        one_hot = tuple(1.0 if index == actual_index else 0.0 for index in range(3))
        brier = sum((prob - outcome) ** 2 for prob, outcome in zip(probs, one_hot))
        log_loss = -math.log(max(1e-15, probs[actual_index]))
        best_score = model["scores"][0]
        n = len(prior_matches)
        prior = [match_goals(m) for m in prior_matches]
        freq = [(sum(test(h, a) for h, a in prior) + 1) / (n + 3)
                for test in (lambda h, a: h > a, lambda h, a: h == a, lambda h, a: h < a)]
        extra = {"base_brier": sum((p - o) ** 2 for p, o in zip(freq, one_hot)),
                 "base_log_loss": -math.log(freq[actual_index])}
        for name, test in MARKETS.items():
            outcome = int(test(actual_home, actual_away))
            p = model["btts"] if name == "btts" else model["over"][float(name[4:])]
            base = (sum(test(h, a) for h, a in prior) + 1) / (n + 2)
            extra.update({name + "_prob": p, name + "_actual": outcome,
                          name + "_brier": (p - outcome) ** 2, name + "_base_brier": (base - outcome) ** 2})
        if xg_weight:
            extra["xg_matches"] = model["xg_matches"]
        evaluated.append({**extra,
            "date": match_day,
            "home": home_name,
            "away": away_name,
            "actual": f"{actual_home}-{actual_away}",
            "predicted": f"{best_score[1]}-{best_score[2]}",
            "actual_outcome": ("H", "D", "A")[actual_index],
            "predicted_outcome": ("H", "D", "A")[predicted_index],
            "home_prob": probs[0], "draw_prob": probs[1], "away_prob": probs[2],
            "brier": brier, "log_loss": log_loss,
            "goal_mae": (abs(model["home_xg"] - actual_home) + abs(model["away_xg"] - actual_away)) / 2,
            "exact_score": best_score[1] == actual_home and best_score[2] == actual_away
        })

    if not evaluated:
        return None, (
            f"No matches could be evaluated. {skipped} historical match(es) were skipped "
            "because there was not enough earlier competition and team history."
        )

    count = len(evaluated)
    summary = {
        "evaluated": count,
        "skipped": skipped,
        "accuracy": sum(row["actual_outcome"] == row["predicted_outcome"] for row in evaluated) / count,
        "brier": sum(row["brier"] for row in evaluated) / count,
        "log_loss": sum(row["log_loss"] for row in evaluated) / count,
        "goal_mae": sum(row["goal_mae"] for row in evaluated) / count,
        "exact_score_rate": sum(row["exact_score"] for row in evaluated) / count,
        "results": evaluated
    }
    for key in ["base_brier", "base_log_loss"] + [m + s for m in MARKETS for s in ("_brier", "_base_brier")]:
        summary[key] = sum(row[key] for row in evaluated) / count
    summary["markets"] = [{
        "Market": m, "Hit rate %": round(100 * sum((r[m + "_prob"] >= 0.5) == r[m + "_actual"] for r in evaluated) / count, 1),
        "Model Brier": round(summary[m + "_brier"], 4), "Baseline Brier": round(summary[m + "_base_brier"], 4)
    } for m in MARKETS]
    summary["calibration"] = calibration_table(evaluated)
    return summary, None


def compare_calm(current, calm):
    """Current model against calmer goals on the same matches. Lower is better."""
    table = []
    for measure, key in (("1X2", "brier"), ("Over 1.5", "over1.5_brier"), ("Over 2.5", "over2.5_brier"),
                         ("Over 3.5", "over3.5_brier"), ("Both teams score", "btts_brier")):
        old, new = current[key], calm[key]
        better = "Same" if abs(old - new) < 0.00005 else ("Calmer" if new < old else "Current")
        table.append({"Market": measure, "Current": round(old, 4), "Calmer": round(new, 4), "Better": better})
    return table


def compare_backtests(current, new):
    """Current model against the xG blend on exactly the same matches. Lower is better."""
    base = {(r["date"], r["home"], r["away"]): r for r in current["results"]}
    pairs = [(base[(r["date"], r["home"], r["away"])], r) for r in new["results"]
             if (r["date"], r["home"], r["away"]) in base]
    table = []
    for label, group in (("All tested", pairs), ("xG in history", [p for p in pairs if p[1]["xg_matches"]])):
        if not group:
            continue
        for measure, key in (("1X2 Brier", "brier"), ("1X2 log loss", "log_loss"), ("Over 2.5 Brier", "over2.5_brier")):
            old = sum(p[0][key] for p in group) / len(group)
            blend = sum(p[1][key] for p in group) / len(group)
            better = "Same" if abs(old - blend) < 0.00005 else ("With xG" if blend < old else "Current")
            table.append({"Matches": f"{label} ({len(group)})", "Measure": measure,
                          "Current": round(old, 4), "With xG": round(blend, 4), "Better": better})
    return table


def parse_utc(text):
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def classify_timing(created, match_date, version, kickoff_utc=None, created_utc=None):
    """'prospective' only when saving provably happened before kickoff."""
    if (version or "").endswith("-retrospective"):
        return "retrospective"
    try:
        if created_utc:
            earliest = latest = parse_utc(created_utc)
        else:
            # Old records hold server local time in an unknown zone (UTC-12 to UTC+14).
            local = parse_utc(created)
            earliest, latest = local - timedelta(hours=14), local + timedelta(hours=12)
        if kickoff_utc:
            kickoff = parse_utc(kickoff_utc)
            if latest < kickoff:
                return "prospective"
            return "retrospective" if earliest >= kickoff else "unverified"
        return "retrospective" if earliest.date() > date.fromisoformat(match_date) else "unverified"
    except (AttributeError, TypeError, ValueError):
        return "unverified"


def same_fixture(a, b):
    """Each argument is (competition, home, away, match_date, fixture_id)."""
    if a[3] != b[3]:
        return False
    if a[4] is not None and b[4] is not None:
        return str(a[4]) == str(b[4])
    return a[0] == b[0] and (norm_team(a[1]), norm_team(a[2])) == (norm_team(b[1]), norm_team(b[2]))


def fixture_of(row):
    return (row[1], row[2], row[3], row[4], row[18])


def split_duplicates(rows):
    """First saved record per fixture, then the later extras. Nothing is changed in the database."""
    seen, first, extra = [], [], []
    for r in sorted(reversed(list(rows)), key=lambda r: r[5] or ""):
        (extra if any(same_fixture(fixture_of(r), x) for x in seen) else first).append(r)
        seen.append(fixture_of(r))
    return first, extra


def tracker_groups(rows):
    groups = {name: [] for name in ("prospective", "retrospective", "unverified")}
    for r in rows:
        groups[classify_timing(r[5], r[4], r[15], r[16], r[17])].append(r)
    stats = {}
    for name, items in groups.items():
        items, extra = split_duplicates(items)
        done = [r for r in items if r[10] is not None and r[11] is not None]
        hits, brier = 0, 0.0
        for r in done:
            actual = 0 if r[10] > r[11] else (1 if r[10] == r[11] else 2)
            probs = r[6:9]
            hits += max(range(3), key=lambda i: probs[i]) == actual
            brier += sum((p - (i == actual)) ** 2 for i, p in enumerate(probs))
        stats[name] = {"saved": len(items), "extra": len(extra), "extra_ids": [r[0] for r in extra], "evaluated": len(done),
                       "accuracy": hits / len(done) if done else None,
                       "brier": brier / len(done) if done else None}
    return stats


def lookup_kickoff(competition, home, away, match_date, token):
    code = COMPETITION_CODES.get(competition)
    if not code or not token:
        return None, None, None
    payload, error = fetch_fixtures(code, match_date - timedelta(days=1), match_date + timedelta(days=1), token)
    if error:
        return None, None, None
    matches = payload.get("matches", [])
    keys = (resolve_team(matches, home), resolve_team(matches, away))
    for m in matches:
        if ((m.get("utcDate") or "")[:10] == str(match_date)
                and (team_key(m.get("homeTeam") or {}), team_key(m.get("awayTeam") or {})) == keys):
            return m.get("utcDate"), m.get("status"), m.get("id")
    return None, None, None


def save_prediction(competition, home, away, match_date, model, kickoff=None, status=None, fixture_id=None, allow_revision=False):
    pid = str(uuid.uuid4())
    made = datetime.now(timezone.utc).isoformat(timespec="seconds")
    version = "V4.0-S1-Poisson"
    if model.get("xg_matches"):
        version += "-xG50"
    if model.get("calm"):
        version += "-calm"
    if status in ("IN_PLAY", "PAUSED", "FINISHED", "AWARDED", "SUSPENDED"):
        version += "-retrospective"
    elif status in ("POSTPONED", "CANCELLED"):
        kickoff = None
    # An unconfirmed 00:00 time that has passed proves nothing either way.
    if status == "SCHEDULED" and kickoff and kickoff.endswith("T00:00:00Z") and parse_utc(made) >= parse_utc(kickoff):
        kickoff = None
    best = model["scores"][0]
    with connect() as conn:
        # Lock first so two quick saves cannot both pass the check.
        conn.execute("BEGIN IMMEDIATE")
        new_fixture = (competition, home, away, str(match_date), fixture_id)
        forecast = (model["home_prob"], model["draw_prob"], model["away_prob"])
        existing = [r for r in conn.execute("""SELECT competition, home, away, match_date, fixture_id,
                    home_prob, draw_prob, away_prob FROM predictions""") if same_fixture(new_fixture, r[:5])]
        identical = any(all(abs(a - b) < 1e-9 for a, b in zip(forecast, r[5:])) for r in existing)
        if identical or (existing and not allow_revision):
            return None
        conn.execute("""
        INSERT INTO predictions
        (id, competition, home, away, match_date, created, model_version,
         home_prob, draw_prob, away_prob, home_xg, away_xg, predicted_score, created_utc, kickoff_utc, fixture_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            pid, competition, home, away, str(match_date),
            datetime.now().isoformat(timespec="seconds"), version,
            model["home_prob"], model["draw_prob"], model["away_prob"],
            model["home_xg"], model["away_xg"], f"{best[1]}-{best[2]}", made, kickoff, fixture_id
        ))
    return pid


def list_predictions():
    with connect() as conn:
        return conn.execute("""
        SELECT id, competition, home, away, match_date, created,
               home_prob, draw_prob, away_prob, predicted_score,
               actual_home, actual_away, evaluated, home_xg, away_xg, model_version, kickoff_utc, created_utc, fixture_id
        FROM predictions ORDER BY created DESC, rowid DESC
        """).fetchall()


def competitions_needing_evaluation():
    with connect() as conn:
        rows = conn.execute("""
        SELECT DISTINCT competition FROM predictions
        WHERE actual_home IS NULL OR kickoff_utc IS NULL OR fixture_id IS NULL
        """).fetchall()
    return [row[0] for row in rows]


def evaluate_predictions(matches):
    updates = 0
    with connect() as conn:
        rows = conn.execute("""
        SELECT id, competition, home, away, match_date, kickoff_utc, actual_home
        FROM predictions WHERE actual_home IS NULL OR kickoff_utc IS NULL OR fixture_id IS NULL
        """).fetchall()
        for pid, competition, home, away, match_date, stored, known in rows:
            code = COMPETITION_CODES.get(competition)
            if not code:
                continue
            for m in matches:
                if (m.get("competition") or {}).get("code") != code:
                    continue
                if (resolve_team([m], home) != team_key(m.get("homeTeam") or {})
                        or resolve_team([m], away) != team_key(m.get("awayTeam") or {})):
                    continue
                if (m.get("utcDate") or "")[:10] != match_date:
                    continue
                times = [t for t in (stored, m.get("utcDate")) if t and "T" in t]
                if times:
                    # Keep the earlier time if the fixture was rescheduled.
                    conn.execute("UPDATE predictions SET kickoff_utc=? WHERE id=?", (min(times, key=parse_utc), pid))
                conn.execute("UPDATE predictions SET fixture_id=COALESCE(fixture_id, ?) WHERE id=?", (m.get("id"), pid))
                goals = match_goals(m)
                if goals is not None and known is None:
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
    "api_fixtures": [], "api_fixture_labels": [], "model_result": None,
    "backtest_result": None, "backtest_competition": "Premier League"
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

LOGO_B64 = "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"

st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=Manrope:wght@400;600;800&display=swap');
.stApp{background:linear-gradient(180deg,#1d2b37 0,#0f151b 340px);color:#e8eef2;font-family:Manrope,sans-serif}
.block-container{max-width:620px;padding-top:3.5rem}
h1,h2,h3,p,label,summary,span{color:#e8eef2;font-family:Manrope,sans-serif}
[data-testid="stIconMaterial"]{font-family:"Material Symbols Rounded"}
.stButton button,.stDownloadButton button{background:#cfe3ef;border:0;border-radius:12px;min-height:48px;width:100%}
.stButton button p,.stDownloadButton button p{color:#0f151b;font-weight:800}
div[data-baseweb="select"]>div{background:#18222c;border-color:#314351}
[data-testid="stExpander"]{background:#18222c;border-radius:12px}
.brand{display:flex;gap:14px;align-items:center;margin-bottom:8px}.brand img{width:64px;height:64px;border-radius:50%;object-fit:cover;border:2px solid #cfe3ef}
.brand b{font-size:30px;font-weight:800}.brand small{display:block;color:#93a4b1}
.row{margin:12px 0}.row div{display:flex;justify-content:space-between;font-weight:600}
.row i{display:block;height:12px;border-radius:6px;background:#9cc7e0;margin-top:5px}
</style>""", unsafe_allow_html=True)
st.markdown(f'<div class="brand"><img src="data:image/jpeg;base64,{LOGO_B64}"><div><b>BahiaBet</b><small>Football chances, made simple</small></div></div>', unsafe_allow_html=True)

page = st.radio("Menu", ["Predict", "My picks", "Accuracy"], horizontal=True, label_visibility="collapsed")
token = st.secrets.get("FOOTBALL_DATA_TOKEN", "")
leagues = [n for n, c in COMPETITION_CODES.items() if c]
if not token:
    st.error("The football data key is missing. Add FOOTBALL_DATA_TOKEN in the app's Secrets.")
    st.stop()

def bar(label, p):
    st.markdown(f'<div class="row"><div><span>{html.escape(label)}</span><span>{p:.0%}</span></div><i style="width:{p*100:.0f}%"></i></div>', unsafe_allow_html=True)

if page == "Predict":
    league = st.selectbox("League", leagues)
    if st.button("Show upcoming matches"):
        data, err = fetch_fixtures(COMPETITION_CODES[league], date.today(), date.today() + timedelta(days=9), token)
        if err:
            st.error(err)
        else:
            st.session_state.fx = (league, [m for m in data.get("matches", []) if m.get("status") in ("SCHEDULED", "TIMED")])
    saved_league, fixtures = st.session_state.get("fx", (None, []))
    if saved_league == league and not fixtures:
        st.info("No matches in the next 9 days. Try another league.")
    if saved_league == league and fixtures:
        m = st.selectbox("Match", fixtures, format_func=lambda x: f"{x['homeTeam']['name']} v {x['awayTeam']['name']} · {x['utcDate'][8:10]}/{x['utcDate'][5:7]} {x['utcDate'][11:16]} UTC")
        home, away, day = m["homeTeam"]["name"], m["awayTeam"]["name"], date.fromisoformat(m["utcDate"][:10])
        calm = st.toggle("Calmer goals (recommended)", value=True)
        key = (league, m.get("id"), calm)
        if st.button("Get prediction"):
            with st.spinner("Working it out..."):
                hist, err, _ = fetch_competition_history(COMPETITION_CODES[league], token)
                model, err = (None, err) if err else poisson_model(hist.get("matches", []), home, away, before=day, neutral=COMPETITION_CODES[league] == "WC", calm=calm)
            if err:
                st.error(err)
            st.session_state.pred = (key, model)
        saved_key, model = st.session_state.get("pred", (None, None))
        if saved_key == key and model:
            bar(f"{home} wins", model["home_prob"])
            bar("Draw", model["draw_prob"])
            bar(f"{away} wins", model["away_prob"])
            p, h, a = model["scores"][0]
            st.subheader(f"Most likely score: {h}–{a}")
            st.caption(f"That exact score happens only {p:.0%} of the time. These are estimates, not sure results.")
            if st.button("Save my pick"):
                if save_prediction(league, home, away, day, model, m.get("utcDate"), m.get("status"), m.get("id")):
                    st.success("Saved. See it in My picks.")
                else:
                    st.info("You already saved this match.")
            with st.expander("Goals and recent form"):
                bar("Both teams score", model["btts"])
                bar("3 or more goals", model["over"][2.5])
                st.caption("Goal numbers are less reliable than win or draw.")
                for team, s in ((home, model["home_stats"]), (away, model["away_stats"])):
                    st.write(f"**{team}**, last {s['n']}: {s['wins']} won, {s['draws']} drawn, {s['losses']} lost")
            with st.expander("Check team news with an AI"):
                st.caption("Copy this into Gemini or Claude with web search on.")
                st.code(f"Search the web for {home} v {away}, {league}, {day}. Find injuries, suspensions, likely lineups, rest days and manager comments. Give a dated source link for each. Write NOT FOUND if missing; never guess. My model says: home {model['home_prob']:.0%}, draw {model['draw_prob']:.0%}, away {model['away_prob']:.0%}. Say what news it may be missing.", language=None, wrap_lines=True)

elif page == "My picks":
    if st.button("Check results"):
        for comp in competitions_needing_evaluation():
            if COMPETITION_CODES.get(comp):
                data, err, _ = fetch_competition_history(COMPETITION_CODES[comp], token, force=True)
                if err:
                    st.warning(err)
                else:
                    evaluate_predictions(data.get("matches", []))
    rows = list_predictions()
    if not rows:
        st.info("No picks yet. Go to Predict, choose a match and save it.")
    else:
        g = tracker_groups(rows)["prospective"]
        if g["accuracy"] is not None:
            st.subheader(f"Top pick right {g['accuracy']:.0%} of the time")
            st.caption(f"From {g['evaluated']} finished matches saved before kickoff.")
    for r in rows:
        pid, comp, home, away, match_date, created, hp, dp, ap, score, ah, aa = r[:12]
        with st.expander(f"{home} v {away} · " + (f"finished {ah}–{aa}" if ah is not None else "waiting")):
            st.write(f"{home} {hp:.0%}, draw {dp:.0%}, {away} {ap:.0%}. Likely score {score}.")
            st.caption(f"{comp}, {match_date}")
            if st.button("Delete", key="del_" + pid):
                with connect() as conn:
                    conn.execute("DELETE FROM predictions WHERE id=?", (pid,))
                st.rerun()
    if os.path.exists(DB):
        st.download_button("Back up my data", db_backup_bytes(), "bahiabet_backup.db")

else:
    st.write("See how the model would have done on past matches.")
    league = st.selectbox("League", leagues)
    if st.button("Test the model"):
        with st.spinner("Testing, this takes a little while..."):
            hist, err, _ = fetch_competition_history(COMPETITION_CODES[league], token)
            res, err = (None, err) if err else walk_forward_backtest(hist.get("matches", []), calm=True)
        if err:
            st.error(err)
        else:
            st.subheader(f"Top pick was right {res['accuracy']:.0%} of the time")
            better = "better" if res["brier"] < res["base_brier"] else "no better"
            st.write(f"Tested on {res['evaluated']} matches. For win or draw, it did {better} than using league averages. It has not been tested against bookmaker odds.")

st.caption("For research and fun. No prediction is guaranteed.")
