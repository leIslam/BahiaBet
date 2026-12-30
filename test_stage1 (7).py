"""Run: python test_stage1.py app.py BahiaBet_V3_4_1_.py  (synthetic data, no network)"""
import ast, sys, os, re, math, json, csv, io, sqlite3, tempfile, random, uuid
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse

def load(path):
    g = dict(re=re, math=math, json=json, csv=csv, io=io, os=os, sqlite3=sqlite3, tempfile=tempfile, uuid=uuid,
             date=date, datetime=datetime, timedelta=timedelta, timezone=timezone, urlparse=urlparse)
    body = [n for n in ast.parse(open(path, encoding="utf-8").read()).body if isinstance(n, ast.FunctionDef)
            or isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "").isupper()]
    exec(compile(ast.Module(body, []), path, "exec"), g)
    return g

new, old = load(sys.argv[1]), load(sys.argv[2])
T = {i: {"id": i, "name": f"Team{chr(64+i)} FC"} for i in range(1, 9)}
def M(day, h, a, hg, ag, **score):
    return {"utcDate": f"{day}T15:00:00Z", "status": "FINISHED", "competition": {"code": "PL"},
            "homeTeam": h, "awayTeam": a, "score": {"fullTime": {"home": hg, "away": ag}, **score}}
random.seed(1)
data = [M(str(date(2026,1,1)+timedelta(days=i)), *[T[x] for x in random.sample(range(1,9),2)],
          random.randint(0,4), random.randint(0,3)) for i in range(120)]
model = lambda d, **k: new["poisson_model"](d, "TeamA FC", "TeamB FC", **k)[0]
P = lambda m: (m["home_prob"], m["draw_prob"], m["away_prob"])
def check(name, ok):
    print("PASS" if ok else "FAIL", name); assert ok

psg, pfc = {"id":524,"name":"Paris Saint-Germain FC"}, {"id":1045,"name":"Paris FC"}
s = new["summarize_team"]([M("2026-01-01", psg, pfc, 4, 0)], "Paris FC")["all"][0]
check("Paris FC gets its own loss", (s["gf"], s["ga"]) == (0, 4))
check("partial name is rejected", new["resolve_team"](data, "Team") is None)

m = model(data)
check("1X2 sums to 1", abs(sum(P(m)) - 1) < 1e-9)
o = old["poisson_model"](data, "TeamA FC", "TeamB FC")[0]
check("clean data: identical to V3.4", P(m) == P(o) and m["scores"] == o["scores"])

cut = "2026-04-01"
past = [x for x in data if x["utcDate"][:10] < cut]
extra = past + [M(d, T[1], T[2], 9, 0) for d in (cut, "2026-04-02", "2026-03-31")]
check("target, same-day, future, day-before pairing ignored", P(model(extra, before=cut)) == P(model(past, before=cut)))

a = new["poisson_model"](data, "TeamA FC", "TeamB FC", neutral=True)[0]
b = new["poisson_model"](data, "TeamB FC", "TeamA FC", neutral=True)[0]
check("neutral venue is symmetric", abs(a["home_prob"] - b["away_prob"]) < 1e-12)

pens = M("2026-01-01", T[1], T[2], 7, 6, duration="PENALTY_SHOOTOUT", regularTime={"home":1,"away":1})
check("shootout counts as 1-1", new["match_goals"](pens) == (1, 1))
del pens["score"]["regularTime"]
check("no 90-minute score: excluded", new["match_goals"](pens) is None)

full = new["walk_forward_backtest"](data)[0]
changed = [dict(x, score={"fullTime":{"home":8,"away":8}}) if x["utcDate"][:10] >= cut else x for x in data]
alt = new["walk_forward_backtest"](changed)[0]
probs = lambda r: [(x["home_prob"], x["btts_prob"]) for x in r["results"] if x["date"] <= cut]
check("backtest: later results do not leak", probs(full) == probs(alt))
check("calibration counts", sum(r["N"] for r in full["calibration"] if r["Market"] == "1X2") == 3*full["evaluated"])
check("CSV row count", len(list(csv.DictReader(io.StringIO(new["rows_to_csv"](full["results"]))))) == full["evaluated"])

os.chdir(tempfile.mkdtemp())
old["init_db"]()
old["save_prediction"]("Premier League", "TeamA FC", "TeamB FC", "2026-01-01", o)
before = old["list_predictions"]()[0]
new["init_db"]()
check("V3.4 database rows unchanged", new["list_predictions"]()[0][:15] == before)
open("b.db","wb").write(new["db_backup_bytes"]())
check("backup holds the record", sqlite3.connect("b.db").execute("select count(*) from predictions").fetchone()[0] == 1)
pens["score"]["regularTime"] = {"home":1,"away":1}
new["evaluate_predictions"]([pens])
check("tracker stores 90-minute result", new["list_predictions"]()[0][10:12] == (1, 1))

