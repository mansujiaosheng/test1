import json,sys,time
sys.path.insert(0,'.')
import geo_auto as G
tok=sys.argv[1]; jid=sys.argv[2]
c=G.Client(tok,verbose=False)
for i in range(80):
    st,j=c.call('GET','/api/jobs/'+jid)
    if isinstance(j,dict) and j.get('status') not in ('queued','running'):
        res=j.get('result') or {}
        for pid,b in (res.get('products') or {}).items():
            print(pid, b.get('gate'), b.get('score'))
        print('keys',list(res.keys())[:8])
        break
    time.sleep(3)
else:
    print('still running')
