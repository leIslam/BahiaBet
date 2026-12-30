"""python verify_db.py app.py path/to/copy.db  : migrates a TEMPORARY copy; your file is not modified."""
import ast, sys, os, shutil, sqlite3, tempfile, glob
from datetime import datetime
app, db = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
def dump(path, cols=None):
    c = sqlite3.connect(path); out = {}
    for (t,) in c.execute("select name from sqlite_master where type='table'").fetchall():
        names = (cols or {}).get(t) or [r[1] for r in c.execute(f"pragma table_info({t})")]
        out[t] = (names, sorted(map(repr, c.execute(f"select {','.join(names)} from {t}"))))
    c.close(); return out
os.chdir(tempfile.mkdtemp()); shutil.copy(db, "bahiabet.db")
before = dump("bahiabet.db")
g = dict(sqlite3=sqlite3, os=os, tempfile=tempfile, datetime=datetime, DB="bahiabet.db")
exec(compile(ast.Module([n for n in ast.parse(open(app, encoding="utf-8").read()).body if getattr(n, "name", "") in
     ("connect", "init_db", "db_backup_bytes")], []), app, "exec"), g)
g["init_db"](); g["init_db"]()
cols = {t: v[0] for t, v in before.items()}
baks = glob.glob("*.bak")
ok = dump("bahiabet.db", cols) == before
print("rows per table:", {t: len(v[1]) for t, v in before.items()})
print("PASS" if ok else "FAIL", "every original value unchanged after migration")
if baks:
    good = len(baks) == 1 and dump(baks[0], cols) == before
    print("PASS" if good else "FAIL", "one backup, identical to the original"); ok &= good
else:
    print("NOTE no backup made (already migrated, or database empty)")
sys.exit(0 if ok else 1)
