"""python test_final.py app.py V34.py  : runs both apps against a STAND-IN for Streamlit and the API."""
import sys, os, io, json, types, runpy, shutil, sqlite3, tempfile, random, subprocess, urllib.request
from datetime import date, timedelta
new_app, old_app = map(os.path.abspath, sys.argv[1:3]); here = os.path.dirname(os.path.abspath(__file__))
def check(name, ok):
    print("PASS" if ok else "FAIL", name); assert ok
random.seed(1)
T = [{"id": i, "name": f"Team{chr(64+i)} FC"} for i in range(1, 9)]
hist = [{"id": i, "utcDate": f"{date.today()-timedelta(days=200-i)}T15:00:00Z", "status": "FINISHED",
         "competition": {"code": "PL"}, **dict(zip(("homeTeam", "awayTeam"), random.sample(T, 2))),
         "score": {"fullTime": {"home": random.randint(0, 3), "away": random.randint(0, 3)}}} for i in range(120)]
table = {"standings": [{"type": "TOTAL", "table": [{"position": i+1, "team": t, "playedGames": 1, "won": 1,
         "draw": 0, "lost": 0, "points": 3, "goalDifference": 1, "goalsFor": 1, "goalsAgainst": 0} for i, t in enumerate(T)]}]}
urllib.request.urlopen = lambda req, timeout=0: io.BytesIO(json.dumps(table if "standings" in req.full_url else {"matches": hist}).encode())
class Stop(Exception): pass
ERRORS = []
class State(dict):
    __getattr__ = dict.__getitem__; __setattr__ = dict.__setitem__
def run(app, page, state, click=None):
    seen = set(); st = types.ModuleType("streamlit")
    class Box:
        def __enter__(s): return s
        def __exit__(s, *a): return False
        def __getattr__(s, n): return getattr(st, n)
    def widget(kind):
        def f(*a, **k):
            label = str(a[0]) if a and isinstance(a[0], str) else str(k.get("label", "")); key = k.get("key")
            seen.add((kind, label))
            if kind in ("columns", "tabs"): return [Box() for _ in range(a[0] if isinstance(a[0], int) else len(a[0]))]
            if kind in ("expander", "spinner", "container", "form"): return Box()
            if kind in ("button", "form_submit_button"): return bool(click) and click == label
            if kind in ("rerun", "stop"): raise Stop
            if kind in ("radio", "selectbox"):
                if label == "Navigation": return page
                opts = list(a[1] if len(a) > 1 else k["options"])
                v = state.get(key, opts[k.get("index") or 0] if opts else None)
                return v if v in opts else (opts[0] if opts else None)
            if kind in ("text_input", "text_area", "date_input", "checkbox", "number_input"):
                v = state.get(key, k.get("value", a[1] if len(a) > 1 else {"checkbox": False, "date_input": date.today()}.get(kind, "")))
                if key: state[key] = v
                return v
        return f
    st.__getattr__ = widget; st.session_state = state; st.sidebar = Box(); st.secrets = {"FOOTBALL_DATA_TOKEN": "x"}
    sys.modules["streamlit"] = st
    try: runpy.run_path(app, run_name="__main__")
    except Stop: pass
    except Exception as e: ERRORS.append((app, f"{page} [{click}] {type(e).__name__}: {e}"))
    return seen
PAGES = ["Match Research", "Research History", "Prediction Tracker"]
def journey(app):
    os.chdir(tempfile.mkdtemp()); state = State(); seen = set()
    for p in PAGES: seen |= run(app, p, state)
    state.update(competition="Premier League", home="TeamA FC", away="TeamB FC", match_date=date.today()+timedelta(days=3))
    for label in ("⚽ Generate Statistical Prediction", "💾 Save This Prediction", "💾 Save Match Research"):
        seen |= run(app, "Match Research", state, label)
    for p in PAGES: seen |= run(app, p, state)
    db = os.path.abspath("bahiabet.db")
    counts = [sqlite3.connect(db).execute(f"select count(*) from {t}").fetchone()[0] for t in ("matches", "predictions")]
    # every remaining button, one at a time, each on a fresh copy of the data
    clicked = 0
    for page in PAGES + (["Model Backtesting"] if app == new_app else []):
        for kind, label in sorted(run(app, page, State(state))):
            if kind == "button":
                os.chdir(tempfile.mkdtemp()); shutil.copy(db, "bahiabet.db"); seen |= run(app, page, State(state), label); clicked += 1
    return seen, counts, clicked, db
