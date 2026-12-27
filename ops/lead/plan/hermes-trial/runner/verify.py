import csv,json,pathlib,re,sys
T=pathlib.Path(sys.argv[1]); L=T/'logs'
j=[json.loads(x) for x in (L/'hermes.jsonl').read_text(encoding='utf-8').splitlines()]
def out(r):
    o=json.loads(r['output']); o=o.get('result',o); return json.loads(o) if isinstance(o,str) else o
use=[x for x in j if x['type']=='tool_use']; res=[x for x in j if x['type']=='tool_result']; s,r=out(res[0]),out(res[1]); hit=s['data']['hits'][0]['target']; a=r['data']['anchors'][0]['origin']
ep=[json.loads(x) for x in (L/'endpoint.jsonl').read_text().splitlines()]; acc=[x for x in ep if x['outcome']=='accepted']
con=[x.split() for x in (L/'connections.txt').read_text(encoding='utf-8').splitlines() if re.match(r'\s*(TCP|UDP)',x)]
bad={(c[0],c[1],c[2]) for c in con if not c[1].startswith('127.0.0.1:') or (c[2] not in('0.0.0.0:0','*:*') and not c[2].startswith('127.0.0.1:'))}
c={'jsonl order':[x['type'] for x in j if x['type']!='text']==['system','tool_use','tool_result','tool_use','tool_result','result'],
'two tools':[x['name'] for x in use]==['mcp__cognia__kb_search','mcp__cognia__kb_read'],
'one hit, read at its snapshot':len(s['data']['hits'])==1 and r['snapshot']==s['snapshot'],
'text':r['data']['text']=='rare01\r\n','file and line':(a['relative_path'],a['line_start'])==('f1.md',21),'ref':r['data']['ref']==hit,
'terminal result':j[-1]['exit_code']==0 and all(k in j[-1]['text'] for k in('rare01','f1.md','line 21',hit['id'])),
'endpoint: 3 accepted, rest 404 probes':len(acc)==3 and all(x['outcome'] in('accepted','no such route') for x in ep),
'loopback only (sampled)':not bad,'outbox empty':not any((T/'hermes-home/outbox').iterdir()),
'fixture':len(list((T/'kb').rglob('f*.md')))>=30}
for k,v in c.items(): print('PASS' if v else 'FAIL',k)
print('samples',sum('PIDs' in x for x in (L/'connections.txt').read_text(encoding='utf-8').splitlines()),'request/schema bytes',[(x['request_bytes'],x['schema_bytes']) for x in acc],'turn ms',j[-1].get('duration_ms'),'non-loopback',list(bad)[:5])
print('process names',sorted({r['Name'] for r in csv.DictReader(open(L/'pids.csv',encoding='utf-8-sig'))}))
