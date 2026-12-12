import json, copy, pathlib
from jsonschema import Draft202012Validator, FormatChecker
p=pathlib.Path(__file__).resolve().parent; base=json.loads((p/'rev5_contracts.extracted.json').read_text()); d=copy.deepcopy(base['$defs'])
S={'type':'string','minLength':1,'maxLength':256}; L={'type':'string','minLength':1,'maxLength':8192}; B={'type':'boolean'}; ID= S; REF={'$ref':'#/$defs/Ref'}; ANC={'$ref':'#/$defs/Anchor'}; DATE={'type':'string','format':'date-time'}; DIG={'type':'string','pattern':'^[0-9a-f]{64}$'}; VIEW={'enum':['evidence','atom','knowledge','wiki']}
def arr(x,lo=0,hi=100):return {'type':'array','items':x,'minItems':lo,'maxItems':hi}
def num(lo,hi):return {'type':'integer','minimum':lo,'maximum':hi}
def obj(props,req=None):return {'type':'object','properties':props,'required':list(props) if req is None else req,'additionalProperties':False}
def refkind(kind):return {'allOf':[REF,{'properties':{'kind':{'const':kind}}}]}
ops={}
def add(name,props,req,example,mutation,output,notes='',oneOf=None):
    title=''.join(x.title() for x in name.split('_'))+'PayloadCandidate'; schema=obj(props,req)
    if oneOf:schema['oneOf']=oneOf
    d[title]=schema; ops[name]={'schema':title,'example':example,'mutation':mutation,'output_fields_pending_exact_schema':output,'notes':notes}
r={'namespace':'fixture','kind':'source_version','id':'S1','revision':1}; kw={**r,'kind':'wiki'}; k={**r,'kind':'knowledge'}; a={'source':r,'start_byte':0,'end_byte':3,'quote_hash':'0'*64,'parser_fp':'1'*64}
add('capture',{'root_id':ID,'relative_path':L,'content_utf8':{'type':'string','maxLength':1048576},'origin_key':ID},[],{'root_id':'fixture','relative_path':'a.md'},True,['source_ref','job_id'],'Two mutually exclusive capture forms; exact handle/content naming proposed; enforce UTF-8 byte and total envelope limit separately.',[{'required':['root_id','relative_path'],'not':{'anyOf':[{'required':['content_utf8']},{'required':['origin_key']}]}},{'required':['content_utf8','origin_key'],'not':{'anyOf':[{'required':['root_id']},{'required':['relative_path']}]}}])
add('compile',{'source_version_refs':arr(refkind('source_version'),1),'profile_id':ID},None,{'source_version_refs':[r],'profile_id':'fake'},True,['job_id'])
add('proposal_read',{'proposal_id':ID},None,{'proposal_id':'P1'},False,['digest','base_rev','operations','evidence','review_status'])
add('approve',{'proposal_id':ID,'digest':DIG,'decision':{'enum':['APPROVE','REJECT']},'expiry':DATE},None,{'proposal_id':'P1','digest':'a'*64,'decision':'APPROVE','expiry':'2026-12-13T00:00:00Z'},True,['approval_ref','job_id'],'Trusted reviewer is service-derived; no MCP exposure.')
search=copy.deepcopy(d['SearchRequest']['properties']['payload']); search['properties']['cursor']=S; add('search',search['properties'],search['required'],{'query':'0012','views':['knowledge'],'mode':'hybrid','strict':True,'top_k':20},False,['hits','coverage','next_cursor'],'Proposed cursor addition; baseline SearchRequest unchanged.')
add('read',{'ref':{'allOf':[REF,{'properties':{'kind':{'enum':['knowledge','wiki','atom','span','chunk','source_version']}}}]}},None,{'ref':k},False,['text','ir','anchors'],'Readable kinds require confirmation; all reads authorized.')
add('trace',{'ref':REF,'direction':{'enum':['ancestors','descendants','both']},'edge_types':arr(S,1,32),'max_depth':num(1,32),'max_nodes':num(1,200),'cursor':S},['ref','direction','edge_types','max_depth','max_nodes'],{'ref':k,'direction':'ancestors','edge_types':['lineage'],'max_depth':3,'max_nodes':200},False,['refs','edges','next_cursor'],'Direction names/limits proposed; edge vocabulary open.')
add('context',{'query':L,'max_tokens':num(1,100000),'views':arr(VIEW,1,4),'strict':B},None,{'query':'rule','max_tokens':2000,'views':['knowledge'],'strict':True},False,['groups','token_count','estimated','omissions','coverage'],'Budget is additionally constrained by envelope/profile.')
add('patch',{'base_ref':refkind('wiki'),'section_id':ID,'changes':arr(obj({'field':S,'value':{'type':['string','boolean','integer','null','array','object']}}),1),'reason':L},None,{'base_ref':kw,'section_id':'S1','changes':[{'field':'title','value':'New'}],'reason':'rename'},True,['proposal_id','job_id'],'Field allowlist and exact typed patch discriminators OPEN; schema cannot authorize canonical edits.')
add('correct',{'target_ref':REF,'reason':L,'supporting_anchors':arr(ANC),'refuting_anchors':arr(ANC)},None,{'target_ref':k,'reason':'clarification','supporting_anchors':[a],'refuting_anchors':[]},True,['proposal_id','job_id'])
for op in ['revoke','purge']:
    add(op,{'target_ref':REF,'permit_ref':ID,'reason':L},None,{'target_ref':r,'permit_ref':'permit-1','reason':'owner authorized'},True,['receipt','job_id'],'Permit proof verified at authority; hold and policy checks required; no MCP exposure.')
