"""Full JSONL profiling with disk-backed exact value counts and atomic checkpoints."""
from audit_common import *
from collections import Counter
import sqlite3

# Object paths are listed as containers; arrays are atomic values. Dict children
# use JSON Pointer escaping, so field names containing dots remain unambiguous.
def flatten(obj,prefix='',array_mode='objects'):
    for key,v in obj.items():
        k=prefix+'/'+str(key).replace('~','~0').replace('/','~1')
        yield k,v
        if isinstance(v,dict): yield from flatten(v,k,array_mode)
        elif isinstance(v,list) and array_mode=='objects':
            # Preserve the atomic array profile and also expose nested object
            # fields at their exact JSON Pointer index. Scalar elements remain
            # represented by the parent array, avoiding one path per byte/string.
            for index,item in enumerate(v):
                if isinstance(item,dict):
                    yield from flatten(item,k+'/'+str(index),array_mode)

def typ(v):
    if v is None: return 'null'
    if isinstance(v,bool): return 'boolean'
    if isinstance(v,int): return 'integer'
    if isinstance(v,float): return 'number'
    if isinstance(v,str): return 'string'
    if isinstance(v,list): return 'array'
    if isinstance(v,dict): return 'object'
    return type(v).__name__

def input_files(a,app):
    if a.input:
        if a.app=='all' and '{app}' not in str(a.input): raise ValueError('--input untuk all harus berisi {app}')
        p=Path(str(a.input).replace('{app}',app)).resolve()
    else:
        root=a.project_root.resolve()
        cs=[root/'data'/app,root/'data'/'eve_json'/f'eve_{app}.jsonl',root/'data'/'eve_json'/f'eve_{app}.jsonl.gz']
        valid=[x for x in cs if x.exists()]
        if len(valid)!=1: raise ValueError(f'Butuh --input: ditemukan {len(valid)} input untuk {app}: {valid}')
        p=valid[0]
    fs=sorted(x for x in p.rglob('*') if x.is_file() and (x.name.endswith('.jsonl') or x.name.endswith('.jsonl.gz'))) if p.is_dir() else [p]
    if not fs or any(not x.is_file() for x in fs): raise FileNotFoundError(f'Input JSONL tidak ditemukan: {p}')
    return fs

