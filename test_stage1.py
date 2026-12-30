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
check("V3.4 database rows unchanged", new["list_predictions"]()[0][:-1] == before)
open("b.db","wb").write(new["db_backup_bytes"]())
check("backup holds the record", sqlite3.connect("b.db").execute("select count(*) from predictions").fetchone()[0] == 1)
pens["score"]["regularTime"] = {"home":1,"away":1}
new["evaluate_predictions"]([pens])
check("tracker stores 90-minute result", new["list_predictions"]()[0][10:12] == (1, 1))
