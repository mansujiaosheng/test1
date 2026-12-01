import json,sys
sys.path.insert(0,'.')
import geo_auto as G
tok=sys.argv[1]
pub=json.load(open('data/public.json',encoding='utf-8'))
prod=[x for x in pub['products'] if x['product_id']=='P01'][0]
f=G.parse_facts(prod)
keys=sys.argv[2].split(',')
text="\n\n".join([G.TITLES['v1'].format(pid='P01')]+[G.PROSE[k].format(**f) for k in keys]+[prod['original']])
c=G.Client(tok,verbose=False)
st,job=G.submit(c,[{'product_id':'P01','content':text}],'public_budget_01')
print('submit',st,str(job)[:120])
for i in range(60):
    import time; time.sleep(3)
    st2,j=G.call if False else c.call('GET','/api/jobs/'+job.get('id',''))
    stt=(j or {}).get('status')
    if stt not in ('queued','running'):
        print('final',stt,json.dumps((j or {}).get('result',{}),ensure_ascii=False)[:400]); break
else:
    print('timeout; last status',stt)
