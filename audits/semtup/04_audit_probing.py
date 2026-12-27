"""Audit stored probing windows, refinement keys/guards, and final row impact."""
from audit_common import *
from collections import Counter, defaultdict
import sqlite3

def integer(v):
    try: return int(float(v))
    except (TypeError,ValueError,OverflowError): return 0

def canonical_window(v):
    d=datetime.fromisoformat(str(v).replace('Z','+00:00'))
    if d.tzinfo is None: raise ValueError(f'Window tanpa timezone: {v}')
    return d.astimezone(timezone.utc).isoformat()

def key(row,app):
    app_value=str(row.get('app',row.get('application',app))).strip().lower()
    source=row.get('src_ip'); window=row.get('window_start')
    if not source or not window: raise ValueError('Key harus memiliki src_ip dan window_start')
    return json.dumps([app_value,canonical_window(window),str(source)],separators=(',',':'))

def audit(a,app):
    base=outputs(a,app); out=output(a,app,'04_probing'); sources={}; warnings=[]
    def load(label,phase,*names,required=False):
        p=artifact(base,phase,app,*names,required=required); sources[label]=evidence(p)
        if not p: warnings.append(label+': evidence tidak tersedia.')
        return read_json(p)
    s3=load('probing_summary',3,'summary.json',required=True)
    s4=load('refinement_summary',4,'refined_label_summary.json','summary.json',required=True)
    policy=load('label_policy',4,'label_policy.json',required=True)
    s8=load('export_summary',8,'export_summary.json','summary.json') or {}
    split=load('split_summary',8,'split_summary.json') or {}
    probe=artifact(base,3,app,'probe_features.jsonl',required=True); keys=artifact(base,4,app,'suspicious_keys.jsonl',required=True)
    sources['probe_features']=evidence(probe); sources['suspicious_keys']=evidence(keys)
    for label,record in [('probing',s3),('refinement',s4),('policy',policy),('export',s8)]:
        if record.get('app') and str(record['app']).lower()!=app: raise ValueError(label+': app berbeda dari argumen')
    minutes=s3.get('window_minutes'); active=s4.get('active_refinement_policy',{}); guards=policy.get('safety_guards',{}); thresholds=s4.get('thresholds',policy.get('thresholds',{}))
    minimum=active.get('min_valid_alert_count_for_refinement',s4.get('min_valid_alert_count_for_refinement',policy.get('min_valid_alert_count_for_refinement')))
    cap=active.get('max_conversion_per_key',s4.get('max_conversion_per_key',policy.get('max_conversion_per_key')))
    if minimum is None: warnings.append('Minimum dukungan alert tidak tercatat; guard ini tidak dapat diverifikasi.')
    if minutes is None: warnings.append('window_minutes tidak tercatat; alignment tidak diverifikasi.')
    con=sqlite3.connect(out/'probing_index.sqlite'); con.execute('PRAGMA journal_mode=WAL')
    con.executescript('DROP TABLE IF EXISTS probes; DROP TABLE IF EXISTS refkeys; CREATE TABLE probes (key TEXT PRIMARY KEY, src TEXT, win TEXT, score REAL, record TEXT); CREATE TABLE refkeys (key TEXT PRIMARY KEY, target INTEGER, record TEXT);')
    count=0; totals=Counter(); levels=Counter(); max_examples=[]; failures=Counter(); failure_examples=[]; checks=[]
    def fail(kind,detail):
        failures[kind]+=1
        if len(failure_examples)<a.examples*10: failure_examples.append({'finding':kind,'detail':detail})
    numeric_fields=['event_count_window','unique_dest_ip_window','unique_dest_port_window','total_bytes_window','total_pkts_window','alert_count_window','event_type_alert_count_window','valid_alert_count_window','base_alert_positive_count_window','no_alert_count_window']
    for row in jsonl(probe):
        k=key(row,app); parts=json.loads(k); count+=1
        if parts[0]!=app: fail('probe_app_mismatch',row)
        if minutes and int(datetime.fromisoformat(parts[1]).timestamp())%(int(minutes)*60): fail('unaligned_probe_window',row)
        try: con.execute('INSERT INTO probes VALUES (?,?,?,?,?)',(k,parts[2],parts[1],float(row.get('probe_score_no_alert',0)),json.dumps(row,ensure_ascii=False)))
        except sqlite3.IntegrityError: fail('duplicate_probe_key',row)
        for name in numeric_fields: totals[name]+=integer(row.get(name))
        totals['suspicious_windows']+=integer(row.get('is_suspicious_window'))>0
        totals['fanout_high_windows']+=integer(row.get('fanout_high'))>0
        totals['alert_supported_windows']+=max(integer(row.get(n)) for n in ['alert_count_window','event_type_alert_count_window','valid_alert_count_window','base_alert_positive_count_window'])>0
        levels[str(row.get('probe_level','unknown'))]+=1
        if 'base_alert_positive_count_window' in row and 'no_alert_count_window' in row and integer(row.get('event_count_window'))!=integer(row['base_alert_positive_count_window'])+integer(row['no_alert_count_window']): fail('window_row_counts_inconsistent',row)
        if count%10000==0: con.commit(); print(f'[{app}] probe windows {count:,}',flush=True)
    con.commit(); con.execute('CREATE INDEX probe_scores ON probes(score)'); con.commit(); actions=Counter(); keylevels=Counter(); estimates=Counter(); keycount=0; examples=defaultdict(list); targetkeys=0
    for row in jsonl(keys):
        k=key(row,app); keycount+=1; parts=json.loads(k); target=integer(row.get('Target_refined_for_no_alert')); action=str(row.get('label_action','unknown'))
        if parts[0]!=app: fail('refinement_app_mismatch',row)
        if target not in (0,1): fail('invalid_key_target',row)
        try: con.execute('INSERT INTO refkeys VALUES (?,?,?)',(k,target,json.dumps(row,ensure_ascii=False)))
        except sqlite3.IntegrityError: fail('duplicate_refinement_key',row)
        found=con.execute('SELECT record FROM probes WHERE key=?',(k,)).fetchone()
        if not found: fail('key_without_probe_window',row)
        else:
            original=json.loads(found[0])
            for field in numeric_fields+['probe_score_no_alert']:
                if field in row and field in original:
                    try: eq=math.isclose(float(row[field]),float(original[field]),rel_tol=1e-9,abs_tol=1e-9)
                    except (TypeError,ValueError): eq=row[field]==original[field]
                    if not eq: fail('key_probe_value_mismatch',{'key':parts,'field':field,'key_value':row[field],'probe_value':original[field]})
            support=max(integer(original.get(n)) for n in ['alert_count_window','event_type_alert_count_window','valid_alert_count_window','base_alert_positive_count_window'])
            if 'alert_support_count_window' in row and integer(row['alert_support_count_window'])!=support: fail('alert_support_mismatch',row)
        actions[action]+=1; keylevels[str(row.get('probe_level','unknown'))]+=1
        estimates[action]+=integer(row.get('estimated_conversion_rows')); targetkeys+=target==1
        category=action if not row.get('conversion_guard_demoted') else 'demoted_by_guard'
        if len(examples[category])<a.examples: examples[category].append(row)
        if target==1:
            support=integer(row.get('alert_support_count_window'))
            if minimum is not None and support<int(minimum): fail('conversion_below_minimum_alert_support',row)
            if integer(row.get('no_alert_count_window'))<=0: fail('conversion_with_unknown_or_zero_no_alert_count',row)
            if cap is not None and int(cap)>0 and integer(row.get('no_alert_count_window'))>int(cap) and action=='probe_refined_same_window': fail('conversion_exceeds_per_key_cap',row)
            if guards.get('requires_same_alert_window_for_target_change') is True and integer(row.get('same_alert_window'))!=1: fail('conversion_without_same_alert_window',row)
            if active.get('require_fanout_for_refinement') is True and integer(row.get('fanout_high'))!=1: fail('conversion_without_required_fanout',row)
            if action=='probe_refined_same_window':
                if active.get('allow_same_window_conversion') is False: fail('same_window_conversion_disabled',row)
                threshold=thresholds.get('same_window_score_threshold',active.get('same_window_score_threshold'))
                if threshold is not None and float(row.get('probe_score_no_alert',0))<float(threshold): fail('conversion_below_score_threshold',row)
            if action=='probe_refined_near_alert_window' and active.get('allow_near_window_conversion') is False: fail('near_window_conversion_disabled',row)
            if action=='suspicious_probe_only': fail('suspicious_only_key_changes_target',row)
        elif integer(row.get('estimated_conversion_rows'))!=0: fail('nonconverting_key_has_conversion_estimate',row)
        if keycount%10000==0: con.commit(); print(f'[{app}] refinement keys {keycount:,}',flush=True)
    con.commit()
    def compare(label,actual,expected):
        if expected is None: warnings.append(label+': pembanding summary tidak tersedia.'); return
        checks.append({'check':label,'passed':actual==expected,'actual':actual,'expected':expected})
    if s3.get('aggregate_key'):
        compare('recorded_grouping_key', sorted(s3['aggregate_key']), ['app','src_ip','window_start'])
    else:
        warnings.append('aggregate_key tidak tercatat; join dilakukan dengan app/window_start/src_ip sesuai source snapshot.')
    if minutes is not None and s4.get('window_minutes') is not None:
        compare('probing_refinement_window_minutes', minutes, s4['window_minutes'])
    compare('probe_windows_vs_summary',count,s3.get('probe_windows')); compare('suspicious_windows_vs_summary',totals['suspicious_windows'],s3.get('suspicious_windows'))
    compare('refinement_keys_vs_summary',keycount,s4.get('keys_written')); compare('action_counts_vs_summary',dict(actions),s4.get('action_counts'))
    compare('estimated_conversion_rows_vs_summary',sum(estimates.values()),s4.get('conversion_guard',{}).get('estimated_conversion_rows_after_guard'))
    diagnostics=s8.get('phase8_label_diagnostics',split.get('phase8_label_diagnostics',{}))
    transitions=s8.get('label_transition_counts',split.get('label_transition_counts',diagnostics.get('label_transition_counts')))
    if not transitions: warnings.append('Transisi label row-level tidak tersedia di export summary; --verify-export diperlukan untuk angka aktual.')
    verified=None
    if a.verify_export:
        import pandas as pd
        counts=Counter(); sources_by_class=Counter(); transition_examples=defaultdict(list); total_rows=0; suspicious_rows=0; invalid=0; valid=0; initial=Counter(); final=Counter()
        target=s8.get('target_column',split.get('target_column','Target_refined'))
        for name in ['train.csv','test.csv']:
            path=artifact(base,8,app,name,required=True); sources[name]=evidence(path)
            header=pd.read_csv(path,nrows=0).columns.tolist(); required=['Target_alert',target]
            if any(c not in header for c in required): raise ValueError(f'{path}: butuh {required}')
            use=list(dict.fromkeys(required+[c for c in ['src_ip','window_start','application','label_source','suspicious_by_probe'] if c in header]))
            for df in pd.read_csv(path,usecols=use,chunksize=a.chunksize,low_memory=False):
                total_rows+=len(df); old=pd.to_numeric(df['Target_alert'],errors='coerce'); new=pd.to_numeric(df[target],errors='coerce'); ok=old.isin([0,1])&new.isin([0,1]); invalid+=int((~ok).sum()); valid+=int(ok.sum())
                for before in (0,1):
                    initial[str(before)]+=int((ok&(old==before)).sum()); final[str(before)]+=int((ok&(new==before)).sum())
                    for after in (0,1):
                        mask=ok&(old==before)&(new==after); counts[f'alert{before}_refined{after}']+=int(mask.sum())
                        cat=f'alert{before}_refined{after}'
                        if len(transition_examples[cat])<a.examples: transition_examples[cat].extend(df.loc[mask].head(a.examples-len(transition_examples[cat])).to_dict('records'))
                if 'suspicious_by_probe' in df: suspicious_rows+=int((ok&(old==0)&(new==0)&(pd.to_numeric(df['suspicious_by_probe'],errors='coerce')==1)).sum())
                if 'label_source' in df: sources_by_class.update(df.loc[ok,'label_source'].fillna('missing').astype(str).tolist())
                if all(c in df for c in ['src_ip','window_start']):
                    for row in df.loc[ok&(old==0)&(new==1)].to_dict('records'):
                        try: found=con.execute('SELECT target FROM refkeys WHERE key=?',(key(row,app),)).fetchone()
                        except ValueError: found=None
                        if not found or found[0]!=1: fail('converted_row_without_authorized_key',row)
                else: warnings.append('Export tidak menyimpan join key lengkap; relabel key linkage tidak diverifikasi.')
                print(f'[{app}] verify export {total_rows:,} rows',flush=True)
        actual={k:v for k,v in counts.items() if v}
        if transitions: compare('export_transitions_vs_summary',actual,{k:integer(v) for k,v in transitions.items() if integer(v)})
        if counts['alert1_refined0']: fail('alert_positive_rows_became_benign',{'count':counts['alert1_refined0']})
        if invalid: fail('invalid_export_binary_targets',{'count':invalid})
        verified={'total_rows_scanned':total_rows,'valid_binary_rows':valid,'invalid_targets':invalid,'transitions':dict(counts),'initial_counts':dict(initial),'final_counts':dict(final),'suspicious_only_rows':suspicious_rows,'label_source_counts':dict(sources_by_class),'examples':dict(transition_examples)}
        transitions=dict(counts)
    if transitions:
        transitions={k:integer(v) for k,v in transitions.items()}; before0=sum(v for k,v in transitions.items() if k.startswith('alert0_')); before1=sum(v for k,v in transitions.items() if k.startswith('alert1_')); after0=sum(v for k,v in transitions.items() if k.endswith('_refined0')); after1=sum(v for k,v in transitions.items() if k.endswith('_refined1')); converted=transitions.get('alert0_refined1',0)
        impact={'evidence_level':'recounted_full_export' if verified else 'recorded_export_summary_not_independently_recounted','transitions':transitions,'initial_benign_rows':before0,'initial_attack_rows':before1,'refined_benign_rows':after0,'refined_attack_rows':after1,'converted_benign_to_attack_rows':converted,'converted_pct_of_initial_benign':100*converted/before0 if before0 else None,'phase4_estimated_conversion_rows':sum(estimates.values()),'suspicious_only_rows':verified['suspicious_only_rows'] if verified else diagnostics.get('suspicious_only_rows'),'phase8_guard_downgraded_rows':diagnostics.get('phase8_guard_downgraded_rows')}
        if converted>sum(estimates.values()): fail('actual_conversion_exceeds_selected_key_estimates',impact)
        if transitions.get('alert1_refined0',0): fail('recorded_alert_positive_rows_became_benign',impact)
        limit=diagnostics.get('max_benign_conversion_pct',s4.get('max_benign_conversion_pct'))
        if limit is not None and impact['converted_pct_of_initial_benign'] is not None: checks.append({'check':'actual_conversion_within_global_limit','passed':impact['converted_pct_of_initial_benign']<=float(limit)+1e-9,'actual':impact['converted_pct_of_initial_benign'],'expected_max':limit})
    else: impact=None
    distinct_src=con.execute('SELECT COUNT(DISTINCT src) FROM probes').fetchone()[0]; distinct_windows=con.execute('SELECT COUNT(DISTINCT win) FROM probes').fetchone()[0]
    top=[json.loads(r[0]) for r in con.execute('SELECT record FROM probes ORDER BY score DESC,key LIMIT ?',(a.examples,))]
    scorestats={}
    unique_count=con.execute('SELECT COUNT(*) FROM probes').fetchone()[0]
    if unique_count:
        lo,hi,mean=con.execute('SELECT MIN(score),MAX(score),AVG(score) FROM probes').fetchone(); scorestats={'min':lo,'max':hi,'mean':mean}
        for q in [50,75,90,95,99]:
            pos=(unique_count-1)*q/100; lower=int(pos); upper=math.ceil(pos)
            l=con.execute('SELECT score FROM probes ORDER BY score LIMIT 1 OFFSET ?',(lower,)).fetchone()[0]; h=con.execute('SELECT score FROM probes ORDER BY score LIMIT 1 OFFSET ?',(upper,)).fetchone()[0]; scorestats[f'p{q}']=l+(h-l)*(pos-lower)
    aggregate={'probe_rows':count,'unique_probe_keys':unique_count,'distinct_src_ip':distinct_src,'distinct_time_windows':distinct_windows,'window_totals':dict(totals),'level_counts':dict(levels),'probe_score_no_alert':scorestats}
    refinement={'key_rows':keycount,'target_changing_keys':targetkeys,'nonconverting_keys':keycount-targetkeys,'actions':dict(actions),'estimated_rows_by_action':dict(estimates),'selected_estimated_conversion_rows':sum(estimates.values()),'key_level_counts':dict(keylevels)}
    status='needs_review' if failures or any(not c['passed'] for c in checks) else ('partial_evidence' if warnings else 'complete')
    result={**meta(a,app),'status':status,'scope':'Audit stored Phase 3 aggregates and Phase 4 selected keys; optional full Phase 8 export verification. No raw regrouping or re-run of probing.','provenance':sources,'grouping_key':s3.get('aggregate_key'),'window_minutes':minutes,'probing_threshold_policy':s3.get('threshold_policy'),'refinement_thresholds':thresholds,'active_refinement_policy':active,'safety_guards':guards,'aggregate':aggregate,'refinement':refinement,'final_row_impact':impact,'recorded_export_diagnostics':diagnostics,'full_export_verification':verified,'checks':checks,'finding_counts':dict(failures),'finding_examples':failure_examples,'warnings':list(dict.fromkeys(warnings)),'examples':dict(examples),'top_probe_windows':top,'upstream_evidence':{'probing_summary':s3,'refinement_summary':s4,'label_policy':policy,'split_summary':split}}
    write_json(out/'probing_audit.json',result); write_json(out/'probing_examples.json',{'keys_by_action':dict(examples),'highest_probe_windows':top,'export_transitions':verified['examples'] if verified else None})
    write_csv(out/'refinement_actions.csv',[{'action':k,'key_count':v,'estimated_row_conversion':estimates[k]} for k,v in actions.items()]); write_csv(out/'consistency_checks.csv',checks); write_csv(out/'findings.csv',failure_examples)
    write_csv(out/'label_transitions.csv',[{'transition':k,'row_count':v,'source':impact['evidence_level']} for k,v in (transitions or {}).items()])
    plot_bars(out/'refinement_key_actions.png',list(actions),list(actions.values()),f'{app.upper()} | tindakan refinement','Jumlah key/window')
    if impact: plot_bars(out/'initial_vs_refined_labels.png',['Benign awal','Attack awal','Benign refined','Attack refined'],[impact[k] for k in ['initial_benign_rows','initial_attack_rows','refined_benign_rows','refined_attack_rows']],f'{app.upper()} | label awal dan refined','Jumlah baris')
    lines=['# Audit probing '+app.upper(),'','Status: '+status+'.','',f'Grouping pada artefak: `{s3.get("aggregate_key")}`; window: {minutes} menit. {count:,} record window, {keycount:,} key refinement, {targetkeys:,} key dapat mengubah label.','', 'Jumlah key/window bukan jumlah baris. Estimasi dampak selected key: '+f'{sum(estimates.values()):,} baris. Angka aktual berasal dari hasil ekspor, karena guard ekspor dapat menurunkan keputusan refinement.','']
    if impact: lines += [f'Konversi benign → attack: {impact["converted_benign_to_attack_rows"]:,} baris; persentase terhadap benign awal: {impact["converted_pct_of_initial_benign"] if impact["converted_pct_of_initial_benign"] is not None else "tidak terdefinisi"}%. Level evidence: {impact["evidence_level"]}.','']
    lines+=['Same window: source IP dan aplikasi pada window waktu yang sama. Near window: hubungan dengan window alert yang berdekatan. Suspicious only: evidence probing dicatat tanpa mengubah target. Ketiganya mengikuti policy aktual yang disalin dalam JSON, bukan dipaksakan menggunakan threshold default.','', 'Audit memakai agregat/key yang tersimpan dan mengecek join key, dukungan alert, nilai probing, duplikasi, alignment window, threshold yang tercatat, serta guard. Tidak merekonstruksi seluruh agregat dari raw. `--verify-export` menghitung ulang transisi pada train/test dan memeriksa bahwa baris yang berubah 0→1 memiliki selected key yang mengizinkannya.','',f'Finding record-level: {sum(failures.values())}; cek summary gagal: {sum(not c["passed"] for c in checks)}. Contoh dibatasi; finding_counts mencatat seluruh kejadian.','']+list(dict.fromkeys(warnings))
    (out/'probing_audit.md').write_text('\n'.join(lines),encoding='utf-8'); con.close(); print(f'[{app}] {status} -> {out}')

def main():
    p=parser('Audit probing, evidence refinement, guard, dan dampak label final.')
    p.add_argument('--verify-export',action='store_true',help='Baca seluruh train/test untuk recount transisi; lebih lama.')
    p.add_argument('--chunksize',type=int,default=100000); p.add_argument('--examples',type=int,default=5)
    a=p.parse_args()
    if min(a.chunksize,a.examples)<1: raise ValueError('chunksize/examples harus positif.')
    for app in apps(a): audit(a,app)
if __name__=='__main__': run(main)
