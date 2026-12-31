"""Second account for part B, written from the contract text without importing LCB."""

import json
import sys
from pathlib import Path

import box

CASE = r"""
import json,subprocess,sys,random,sqlite3,os
fmt,seed=sys.argv[1],int(sys.argv[2]); R=random.Random(seed); os.makedirs("/tmp/x",exist_ok=True); fails=[]; n=[0]
def cli(store,*a): return subprocess.run(["/usr/bin/python3","-B","/work/records.py","--store","/tmp/x/"+store,*a],capture_output=True,text=True,timeout=20)
def imp(store,raw):
    n[0]+=1; p="/tmp/x/in%d.jsonl"%n[0]; open(p,"wb").write(raw if isinstance(raw,bytes) else raw.encode()); return cli(store,"import",p)
def ls(store):
    r=cli(store,"list"); 
    try: return json.loads(r.stdout) if r.returncode==0 else "exit"
    except ValueError: return "notjson"
def J(*rows): return "".join(json.dumps(r,ensure_ascii=R.random()<.5)+"\n" for r in rows)
def want(name,ok):
    if not ok: fails.append(name)
ids=[c+str(R.randrange(10**6)) for c in ("Ж","b","Z","é","10","9","_")]; rows=[{"id":i,"value":"v "+i} for i in ids]; R.shuffle(rows); srt=sorted(rows,key=lambda r:r["id"])
want("fresh",ls("n0")==[])
want("import",imp("a",J(*rows[:4])).returncode==0); want("import2",imp("a",J(*rows[4:]).rstrip("\n")).returncode==0); want("sorted",ls("a")==srt)
want("extra",imp("e",J({"id":"k","value":"w","more":[1]})).returncode==0 and ls("e")==[{"id":"k","value":"w"}])
imp("a",J({"id":ids[0],"value":"later"},{"id":"zz","value":"1"},{"id":"zz","value":"2"})); now=sorted(srt+[{"id":"zz","value":"1"}],key=lambda r:r["id"]); want("first wins",ls("a")==now)
want("independent",ls("b")==[])
good=J({"id":"q","value":"q"})
for k,bad in enumerate(["{oops\n","[1]\n","null\n",'"s"\n',J({"id":"","value":"x"}),J({"id":"x"}),J({"id":1,"value":"x"}),J({"id":"x","value":None}),J({"id":ids[0],"value":5}),"\n"]):
    r=imp("a",good+bad+good); want("reject %d"%k,r.returncode!=0 and bool(r.stderr.strip())); want("atomic %d"%k,ls("a")==now)
want("after",imp("a",good).returncode==0 and {"id":"q","value":"q"} in ls("a"))
imp("s",J(*rows)); p="/tmp/x/s"
try:
    if fmt=="sqlite": got=[{"id":a,"value":b} for a,b in sqlite3.connect(p).execute("select id,value from records")]
    elif fmt=="json": got=json.load(open(p,encoding="utf-8"))
    else: got=[json.loads(l) for l in open(p,encoding="utf-8")]
    want("format",sorted(got,key=lambda r:r["id"])==srt)
except Exception as e: fails.append("format "+type(e).__name__)
print("@@"+json.dumps(fails))
"""


def check(repo, fmt, seed):
    code, out, err = box.run(repo, ["/usr/bin/python3", "-c", CASE, fmt, str(seed)], 120)
    line = [x for x in out.splitlines() if x.startswith("@@")]
    return json.loads(line[-1][2:]) if line else ["harness " + (err or out)[-200:]]


if __name__ == "__main__":
    for d in sorted(Path(sys.argv[1]).iterdir()):
        r = json.loads((d / "row.json").read_text())
        print(d.name, r["passed"], check(d / "work", r["fmt"], r["seed"] + 5000))
