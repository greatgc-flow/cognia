"""Document audit only. No product TDD, real model, or external data."""
import copy, hashlib, json, pathlib, platform, re, sqlite3, sys, tempfile
from importlib.metadata import version
from jsonschema import Draft202012Validator, FormatChecker
ROOT=pathlib.Path(__file__).parent
source=ROOT/'CKS_Pre_TDD_Design_Rev5.md'
raw=source.read_bytes(); text=raw.decode('utf-8')
sha=lambda b: hashlib.sha256(b).hexdigest()
section=lambda a,b: text.split(f'\n## {a}.',1)[1].split(f'\n## {b}.',1)[0]
base,positive,negative=map(json.loads,re.findall(r'```json\n(.*?)\n```',section(24,25),re.S))
results=[]
def record(name, passed, evidence):
    results.append({'check':name,'status':'PASS' if passed else 'FAIL','evidence':evidence})
def ids(s,prefix): return re.findall(r'^\| ('+prefix+r'\d{2}) \|',s,re.M)
def inventory(s,prefix,n,label):
    got=ids(s,prefix); expected=[f'{prefix}{i:02}' for i in range(1,n+1)]
    record(label,sorted(got)==expected,{'count':len(got),'distinct':len(set(got)),'missing':sorted(set(expected)-set(got))})
pre=text.split('\n## 20.',1)[0]
inventory(section(3,4),'R',43,'Baseline R rows')
inventory(pre,'AT',43,'Baseline AT rows')
inventory(pre,'X',38,'Baseline X rows')
inventory(section(20,21),'R',43,'MVP scope rows')
end=text.split('\n## 27.',1)[1]
inventory(end,'AT',43,'AT disposition rows')
inventory(end,'X',38,'X disposition rows')
inv=re.findall(r'^- \*\*(I\d{2})\b',pre,re.M)
record('Invariant inventory', sorted(inv)==[f'I{i:02}' for i in range(1,23)],{'count':len(inv)})
group_lines=[l for l in section(15,16).splitlines() if re.match(r'^\| G\d{2} ',l)]
groups=re.findall(r'^\| (G\d{2}) ', '\n'.join(group_lines),re.M)
components=re.findall(r'\bC\d{2}\b','\n'.join(group_lines))
record('Group inventory',sorted(groups)==[f'G{i:02}' for i in range(1,11)],{'count':len(groups)})
record('Component inventory',sorted(components)==[f'C{i:02}' for i in range(1,58)],{'count':len(components),'distinct':len(set(components))})
fixture_rows=[l for l in section(24,25).splitlines() if re.match(r'^\| MFX\d{2} \|',l)]
fixture_ids=ids('\n'.join(fixture_rows),'MFX')
record('Starter fixture inventory',sorted(fixture_ids)==[f'MFX{i:02}' for i in range(1,41)],{'count':len(fixture_ids)})
refs=set(re.findall(r'\b(?:AT|X)\d{2}\b','\n'.join(fixture_rows)))
known=set(ids(pre,'AT')+ids(pre,'X'))
record('Starter references resolve',refs<=known,{'references':len(refs),'unknown':sorted(refs-known),'original_cases_without_starter_reference':sorted(known-refs)})
record('Original decision inventory',sorted(ids(section(14,15),'O'))==[f'O{i:02}' for i in range(1,18)],{'count':len(ids(section(14,15),'O'))})
record('All disposition rows remain NOT_RUN',all(l.endswith('| NOT_RUN |') for l in end.splitlines() if re.match(r'^\| (AT|X)\d{2} ',l)), 'Product status unmodified')
Draft202012Validator.check_schema(base)
record('Schema meta-validation', True,{'definitions':len(base['$defs'])})
def validator(name,schema=base):
    doc=copy.deepcopy(schema); doc['$ref']='#/$defs/'+name
    return Draft202012Validator(doc, format_checker=FormatChecker())
valid={k:validator(k).is_valid(v) for k,v in positive.items()}
invalid=[]
for vec in negative:
    k=vec['definition']; value=copy.deepcopy(positive[k]); value[vec['replace']]=vec['value']
    invalid.append({'definition':k,'field':vec['replace'],'rejected':not validator(k).is_valid(value)})
record('Positive shape vectors',len(valid)==13 and all(valid.values()),valid)
record('Negative shape vectors',len(invalid)==13 and all(x['rejected'] for x in invalid),invalid)
example='가A\r\n'.encode(); anchor=positive['Anchor']; rejected=False
try: example[:2].decode('utf-8')
except UnicodeDecodeError: rejected=True
record('MFX02 byte anchor design vector', example.hex()=='eab080410d0a' and example[:3].decode()=='가' and sha(example[:3])==anchor['quote_hash'] and rejected,{'hex':example.hex(),'quote_hash':sha(example[:3]),'invalid_boundary_rejected':rejected})
record('Fence parity',sum(l.startswith('```') for l in text.splitlines())%2==0,'Markdown fence parity only')
# A bounded, synthetic infrastructure probe; not a product check.
with tempfile.TemporaryDirectory() as tmp:
    con=sqlite3.connect(pathlib.Path(tmp)/'probe.sqlite'); wal=con.execute('PRAGMA journal_mode=WAL').fetchone()[0]; con.execute('PRAGMA foreign_keys=ON'); fk=con.execute('PRAGMA foreign_keys').fetchone()[0]
    con.execute('CREATE VIRTUAL TABLE probe USING fts5(content, tokenize="unicode61")'); con.execute('INSERT INTO probe VALUES (?)',('승인 필요',)); con.commit(); hits=con.execute('SELECT count(*) FROM probe WHERE probe MATCH ?',('승인',)).fetchone()[0]; con.close()
record('Container-only SQLite infrastructure probe',wal=='wal' and fk==1 and hits==1,{'wal':wal,'foreign_keys':fk,'korean_exact_token_hits':hits,'not_target_os_qualification':True})
# Serialize faithful, extracted snapshots; original document is canonical.
def write(name,obj): (ROOT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
write('rev5_contracts.extracted.json',base)
write('rev5_vectors.extracted.json',{'source_sha256':sha(raw),'positive':positive,'negative':negative,'starter_rows':[{'id':i,'verbatim_row':row,'row_sha256':sha(row.encode())} for i,row in zip(fixture_ids,fixture_rows)],'status':'CANDIDATE_NOT_APPROVED','gold_dataset':'NOT_RUN'})
report={'source_sha256':sha(raw),'source_bytes':len(raw),'source_lines':len(text.splitlines()),'python':sys.version,'sqlite':sqlite3.sqlite_version,'jsonschema':version('jsonschema'),'platform':platform.platform(),'results':results,'not_run':['Rev4 byte-equivalence against separate original','independent review','target Windows/CPython 3.12 qualification','complete DTO freeze','460-case gold benchmark','G1–G4','product TDD','real models','runtime security and performance','four independent worker lanes','Git push'],'g0':'OPEN'}
write('audit_results.json',report)
for r in results: print(r['status'],r['check'])
print('SUMMARY',sum(r['status']=='PASS' for r in results),'/',len(results),'SHA256',sha(raw))
if any(r['status']=='FAIL' for r in results): raise SystemExit(1)