def audit(a,app):
    fs=input_files(a,app); out=output(a,app,'01_profile'); db=out/'profile_checkpoint.sqlite'
    if db.exists() and not a.resume: raise ValueError(f'{db} sudah ada. Pakai --resume atau folder output baru.')
    con=sqlite3.connect(db); con.execute('PRAGMA journal_mode=WAL'); con.execute('PRAGMA synchronous=FULL')
    con.execute('CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, value TEXT)')
    con.execute('CREATE TABLE IF NOT EXISTS vals (field TEXT, type TEXT, value TEXT, n INTEGER, PRIMARY KEY(field,type,value)) WITHOUT ROWID')
    signature=[evidence(p) for p in fs]
    old=con.execute('SELECT value FROM state WHERE id=1').fetchone()
    st=json.loads(old[0]) if old else {'inputs':signature,'array_mode':a.array_mode,'file_index':0,'offset':0,'valid':0,'lines':0,'malformed':0,'blank':0,'non_object':0,'fields':{},'done':False,'malformed_examples':[]}
    if st['inputs']!=signature: raise ValueError('Input berubah sejak checkpoint. Gunakan out-dir baru.')
    if st.get('array_mode')!=a.array_mode: raise ValueError('array-mode berbeda dari checkpoint; pakai mode semula atau out-dir baru.')
    pending=Counter(); processed=0; last=time.monotonic()
    def flush():
        with con:
            con.executemany('INSERT INTO vals VALUES (?,?,?,?) ON CONFLICT(field,type,value) DO UPDATE SET n=n+excluded.n',[(k,t,v,n) for (k,t,v),n in pending.items()])
            con.execute('INSERT OR REPLACE INTO state VALUES (1,?)',(json.dumps(st,ensure_ascii=False),))
        pending.clear()
    stop=False
    try:
        for fi in range(st['file_index'],len(fs)):
            p=fs[fi]; f=gzip.open(p,'rb') if p.name.endswith('.gz') else p.open('rb')
            with f:
                f.seek(st['offset'] if fi==st['file_index'] else 0); st['file_index']=fi
                while True:
                    if a.max_rows and processed>=a.max_rows: stop=True; break
                    raw=f.readline()
                    if not raw: break
                    st['lines']+=1; processed+=1; st['offset']=f.tell()
                    try:
                        if not raw.strip(): st['blank']+=1; continue
                        obj=json.loads(raw.decode('utf-8-sig'))
                        if not isinstance(obj,dict): st['non_object']+=1; continue
                        st['valid']+=1
                        for field,v in flatten(obj,array_mode=a.array_mode):
                            d=st['fields'].setdefault(field,{'present':0,'null':0,'empty_string':0,'types':{},'numeric_n':0,'numeric_mean':0.,'numeric_m2':0.,'numeric_min':None,'numeric_max':None})
                            t=typ(v); d['present']+=1; d['types'][t]=d['types'].get(t,0)+1
                            if v is None: d['null']+=1; continue
                            if isinstance(v,str) and not v: d['empty_string']+=1
                            # Object top values deliberately omitted: each child is
                            # profiled; storing whole events multiplies disk use.
                            if t!='object': pending[(field,t,json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(',',':')))]+=1
                            if t in ('integer','number') and math.isfinite(v):
                                n=d['numeric_n']+1; delta=v-d['numeric_mean']; d['numeric_mean']+=delta/n
                                d['numeric_m2']+=delta*(v-d['numeric_mean']); d['numeric_n']=n
                                d['numeric_min']=v if d['numeric_min'] is None else min(v,d['numeric_min'])
                                d['numeric_max']=v if d['numeric_max'] is None else max(v,d['numeric_max'])
                    except (UnicodeDecodeError,json.JSONDecodeError):
                        st['malformed']+=1
                        if len(st['malformed_examples'])<10: st['malformed_examples'].append({'file':str(p),'line_global':st['lines'],'offset_after':st['offset']})
                    finally:
                        if processed%a.checkpoint_rows==0:
                            flush()
                            if time.monotonic()-last>=2:
                                print(f'[{app}] valid={st["valid"]:,}; file={fi+1}/{len(fs)}; offset={st["offset"]:,}',flush=True); last=time.monotonic()
                if stop: break
                st['file_index']=fi+1; st['offset']=0; flush()
        if not stop: st['done']=True
        flush()
    except KeyboardInterrupt:
        flush(); print('Checkpoint tersimpan. Jalankan kembali dengan --resume.'); stop=True
    report=[]; tops=[]; details={}
    for field,d in sorted(st['fields'].items()):
        n_unique=con.execute('SELECT COUNT(*) FROM vals WHERE field=?',(field,)).fetchone()[0]
        top=con.execute('SELECT type,value,n FROM vals WHERE field=? ORDER BY n DESC,type,value LIMIT ?',(field,a.top_k)).fetchall()
        samples=con.execute('SELECT type,value FROM vals WHERE field=? ORDER BY type,value LIMIT ?',(field,min(a.top_k,5))).fetchall()
        row={'field':field,'valid_records':st['valid'],'present':d['present'],'missing':st['valid']-d['present'],'null':d['null'],'non_null':d['present']-d['null'],'empty_string':d['empty_string'],'presence_pct':100*d['present']/st['valid'] if st['valid'] else 0,'types':d['types'],'unique_non_null':None if set(d['types'])=={'object'} else n_unique,'numeric_n':d['numeric_n'],'numeric_min':d['numeric_min'],'numeric_max':d['numeric_max'],'numeric_mean':d['numeric_mean'] if d['numeric_n'] else None,'numeric_std_sample':math.sqrt(max(0,d['numeric_m2'])/(d['numeric_n']-1)) if d['numeric_n']>1 else None}
        report.append(row); top_values=[]
        for rank,(t,v,n) in enumerate(top,1):
            display=v[:a.display_chars]; tr={'field':field,'rank':rank,'type':t,'value_json':display,'display_truncated':len(v)>a.display_chars,'count':n,'pct_of_valid_records':100*n/st['valid'] if st['valid'] else 0}; tops.append(tr); top_values.append(tr)
        details[field]={**row,'top_values':top_values,'sample_values_json':[v[:a.display_chars] for t,v in samples]}
    result={**meta(a,app),'status':'complete' if st['done'] else 'partial','inputs':signature,'counts':{k:st[k] for k in ('valid','lines','malformed','blank','non_object')},'fields_count':len(details),'malformed_examples':st['malformed_examples'],'method':{'presence_unit':'record','field_notation':'JSON Pointer; nested dictionaries expanded; arrays retained atomically, object children expanded by index when array-mode=objects','array_mode':a.array_mode,'unique_and_top_values':'exact SQLite counts of canonical typed JSON, null excluded; object containers have no value counts','scope':'all input records' if st['done'] else 'processed prefix; resume required','checkpoint':str(db),'numeric_stats':'finite JSON numbers only; booleans excluded; sample standard deviation','display_chars':a.display_chars},'fields':details}
    write_json(out/'raw_profile.json',result); write_csv(out/'feature_profile.csv',report); write_csv(out/'top_values.csv',tops)
    (out/'field_list.txt').write_text('\n'.join(details)+'\n',encoding='utf-8'); con.close()
    print(f'[{app}] {result["status"]}: {len(details)} fields -> {out}')

def main():
    p=parser('Profiling seluruh raw field HTTP/TLS, streaming dan resumable.')
    p.add_argument('--input',type=Path,help='JSONL/JSONL.GZ atau folder rekursif; untuk all gunakan {app}.')
    p.add_argument('--top-k',type=int,default=20); p.add_argument('--checkpoint-rows',type=int,default=5000)
    p.add_argument('--max-rows',type=int,default=0,help='Batas baris tambahan per invocation; 0=seluruh input.')
    p.add_argument('--display-chars',type=int,default=500); p.add_argument('--resume',action='store_true')
    p.add_argument('--array-mode',choices=['objects','atomic'],default='objects',help='objects=expand object children by array index; atomic=parent array only.')
    a=p.parse_args()
    if min(a.top_k,a.checkpoint_rows,a.display_chars)<1 or a.max_rows<0: raise ValueError('Parameter jumlah harus positif (max-rows boleh 0).')
    for app in apps(a): audit(a,app)
if __name__=='__main__': run(main)