old_seen, old_counts, n_old, old_db = journey(old_app)
new_seen, new_counts, n_new, new_db = journey(new_app)
check(f"V3.4: research and prediction saved; {n_old} buttons run without error", old_counts == [1, 1])
print("INFO errors in V3.4:", sorted({m for a, m in ERRORS if a == old_app}))
check("new app: no page or button raised an error", not [m for a, m in ERRORS if a == new_app])
check(f"new app: research and prediction saved; {n_new} buttons run without error", new_counts == [1, 1])
kinds = ("button", "download_button", "selectbox", "text_input", "text_area", "date_input", "checkbox", "expander")
gone = sorted(x for x in old_seen - new_seen if x[0] in kinds and "—" not in x[1])
print("INFO V3.4 controls not found in new app:", gone)
def verify(db):
    r = subprocess.run([sys.executable, os.path.join(here, "verify_db.py"), new_app, db], capture_output=True, text=True)
    print(r.stdout.strip()); return r.returncode == 0
check("database written by V3.4 migrates and is backed up", verify(old_db))
# rollback: V3.4 code must still work on a migrated database
os.chdir(tempfile.mkdtemp()); shutil.copy(new_db, "bahiabet.db")
for p in PAGES: run(old_app, p, State())
state = State(competition="Premier League", home="TeamA FC", away="TeamB FC", match_date=date.today()+timedelta(days=5))
for label in ("⚽ Generate Statistical Prediction", "💾 Save This Prediction"): run(old_app, "Match Research", state, label)
check("rollback: V3.4 reads and writes the migrated database", sqlite3.connect("bahiabet.db").execute("select count(*) from predictions").fetchone()[0] == 2)

g = runpy.run_path(new_app)
same = g["same_fixture"]; k = lambda h, fid=None, d="2099-01-01": ("PL", h, "TeamB FC", d, fid)
check("IDs: equal ID matches despite spelling", same(k("A", 5), k("TeamA FC", 5)))
check("IDs: different IDs stay separate", not same(k("TeamA FC", 5), k("TeamA FC", 6)))
check("fallback: 'TeamA' matches 'TeamA FC'", same(k("TeamA"), k("TeamA FC", 5)))
check("fallback: other date is separate", not same(k("TeamA FC"), k("TeamA FC", d="2099-01-02")))
print("INFO known gap: nickname without ID matches:", same(k("Man City"), k("Manchester City FC", 5)))
def row(pid, fid, made, probs, ko="2026-05-10T15:00:00Z"):
    return (pid, "PL", "H", "A", "2026-05-10", made, *probs, "", 2, 0, None, 1, 1, "V", ko, made, fid)
H, A = (.7, .2, .1), (.1, .2, .7)
pre, post = "2026-05-09T10:00:00+00:00", "2026-05-11T10:00:00+00:00"
s = g["tracker_groups"]([row("rev", 1, "2026-05-09T11:00:00+00:00", H), row("first", 1, pre, A),
     row("retro", 2, post, H), row("unv", 3, pre, H, None)])
check("only the first record counts (wrong first, right revision)", s["prospective"]["accuracy"] == 0 and s["prospective"]["extra_ids"] == ["rev"])
check("three groups hold only their own results", [(s[n]["evaluated"], s[n]["accuracy"]) for n in ("prospective", "retrospective", "unverified")] == [(1, 0), (1, 1), (1, 1)])
