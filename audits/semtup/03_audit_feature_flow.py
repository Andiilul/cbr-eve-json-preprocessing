"""Reconstruct observed columns, candidates, modeling contract, and MI/RFE/PCA."""
from audit_common import *
from pipeline_feature_policy import is_forbidden_model_feature

def audit(a,app):
    base=outputs(a,app); out=output(a,app,'03_feature_flow'); provenance={}; warnings=[]
    def load(label,phase,*names,required=False):
        p=artifact(base,phase,app,*names,required=required); provenance[label]=evidence(p)
        if not p: warnings.append(f'{label}: artefak tidak tersedia; angka tidak diestimasi.')
        return read_json(p)
    bs=schema(load('base_schema',5,'base_feature_schema.json',required=True))
    cs=schema(load('computed_schema',6,'computed_feature_schema.json',required=True))
    manifest=load('feature_manifest',5,'feature_manifest.json') or {}
    rules=load('computed_rules',6,'computed_feature_rules.json') or {}
    final=schema(load('cleaning_schema',7,'final_schema.json'))
    drop=load('drop_policy',7,'leakage_drop_list.json',required=True)
    candidate_data=load('training_candidates',7,'training_feature_list.json')
    es=schema(load('export_schema',8,'schema.json',required=True))
    roles=load('export_roles',8,'feature_roles.json') or {}
    model_data=load('approved_modeling',10,'features_for_modeling.json','approved_nonleak_features.json')
    model=feature_list(model_data,['approved_numeric_features','features','approved_features'])
    textpath=artifact(base,11,app,'modeling_features.txt'); provenance['modeling_contract']=evidence(textpath)
    if textpath: contract=[x.strip() for x in textpath.read_text(encoding='utf-8-sig').splitlines() if x.strip()]
    else:
        contract_json=load('modeling_contract_json',11,'feature_columns.json','modeling_manifest.json')
        if contract_json and 'features' in contract_json and isinstance(contract_json['features'],dict): contract=feature_list(contract_json['features'],['modeling_features'])
        else: contract=feature_list(contract_json,['feature_columns','features','modeling_features'])
    selected=load('selected_features',12,'selected_features.json')
    fssets=load('feature_sets',12,'feature_sets.json') or {}
    pca=load('pca_metadata',12,'pca_meta.json','pca_metadata.json')
    fssummary=load('selection_summary',12,'summary.json') or {}
    candidates=feature_list(candidate_data,['approved_low_risk_features','features'])
    review=feature_list(candidate_data,['medium_risk_review_features']) if candidate_data and 'medium_risk_review_features' in candidate_data else None
    combined={**bs,**cs}
    declared_candidates=[n for n,s in combined.items() if s.get('training_candidate') is True]
    mi=feature_list(selected,['MI','mi']) if selected and ('MI' in selected or 'mi' in selected) else None
    rfe=feature_list(selected,['RFE','rfe']) if selected and ('RFE' in selected or 'rfe' in selected) else None
    pca_inputs=feature_list(selected,['PCA_feature_columns']) if selected and 'PCA_feature_columns' in selected else None
    if pca_inputs is None and isinstance(fssets.get('PCA'),dict): pca_inputs=feature_list(fssets['PCA'],['feature_columns'])
    pca_n=pca.get('n_components') if pca else None
    if pca_n is None: pca_n=fssets.get('PCA',{}).get('n_components') if isinstance(fssets.get('PCA'),dict) else None
    rawpath=Path(str(a.raw_profile).replace('{app}',app)) if a.raw_profile else a.out_dir/app/'01_profile'/'raw_profile.json'
    if rawpath.exists():
        raw=read_json(rawpath); provenance['raw_profile']=evidence(rawpath)
        if raw.get('app')!=app: raise ValueError('App pada raw_profile tidak cocok.')
        rawfields=list(raw.get('fields',{})); rawleaves=[k for k,v in raw.get('fields',{}).items() if any(t!='object' for t in v.get('types',{}))]
        if raw.get('status')!='complete': warnings.append('Profiling raw masih partial; jumlah field hanya field yang telah ditemukan pada prefix.')
    else: raw=None; rawfields=None; rawleaves=None; warnings.append('Raw profile belum ada; jalankan audit 01 untuk melengkapi jumlah field raw.')
    headers={}
    for split in ['train','test']:
        p=artifact(base,8,app,split+'.csv'); provenance[split+'_header']=evidence(p)
        if p:
            with text_open(p) as f: headers[split]=next(csv.reader(f),[])
    stages=[]
    def stage(label,unit,names,note='',count=None):
        stages.append({'stage':label,'unit':unit,'count':len(names) if names is not None else count,'names':names,'note':note,'evidence_available':names is not None or count is not None})
    stage('Raw fields incl. containers','raw_field_paths',rawfields,'Nested object containers counted separately; arrays atomic.')
    stage('Raw leaf/value fields','raw_value_paths',rawleaves)
    stage('Base/extracted declarations','columns',list(bs),'May include probe/label/placeholder declarations; not all are direct raw predictors.')
    stage('Computed declarations','columns',list(cs))
    stage('Combined declarations (union)','columns',list(combined),'Overlapping names counted once.')
    stage('Schema training candidates','candidate_features',declared_candidates)
    stage('Cleaning schema','columns',list(final) if final is not None else None,'Declarative policy; does not imply columns were physically removed from CSV.')
    stage('Approved low-risk candidates','candidate_features',candidates)
    stage('Medium-risk review','candidate_features',review,'Review list is separate from approved candidates.')
    stage('Exported dataset schema','columns',list(es),'Includes target, audit, identifier, and predictor columns.')
    stage('Approved after leakage diagnosis','features',model)
    stage('Modeling input contract','features',contract,'Usable features for selection/training; observed contract, not assumed count.')
    stage('MI selected','selected_features',mi)
    stage('RFE selected','selected_features',rfe)
    stage('PCA input features','features',pca_inputs)
    stage('PCA output components','components',None,'Components are transformed variables, not selected original features.',pca_n)
    specs={r['name']:r for r in manifest.get('feature_specs',[]) if isinstance(r,dict) and 'name' in r}
    rulemap={r['name']:r for r in rules.get('rules',[]) if isinstance(r,dict) and 'name' in r}
    drops=set(drop.get('drop_columns',[])); drop_reasons=drop.get('drop_reasons',{}); rejected=(candidate_data or {}).get('rejected_features',{})
    names=set(combined)|set(es)|set(final or {})|set(model or [])|set(contract or [])|set(mi or [])|set(rfe or [])
    details=[]
    for name in sorted(names):
        spec={**combined.get(name,{}),**(final or {}).get(name,{}),**roles.get(name,{})}; mr=specs.get(name,{}); rule=rulemap.get(name,{})
        reason=drop_reasons.get(name) or rejected.get(name) or spec.get('drop_reason','')
        if not reason and is_forbidden_model_feature(name): reason='source_feature_policy'
        if not reason and model is not None and name in es and name not in model: reason='not_in_phase10_contract; consult column_diagnostics/corr sample for numeric availability'
        details.append({'feature':name,'base_declared':name in bs,'computed_declared':name in cs,'exported':name in es,'schema_training_candidate':combined.get(name,{}).get('training_candidate'),'approved_low_risk':name in candidates if candidates is not None else None,'review_candidate':name in review if review is not None else None,'after_leakage':name in model if model is not None else None,'usable_for_modeling':name in contract if contract is not None else None,'selected_mi':name in mi if mi is not None else None,'selected_rfe':name in rfe if rfe is not None else None,'pca_input':name in pca_inputs if pca_inputs is not None else None,'dtype':spec.get('dtype',spec.get('dtype_policy')),'role':spec.get('role'),'group':spec.get('group'),'leakage_risk':spec.get('leakage_risk'),'source':mr.get('source'), 'inputs':rule.get('inputs',spec.get('inputs')),'formula':rule.get('expression'),'drop_or_exclusion_reason':reason,'description':mr.get('description',rule.get('description'))})
    checks=[]
    def check(name,passed,detail): checks.append({'check':name,'passed':bool(passed),'detail':detail})
    for split,h in headers.items(): check(split+'_header_matches_schema',set(h)==set(es),{'missing_in_csv':sorted(set(es)-set(h)),'extra_in_csv':sorted(set(h)-set(es))})
    for label,fl in [('phase10',model),('modeling',contract),('MI',mi),('RFE',rfe),('PCA_input',pca_inputs)]:
        if fl is None: continue
        check(label+'_no_duplicates',len(fl)==len(set(fl)),{})
        bad=[n for n in fl if is_forbidden_model_feature(n) or n in drops]
        check(label+'_no_forbidden_features',not bad,{'forbidden':bad})
        check(label+'_present_in_export_schema',set(fl)<=set(es),{'missing':sorted(set(fl)-set(es))})
        if label in ('MI','RFE','PCA_input') and contract is not None: check(label+'_subset_of_modeling',set(fl)<=set(contract),{'missing':sorted(set(fl)-set(contract))})
    if model is not None and contract is not None: check('phase10_equals_modeling_contract',set(model)==set(contract),{'added':sorted(set(contract)-set(model)),'removed':sorted(set(model)-set(contract))})
    expected=fssummary.get('top_k')
    for label,fl in [('MI',mi),('RFE',rfe)]:
        if fl is not None and expected is not None: check(label+'_count_matches_reported_k',len(fl)==int(expected),{'actual':len(fl),'reported_k':expected})
    observed_removed=sorted(set(es)&drops); absent_guards=sorted(drops-set(es))
    changes=[]
    for label,before,after in [('declaration_to_export',list(combined),list(es)),('export_to_approved',list(es),model),('approved_to_modeling',model,contract),('modeling_to_MI',contract,mi),('modeling_to_RFE',contract,rfe)]:
        changes.append({'transition':label,'available':before is not None and after is not None,'added':sorted(set(after)-set(before)) if before is not None and after is not None else None,'removed':sorted(set(before)-set(after)) if before is not None and after is not None else None})
    status='needs_review' if any(not c['passed'] for c in checks) else ('partial_evidence' if warnings else 'complete')
    result={**meta(a,app),'status':status,'outputs_source':str(base),'provenance':provenance,'warnings':warnings,'stages':stages,'changes':changes,'checks':checks,'overlapping_base_computed_names':sorted(set(bs)&set(cs)),'drop_policy':{'declared_guard_names':len(drops),'observed_export_columns_excluded':len(observed_removed),'observed_excluded_names':observed_removed,'guard_names_absent_from_export':absent_guards},'features':details,'pca_metadata':pca,'selection_summary':fssummary}
    write_json(out/'feature_flow.json',result); write_csv(out/'stage_counts.csv',[{k:v for k,v in s.items() if k!='names'} for s in stages]); write_csv(out/'feature_inventory.csv',details); write_csv(out/'consistency_checks.csv',checks)
    write_csv(out/'dropped_features.csv',[r for r in details if r['drop_or_exclusion_reason']]); write_csv(out/'stage_changes.csv',changes)
    for s in stages:
        if s['names'] is not None: (out/(s['stage'].lower().replace(' ','_').replace('/','_')+'.txt')).write_text('\n'.join(s['names'])+'\n',encoding='utf-8')
    plot_bars(out/'column_counts.png',[s['stage'] for s in stages if s['unit']=='columns' and s['count'] is not None],[s['count'] for s in stages if s['unit']=='columns' and s['count'] is not None],f'{app.upper()} | jumlah kolom')
    chosen=[s for s in stages if s['unit'] in ('candidate_features','features','selected_features','components') and s['count'] is not None]
    plot_bars(out/'feature_counts.png',[s['stage'] for s in chosen],[s['count'] for s in chosen],f'{app.upper()} | kandidat, input model, seleksi, komponen')
    prose=['# Feature flow '+app.upper(),'','Angka di bawah diambil dari schema dan kontrak artefak; bukan angka yang di-hardcode. Field raw, kolom ekspor, predictor model, dan komponen PCA memiliki satuan berbeda.','']
    prose += [f'- {s["stage"]}: {s["count"] if s["count"] is not None else "belum tersedia"} ({s["unit"]}).' for s in stages]
    prose+=['','Base dan computed digabung dengan union nama, sehingga placeholder yang muncul pada keduanya tidak dihitung dua kali. Manifest/rules/cleaning bersifat deklaratif; dataset dimaterialisasi saat ekspor. Kolom bukti dan label dapat tetap ada pada ekspor tetapi dikeluarkan dari kontrak model. Jumlah nama pada drop policy mencakup guard yang mungkin tidak pernah muncul, sehingga bukan jumlah aktual fitur yang dibuang.','', 'MI/RFE memilih fitur asli; PCA menghasilkan komponen transformasi. Tidak ada tahap seleksi/training yang dijalankan ulang oleh audit ini.','', 'Temuan konsistensi: '+str(sum(not c['passed'] for c in checks))+' gagal. Status: '+status+'.','']+warnings
    (out/'feature_flow.md').write_text('\n'.join(prose),encoding='utf-8'); print(f'[{app}] {status} -> {out}')

def main():
    p=parser('Rekonstruksi alur jumlah kolom/fitur dan alasan fitur dikeluarkan.')
    p.add_argument('--raw-profile',type=Path,help='raw_profile.json dari audit 01; untuk all gunakan {app}.')
    a=p.parse_args()
    if a.raw_profile and a.app=='all' and '{app}' not in str(a.raw_profile): raise ValueError('--raw-profile untuk all harus berisi {app}')
    for app in apps(a): audit(a,app)
if __name__=='__main__': run(main)
