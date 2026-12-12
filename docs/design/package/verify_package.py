"""Static plan verification only; no approval, runtime, security, or product tests."""
from pathlib import Path
import re, json, hashlib, itertools, subprocess, sys
P=Path(__file__).resolve().parent
BASE='8cb35026f92fbfb0d6e91e4805426222ac1030cf8d4a7ae5ee36bd2f4d1fe75d'
plan=(P/'Cognia_Execution_Plan.md').read_text()
checks=[]
def check(name, ok, evidence):
    checks.append({'check':name,'status':'PASS' if ok else 'FAIL','evidence':evidence})
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
check('Rev.5 immutable identity',sha(P/'CKS_Pre_TDD_Design_Rev5.md')==BASE,BASE)
for script in ['audit_spec.py','draft_operation_dtos.py']:
    r=subprocess.run([sys.executable,str(P/script)],cwd=P,capture_output=True,text=True)
    check(script,r.returncode==0,r.stdout.strip()+'\n'+r.stderr.strip())
rows={}; section=plan.split('| Task ID |',1)[1].split('\n\n',1)[0]
for line in section.splitlines()[2:]:
    if not line.startswith('| '):continue
    a,t,l,p,d,span,e=[x.strip() for x in line.strip('|').split('|')]
    start,end=map(int,span.split('–'))
    assert a not in rows,a
    rows[a]={'label':t,'lane':l,'pred':p.split(','),'duration':int(d),'start':start,'end':end}
external={'Q0','W0-A'}
edges=[(p,i) for i,r in rows.items() for p in r['pred']]
check('Schedule node inventory',len(rows)==25 and all(r['duration']==r['end']-r['start'] and r['start']>=0 for r in rows.values()),len(rows))
check('Predecessor resolution and order',all((a in external or a in rows and rows[a]['end']<=rows[b]['start']) for a,b in edges),{'edges':len(edges),'external_assumed_not_approved':sorted(external)})
visited=set(external); remaining=set(rows)
while remaining:
    ready={i for i in remaining if set(rows[i]['pred'])<=visited}
    if not ready:break
    remaining-=ready;visited|=ready
check('Acyclic schedule',not remaining,sorted(remaining))
conflicts=[]
for a,b in itertools.combinations(rows,2):
    x,y=rows[a],rows[b]
    if x['lane']==y['lane'] and x['lane'] in 'ABCD' and max(x['start'],y['start'])<min(x['end'],y['end']):conflicts.append([a,b])
check('Lane capacity',not conflicts,conflicts)
check('Internal checkpoint order',rows['Q1']['end']<=2<rows['Q3a']['end'] and rows['Q2b']['end']<=4<rows['Q3b']['end'] and rows['QW2']['end']<=rows['PROFILE']['end'] and rows['W6-fake']['start']<=6<=rows['W6-fake']['end'] and 6<=rows['W3-A-real']['start'],{'checkpoint_count':4,'implementation_evidence':'NOT_RUN'})
check('Milestone schedule', [rows[i]['end'] for i in ('QW1','QW2','W3-A-real','W4-A','W5-B-real','QUAL')]==[3,5,7,13,16,21],{i:rows[i]['end'] for i in ('QW1','QW2','W3-A-real','W4-A','W5-B-real','QUAL')})
check('All UI oracles preserved and expanded',sorted(re.findall(r'^\| (UI\d\d) \|',plan,re.M))==[f'UI{i:02}' for i in range(1,25)],24)
seeds=['Qwen/Qwen4-35B-A3B','unsloth/Qwen4-35B-A3B-GGUF','ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF','google/physical-engineerings-last-exam']
check('Owner discovery seeds',all(s in plan for s in seeds),seeds)
check('Gate and scope disclaimers',all(s in plan for s in ['G0 OPEN','NOT_RUN','No canonical writes from lab','No main merge','Q0 and product G0 remain distinct']), 'presence only, not runtime enforcement')
result={'scope':'static verification only','checks':checks,'schedule':rows,'g0':'OPEN','q0':'OPEN','product_tdd':'NOT_RUN','real_models':'NOT_RUN','independent_review':'NOT_RUN'}
(P/'package_audit.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
for c in checks:print(c['status'],c['check'])
print('SUMMARY',sum(c['status']=='PASS' for c in checks),'/',len(checks))
if any(c['status']=='FAIL' for c in checks):raise SystemExit(1)
