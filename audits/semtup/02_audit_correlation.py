"""Pearson target correlations before/after policy filtering, same input rows."""
from audit_common import *
from pipeline_feature_policy import is_forbidden_model_feature
import numpy as np
import pandas as pd

class Moments:
    def __init__(self): self.n=0; self.mx=0.; self.my=0.; self.xx=0.; self.yy=0.; self.xy=0.; self.finite=0; self.filled=0
    def add(self,x,y):
        if not len(x): return
        m=len(x); bx=float(x.mean()); by=float(y.mean()); dx=x-bx; dy=y-by
        xx=float(dx@dx); yy=float(dy@dy); xy=float(dx@dy)
        if self.n:
            w=self.n*m/(self.n+m); xx+=(bx-self.mx)**2*w; yy+=(by-self.my)**2*w; xy+=(bx-self.mx)*(by-self.my)*w
        nn=self.n+m; self.mx+=(bx-self.mx)*m/nn; self.my+=(by-self.my)*m/nn
        self.xx+=xx; self.yy+=yy; self.xy+=xy; self.n=nn
    def result(self):
        if not self.finite: return None,'non_numeric_or_all_missing'
        if self.n<2: return None,'insufficient_rows'
        if self.xx<=0: return None,'constant_feature'
        if self.yy<=0: return None,'constant_target'
        return max(-1.,min(1.,self.xy/math.sqrt(self.xx*self.yy))),'ok'

def heatmap(path,df,cols,title):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(max(7,len(cols)*.45),max(6,len(cols)*.4)))
    if len(df) and cols:
        mat=df[cols].corr(); im=ax.imshow(mat,vmin=-1,vmax=1,cmap='RdBu_r')
        ax.set_xticks(range(len(cols)),cols,rotation=90,fontsize=7); ax.set_yticks(range(len(cols)),cols,fontsize=7)
        fig.colorbar(im,ax=ax,shrink=.75); mat.to_csv(path.with_suffix('.csv'))
    else: ax.text(.5,.5,'Tidak ada korelasi valid',transform=ax.transAxes,ha='center'); ax.axis('off')
    ax.set_title(title); fig.tight_layout(); fig.savefig(path,dpi=180); plt.close(fig)