C = new["classify_timing"]
KO, D, V = "2026-05-10T15:00:00Z", "2026-05-10", "V"
at = lambda t: C("x", D, V, KO, t)
check("same day before kickoff: prospective", at("2026-05-10T14:59:00+00:00") == "prospective")
check("at or after kickoff: retrospective", at(KO) == at("2026-05-10T18:00:00+00:00") == "retrospective")
check("same day, no kickoff: unverified", C("x", D, V, None, "2026-05-10T09:00:00+00:00") == "unverified")
check("old record, days early, no kickoff: unverified", C("2026-05-01T10:00:00", D, V) == "unverified")
check("old record, days early, kickoff known: prospective", C("2026-05-01T10:00:00", D, V, KO) == "prospective")
check("old record, time zone overlap: unverified", C("2026-05-10T10:00:00", D, V, KO) == "unverified")
check("suffix and late dates: retrospective", C("2026-05-01T10:00:00", D, "V-retrospective", KO) == C("2026-05-13T10:00:00", D, V) == "retrospective")
check("bad timestamp: unverified", C(None, D, V) == "unverified")
row = lambda t, score: (0,0,0,0,D,"x",.6,.3,.1,"",*score,None,1,1,V,KO,t,None)
g = new["tracker_groups"]([row("2026-05-09T00:00:00+00:00", (0, 1)), row("2026-05-11T00:00:00+00:00", (1, 0))])
check("retrospective win excluded from prospective metrics", g["prospective"]["accuracy"] == 0 and g["prospective"]["evaluated"] == 1)

os.chdir(tempfile.mkdtemp())
old["init_db"](); old["save_prediction"]("Premier League", "TeamA FC", "TeamB FC", D, o)
saved = old["list_predictions"]()[0]
new["init_db"](); new["init_db"]()
bak = [f for f in os.listdir() if f.endswith(".bak")]
cols = [r[1] for r in sqlite3.connect(bak[0]).execute("PRAGMA table_info(predictions)")]
check("one pre-migration backup, old schema", len(bak) == 1 and "kickoff_utc" not in cols)
check("migration preserves record", new["list_predictions"]()[0][:15] == saved)
fx = M("2099-01-01", T[1], T[2], None, None); fx["status"] = "TIMED"
new["fetch_fixtures"] = lambda *a: ({"matches": [fx]}, None)
args = ("Premier League", "TeamA FC", "TeamB FC", date(2099, 1, 1))
ko, st_, _ = new["lookup_kickoff"](*args, "token")
def last(pid):
    r = next(r for r in new["list_predictions"]() if r[0] == pid)
    return C(r[5], r[4], r[15], r[16], r[17])
check("save before kickoff: prospective", last(new["save_prediction"](*args, o, ko, st_)) == "prospective")
check("finished status: retrospective", last(new["save_prediction"](*args[:3], date(2099, 1, 2), o, ko, "FINISHED")) == "retrospective")
check("lookup failed: unverified", last(new["save_prediction"](*args[:3], date(2099, 1, 3), o)) == "unverified")
new["evaluate_predictions"]([M(D, T[1], T[2], 2, 0)])
new["evaluate_predictions"]([M(D, T[1], T[2], 5, 5)])
r = next(r for r in new["list_predictions"]() if r[0] == saved[0])
check("refresh adds kickoff, keeps recorded result", r[16] == f"{D}T15:00:00Z" and r[10:12] == (2, 0))

rows = lambda: new["list_predictions"]()
save = new["save_prediction"]
a5 = ("Premier League", "TeamA FC", "TeamB FC", date(2099, 2, 1))
first = save(*a5, o, fixture_id=77)
kept = next(r for r in rows() if r[0] == first); n = len(rows())
check("identical re-save blocked, even if confirmed", save(*a5, o) is None and save(*a5, o, allow_revision=True) is None and len(rows()) == n)
o2 = dict(o, home_prob=o["home_prob"] + .01, away_prob=o["away_prob"] - .01)
check("changed forecast needs confirmation", save(*a5, o2) is None and len(rows()) == n)
check("different spelling, same fixture ID blocked", save(a5[0], "A", "B", a5[3], o, fixture_id=77) is None)
second = save(*a5, o2, allow_revision=True)
check("revision added, original untouched", second and len(rows()) == n + 1 and kept in rows())
g = new["tracker_groups"]([r for r in rows() if r[4] == "2099-02-01"])["unverified"]
check("fixture counted once, first record used", g["saved"] == 1 and g["extra_ids"] == [second])
