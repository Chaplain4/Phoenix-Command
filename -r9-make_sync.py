import os, subprocess, zipfile, hashlib, json, sys, shutil
REPO=r"C:UsersArthurPycharmProjectsPhoenixCommand"
BR=os.path.join(os.environ["LOCALAPPDATA"],"PhoenixQA","qa-bridge")
OUT=os.path.join(os.environ["TEMP"],"qa-r9-sync")
if os.path.isdir(OUT): shutil.rmtree(OUT)
os.makedirs(OUT)
RID="chunk2-2026-12-09T08-25-20Z"
def git(*a): return subprocess.run(["git","-C",REPO]+list(a),capture_output=True,text=True,encoding="utf-8").stdout.splitlines()
TOP=(".gitignore","PhoenixCommand.spec","build.bat","main.py","pytest.ini","requirements.txt","phoenix_command/","tests/")
def keep(p): return p.startswith(TOP) and "__pycache__" not in p and not p.endswith(".pyc")
tracked=[p for p in git("ls-files") if keep(p) and os.path.isfile(os.path.join(REPO,p))]
untr=[p for p in git("ls-files","--others","--exclude-standard") if keep(p) and os.path.isfile(os.path.join(REPO,p))]
def zipfiles(name,pairs):
    with zipfile.ZipFile(os.path.join(OUT,name),"w",zipfile.ZIP_DEFLATED) as z:
        for arc,src in pairs: z.write(src,arc)
    return len(pairs)
n={}
n["tracked"]=zipfiles("tracked.zip",[(p,os.path.join(REPO,p)) for p in tracked])
n["untracked"]=zipfiles("untracked.zip",[(p,os.path.join(REPO,p)) for p in untr])
open(os.path.join(OUT,"untracked.txt"),"w",encoding="utf-8",newline="
").write("
".join(untr)+"
")
extra=[]
def walk(base,prefix,skipdirs=("__pycache__",)):
    for d,ds,fs in os.walk(base):
        ds[:]=[x for x in ds if x not in skipdirs]
        for f in fs:
            if f.endswith(".pyc"): continue
            full=os.path.join(d,f); rel=os.path.relpath(full,base).replace("\","/")
            extra.append((prefix+rel,full))
walk(os.path.join(REPO,"agents"),"agents/")
walk(os.path.join(REPO,"tools"),"tools/")
walk(os.path.join(REPO,".cursor","plans"),"plans/")
sp=os.path.join(REPO,".cursor","skills","qa-bridge","SKILL.md")
if os.path.isfile(sp): extra.append(("qa-bridge/SKILL.md",sp))
n["extra"]=zipfiles("extra.zip",extra)
bridge=[]
for d,ds,fs in os.walk(BR):
    ds[:]=[x for x in ds if x!="__pycache__"]
    for f in fs:
        if f.endswith(".pyc"): continue
        full=os.path.join(d,f); bridge.append((os.path.relpath(full,BR).replace("\","/"),full))
n["bridge"]=zipfiles("bridge.zip",bridge)
for ext in ("json","md"):
    shutil.copyfile(os.path.join(BR,"retest","READY-"+RID+"."+ext),os.path.join(OUT,"READY."+ext))
def sha(p): return hashlib.sha256(open(p,"rb").read()).hexdigest()
sums={f:sha(os.path.join(OUT,f)) for f in sorted(os.listdir(OUT)) if f!="sums.json"}
sums["_counts"]=n
sums["_checklist_laptop_sha256"]=sha(os.path.join(REPO,"agents","manual-test-map-combat.md"))
sums["_head"]=git("rev-parse","--short","HEAD")[0]
sums["_stash"]=git("stash","list")[:1]
json.dump(sums,open(os.path.join(OUT,"sums.json"),"w"),indent=1)
print(json.dumps(sums,indent=1))