for op in ['status','cancel']:
    add(op,{'job_id':ID},None,{'job_id':'J1'},op=='cancel',['stage_receipts','counts','state'],'Cancel precommit only; current fence required at sink.' if op=='cancel' else 'Read scope enforced.')
add('audit',{'mode':{'enum':['structural','semantic']},'full':B},None,{'mode':'structural','full':False},True,['job_id','report_ref','report'],'Scope and budget in trusted envelope; no approval from audit findings.')
for op in ['backup','restore','relocate']:
    props={'destination_id':ID}; req=['destination_id']; ex={'destination_id':'registered-local-destination'}
    if op=='restore':props['backup_ref']=ID; req.append('backup_ref'); ex['backup_ref']='B1'
    add(op,props,req,ex,True,['receipt','job_id'],'Registered local destination only; exact backup ref/receipt and activation contract OPEN.')
for op in ['capabilities','doctor']:
    add(op,{'profile_id':ID},[],{},False,['registry','dependency_status'],'Scope in envelope; no network probe by default.')
# Request shape candidate: keep original SearchRequest and all 13 definitions unmodified.
for op,meta in ops.items():
    title=meta['schema'].removesuffix('PayloadCandidate')+'RequestCandidate'; schema=copy.deepcopy(d['SearchRequest']); schema['properties']['payload']={'$ref':'#/$defs/'+meta['schema']};
    if meta['mutation']:
        schema['properties']['idempotency_key']=ID; schema['required'].append('idempotency_key')
    meta['request_schema']=title; d[title]=schema
schema={'$schema':base['$schema'],'$id':'urn:cks:review:operation-dto-candidate:1.0','$comment':'Proposed shapes only. Not G0 approved. No product TDD authorized by these schemas. Original 13 definitions unchanged.',' $invalid_dummy':None,'$defs':d};schema.pop(' $invalid_dummy')
assert all(d[k]==v for k,v in base['$defs'].items()); Draft202012Validator.check_schema(schema)
vectors=[]
for op,m in ops.items():
    val=copy.deepcopy(json.loads((p/'rev5_vectors.extracted.json').read_text())['positive']['SearchRequest']); val['payload']=m['example'];
    if m['mutation']:val['idempotency_key']='idem-1'
    checker=Draft202012Validator({**schema,'$ref':'#/$defs/'+m['request_schema']},format_checker=FormatChecker()); assert checker.is_valid(val),(op,list(checker.iter_errors(val))); bad=copy.deepcopy(val);bad['payload']['untrusted_actor']='root'; assert not checker.is_valid(bad); missing=copy.deepcopy(val); missing.pop('idempotency_key' if m['mutation'] else 'request_id'); assert not checker.is_valid(missing)
    vectors.append({'operation':op,'valid_request':val,'positive':'PASS','unknown_payload_field_rejected':'PASS','missing_required_field_rejected':'PASS'})
for name,data in [('operation_dto.candidate.json',schema),('operation_review.candidate.json',{'status':'CANDIDATE_NOT_FROZEN','operations':ops,'shape_vectors':vectors,'known_open':['Per-operation result schemas and status-specific failure envelopes','Patch field allowlist and precise typed discriminator','Canonical edge type vocabulary and reference kind coverage','Cursor and warning/error normalization','Complete trusted-principal and business validation','Independent review and owner acceptance']})]: (p/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
print('Operation request drafts:',len(ops),'positive/negative shape checks:',len(vectors)*3,'PASS; result DTOs NOT_FROZEN')
