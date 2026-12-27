"""Shared, read-only input discovery and evidence output helpers."""
from pathlib import Path
import argparse, csv, gzip, json, math, sys, time
from datetime import datetime, timezone

VERSION = '1.0.0'

def parser(description):
    p = argparse.ArgumentParser(description=description)
    p.add_argument('--project-root', type=Path, default=Path('.'), help='Folder proyek, bukan src.')
    p.add_argument('--app', choices=['http','tls','all'], required=True)
    p.add_argument('--outputs-dir', type=Path, help='Folder yang langsung berisi phase1..phase12; untuk --app all gunakan path dengan {app}.')
    p.add_argument('--out-dir', type=Path, default=Path('audit_results'))
    return p

def apps(a): return ['http','tls'] if a.app == 'all' else [a.app]

def output(a, app, kind):
    p=a.out_dir.resolve()/app/kind; p.mkdir(parents=True, exist_ok=True); return p

def outputs(a, app):
    if a.outputs_dir:
        if a.app == 'all' and '{app}' not in str(a.outputs_dir):
            raise ValueError('--outputs-dir untuk all harus berisi {app}; hindari membaca HTTP sebagai TLS.')
        p=Path(str(a.outputs_dir).replace('{app}',app)).resolve()
        if not p.is_dir(): raise FileNotFoundError(p)
        return p
    root=a.project_root.resolve()
    candidates=[root/'work_test'/'apps'/app/'outputs', root/'work'/'apps'/app/'outputs',root/'work'/'current_app'/app/'outputs'/app,root/'outputs_test'/app,root/'outputs'/app]
    valid=[p for p in candidates if any((p/f'phase{i}').is_dir() for i in (3,5,8,10,12))]
    if len(valid)!=1: raise ValueError(f'Butuh --outputs-dir: ditemukan {len(valid)} folder output untuk {app}: {valid}')
    return valid[0]

def artifact(base, phase, app, *names, required=False):
    folder=base/f'phase{phase}'
    for name in names:
        for n in [name, f'phase{phase}_{app}_{name}']:
            p=folder/n
            if p.is_file(): return p
    if required: raise FileNotFoundError(f'{folder}: salah satu {names}')
    return None

def read_json(p):
    if not p: return None
    with Path(p).open(encoding='utf-8-sig') as f: return json.load(f)

def clean(v):
    if isinstance(v,dict): return {str(k):clean(x) for k,x in v.items()}
    if isinstance(v,(list,tuple)): return [clean(x) for x in v]
    if isinstance(v,float) and not math.isfinite(v): return None
    if hasattr(v,'item'): return clean(v.item())
    if isinstance(v,Path): return str(v)
    return v

def write_json(p,v):
    p=Path(p); p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+'.tmp')
    tmp.write_text(json.dumps(clean(v),ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8'); tmp.replace(p)

def write_csv(p,rows,columns=None):
    rows=list(rows); columns=columns or list(dict.fromkeys(k for r in rows for k in r))
    with Path(p).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=columns or ['status']); w.writeheader()
        for row in rows: w.writerow({k:json.dumps(clean(v),ensure_ascii=False) if isinstance(v,(dict,list,tuple)) else clean(v) for k,v in row.items()})

def meta(a,app): return {'audit_version':VERSION,'generated_at':datetime.now(timezone.utc).isoformat(),'app':app,'project_root':str(a.project_root.resolve())}

def evidence(p):
    if not p: return None
    st=Path(p).stat(); return {'path':str(Path(p).resolve()),'size_bytes':st.st_size,'mtime_ns':st.st_mtime_ns}

def text_open(p,mode='rt'):
    return gzip.open(p,mode,encoding='utf-8-sig',newline='') if str(p).lower().endswith('.gz') else Path(p).open(mode,encoding='utf-8-sig',newline='')

def jsonl(p):
    with text_open(p) as f:
        for i,line in enumerate(f,1):
            if not line.strip(): continue
            try: row=json.loads(line)
            except Exception as exc: raise ValueError(f'{p}:{i}: JSON tidak valid') from exc
            if not isinstance(row,dict): raise ValueError(f'{p}:{i}: bukan object')
            yield row

def feature_list(data, keys):
    if data is None: return None
    if isinstance(data,list): return [str(x) for x in data if isinstance(x,str)]
    if isinstance(data,dict):
        for k in keys:
            v=data.get(k)
            if isinstance(v,list): return [str(x) for x in v if isinstance(x,str)]
    raise ValueError(f'Format daftar fitur tidak dikenal; keys yang diharapkan: {keys}')

def schema(data):
    if data is None: return None
    cols=data.get('columns') if isinstance(data,dict) else data
    if not isinstance(cols,list): raise ValueError('Schema harus memiliki columns berupa list')
    return {c['name']:c for c in cols if isinstance(c,dict) and 'name' in c}

def plot_bars(path,labels,values,title,xlabel='Jumlah',signed=False):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(11,max(4,len(labels)*.34)))
    if labels:
        ax.barh(labels,values,color=['#e06b52' if v<0 else '#267f99' for v in values]); ax.invert_yaxis()
    else: ax.text(.5,.5,'Tidak ada nilai yang dapat dihitung',transform=ax.transAxes,ha='center')
    if signed: ax.set_xlim(-1,1); ax.axvline(0,color='gray',lw=.8)
    ax.set_title(title); ax.set_xlabel(xlabel); ax.grid(axis='x',alpha=.2)
    fig.tight_layout(); fig.savefig(path,dpi=180); plt.close(fig)

def run(main):
    try: main()
    except (ValueError,FileNotFoundError) as e: print(f'ERROR: {e}',file=sys.stderr); sys.exit(2)