def audit(a,app):
    base=outputs(a,app); out=output(a,app,'02_correlation')
    if a.input:
        if a.app=='all' and '{app}' not in str(a.input): raise ValueError('--input untuk all harus berisi {app}')
        paths=[Path(str(a.input).replace('{app}',app)).resolve()]; scope='explicit input'
    elif a.source=='full':
        paths=[artifact(base,8,app,'train.csv',required=True),artifact(base,8,app,'test.csv',required=True)]; scope='full exported train + test; descriptive audit'
    else: paths=[artifact(base,8,app,'corr_leak_sample.csv',required=True)]; scope='existing Phase 8 correlation sample (not full population)'
    drop_path=artifact(base,7,app,'leakage_drop_list.json')
    if not drop_path and not a.allow_policy_fallback: raise FileNotFoundError('leakage_drop_list.json tidak tersedia. --allow-policy-fallback hanya untuk audit dengan kebijakan source tanpa artefak.')
    d=read_json(drop_path) or {}; drops=set(d.get('drop_columns',[])); reasons=d.get('drop_reasons',{})
    cols=None; moments={}; counts=Counter(); invalid_y=0; scanned=0; used=0; rng=np.random.default_rng(a.seed); sample=None; priorities=np.array([])
    for path in paths:
        for chunk in pd.read_csv(path,chunksize=a.chunksize,low_memory=False):
            if cols is None:
                cols=list(chunk.columns)
                if a.target not in cols: raise ValueError(f'Target {a.target} tidak ada di {path}; tentukan --target secara eksplisit.')
                moments={c:Moments() for c in cols if c!=a.target}
            elif list(chunk.columns)!=cols: raise ValueError('Header input train/test berbeda; korelasi tidak dapat digabung.')
            if a.max_rows:
                remain=a.max_rows-scanned
                if remain<=0: break
                chunk=chunk.iloc[:remain]
            scanned+=len(chunk); y=pd.to_numeric(chunk[a.target],errors='coerce'); ok=y.isin([0,1]); invalid_y+=int((~ok).sum())
            chunk=chunk.loc[ok]; y=y.loc[ok].to_numpy(dtype=float); used+=len(y); counts.update(y.astype(int).tolist())
            numeric={a.target:y}
            for c,m in moments.items():
                x=pd.to_numeric(chunk[c],errors='coerce').to_numpy(dtype=float); finite=np.isfinite(x); m.finite+=int(finite.sum()); m.filled+=int((~finite).sum())
                if a.missing=='zero': xv=np.where(finite,x,0.); m.add(xv,y); numeric[c]=xv
                else: m.add(x[finite],y[finite]); numeric[c]=np.where(finite,x,np.nan)
            frame=pd.DataFrame(numeric); pr=rng.random(len(frame))
            merged=frame if sample is None else pd.concat([sample,frame],ignore_index=True); mp=np.concatenate([priorities,pr])
            if len(mp)>a.heatmap_rows:
                ix=np.argpartition(mp,a.heatmap_rows-1)[:a.heatmap_rows]; sample=merged.iloc[ix].reset_index(drop=True); priorities=mp[ix]
            else: sample=merged; priorities=mp
            print(f'[{app}] correlation: {scanned:,} scanned, {used:,} valid target',flush=True)
        if a.max_rows and scanned>=a.max_rows: break
    if not scanned: raise ValueError('Input korelasi kosong.')
    if invalid_y and not a.allow_invalid_target: raise ValueError(f'{invalid_y} target bukan 0/1. Tidak dikonversi diam-diam; perbaiki input atau --allow-invalid-target untuk mengecualikan baris tersebut.')
    if len(counts)<2: raise ValueError('Korelasi target tidak terdefinisi: hanya satu kelas pada input.')
    rows=[]
    for c,m in moments.items():
        r,status=m.result(); reason=reasons.get(c,'')
        if c in drops: reason=reason or 'phase7_drop_policy'
        elif is_forbidden_model_feature(c,a.target): reason='source_feature_policy'
        rows.append({'feature':c,'correlation':r,'abs_correlation':abs(r) if r is not None else None,'status':status,'n_pairs':m.n,'finite_numeric_values':m.finite,'missing_or_nonfinite_values':m.filled,'kept_after_policy':not bool(reason),'drop_reason':reason})
    rows.sort(key=lambda x:-(x['abs_correlation'] if x['abs_correlation'] is not None else -1))
    numeric_rows=[r for r in rows if r['finite_numeric_values']>0]; after=[r for r in numeric_rows if r['kept_after_policy']]
    write_csv(out/'correlation_all.csv',numeric_rows); write_csv(out/'correlation_noleak.csv',after); write_csv(out/'column_diagnostics.csv',rows)
    write_csv(out/'removed_features.csv',[r for r in rows if not r['kept_after_policy']])
    write_json(out/'approved_nonleak_features.json',{'features':[r['feature'] for r in after],'source':'same numeric columns + policy filter; constants retained in list, status recorded'})
    for name,rr in [('before',numeric_rows),('after',after)]:
        top=[r for r in rr if r['status']=='ok'][:a.top_k]
        plot_bars(out/f'top_correlation_{name}.png',[r['feature'] for r in top],[r['correlation'] for r in top],f'{app.upper()} | {name} leakage removal | N={used:,}','Pearson r',True)
        heat_cols=[r['feature'] for r in top[:a.heatmap_top]]+[a.target]
        heatmap(out/f'heatmap_{name}.png',sample if sample is not None else pd.DataFrame(),heat_cols,f'{app.upper()} | {name} | heatmap sample N={len(sample) if sample is not None else 0:,}')
    checks={'retained_correlations_identical':True,'note':'Same target and rows; removing other columns does not change a retained feature-target Pearson coefficient.'}
    result={**meta(a,app),'status':'complete' if not a.max_rows or scanned<a.max_rows else 'bounded_prefix','inputs':[evidence(p) for p in paths],'scope':scope,'rows_scanned':scanned,'rows_valid_target':used,'invalid_target_excluded':invalid_y,'target_column':a.target,'class_counts':dict(counts),'method':'Pearson (point-biserial when target binary)','missing_policy':a.missing,'policy_source':evidence(drop_path),'policy_fallback_used':not bool(drop_path),'features_before':len(numeric_rows),'features_after':len(after),'removed_observed_numeric_features':len(numeric_rows)-len(after),'non_numeric_columns':[r['feature'] for r in rows if not r['finite_numeric_values']],'heatmap':{'sampling':'seeded uniform random priority sample from valid target rows','seed':a.seed,'sample_rows':len(sample) if sample is not None else 0,'top_features_shown':a.heatmap_top,'feature_selection_for_display':'ranked by full audit target correlations; descriptive only'},'checks':checks,'correlations':rows}
    write_json(out/'correlation_summary.json',result)
    (out/'interpretation.md').write_text(f'# Korelasi {app.upper()}\n\nInput: {scope}. Baris yang dipakai: {used:,}; target: `{a.target}`.\n\nJumlah predictor numerik: {len(numeric_rows)} sebelum dan {len(after)} sesudah kebijakan leakage removal. Korelasi untuk fitur yang dipertahankan memakai baris dan target yang sama. Penghapusan fitur lain tidak mengubah nilai korelasi fitur tersebut.\n\nSemua fitur dicatat dalam CSV; grafik hanya menampilkan Top-{a.top_k}. Kolom nonnumerik tidak diberi kode ordinal baru. Kebijakan missing `{a.missing}` dicatat; zero mengikuti konversi numerik pipeline. Nilai NaN/konstan dicatat sebagai tidak terdefinisi, bukan r=0. Heatmap memakai sampel uniform maksimal {a.heatmap_rows:,} baris dan menampilkan Top-{a.heatmap_top}.\n\nKorelasi tinggi merupakan evidence hubungan statistik, bukan bukti kausalitas atau bukti otomatis bahwa sebuah fitur leakage. Daftar fitur disaring menurut kebijakan penelitian; audit ini tidak mengubah model ataupun split.\n',encoding='utf-8')
    print(f'[{app}] correlation -> {out}')

def main():
    p=parser('Audit Pearson sebelum/sesudah leakage removal beserta grafik.')
    p.add_argument('--source',choices=['sample','full'],default='sample'); p.add_argument('--input',type=Path)
    p.add_argument('--target',default='Target_refined'); p.add_argument('--chunksize',type=int,default=50000)
    p.add_argument('--max-rows',type=int,default=0); p.add_argument('--missing',choices=['zero','pairwise'],default='zero')
    p.add_argument('--top-k',type=int,default=30); p.add_argument('--heatmap-top',type=int,default=20); p.add_argument('--heatmap-rows',type=int,default=20000); p.add_argument('--seed',type=int,default=42)
    p.add_argument('--allow-policy-fallback',action='store_true'); p.add_argument('--allow-invalid-target',action='store_true')
    a=p.parse_args()
    if min(a.chunksize,a.top_k,a.heatmap_top,a.heatmap_rows)<1 or a.max_rows<0: raise ValueError('Jumlah harus positif; max-rows boleh 0.')
    for app in apps(a): audit(a,app)
from collections import Counter
if __name__=='__main__': run(main)
