"""Integration checks on synthetic HTTP/TLS fixtures; no research data included."""
from pathlib import Path
import csv, json, os, subprocess, sys, tempfile, unittest, importlib.util
import numpy as np

PACKAGE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PACKAGE))
from audit_common import write_json, write_csv

def fixture(root):
    for app in ['http','tls']:
        base=root/'work_test'/'apps'/app/'outputs'
        for i in [3,4,5,6,7,8,10,11,12]: (base/f'phase{i}').mkdir(parents=True)
        raw=root/'data'/'eve_json'/f'eve_{app}.jsonl'; raw.parent.mkdir(parents=True,exist_ok=True)
        rows=[{'src_ip':'10.0.0.1','app_proto':app,'flow':{'bytes_toserver':10},app:{'value':None},'a.b':1,'empty':'','array':[1,2],'nested_array':[{'name':'a','score':1},{'name':'b'}]}, {'src_ip':'10.0.0.2','app_proto':app,'flow':{},app:{'value':'x'},'array':[]}, {'src_ip':'10.0.0.1','app_proto':app,'flow':{'bytes_toserver':30},app:{'value':'x'}}]
        raw.write_text('\n'.join(json.dumps(r) for r in rows)+'\n{broken\n\n[]\n',encoding='utf-8')
        cols=['application','src_ip','window_start','Target_alert','Target_refined','label_source','suspicious_by_probe','has_alert','alert_severity','event_count_window','total_bytes','constant','category','partly_numeric']
        specs=[{'name':n,'dtype':'float','training_candidate':n in ['event_count_window','total_bytes','constant','partly_numeric'],'leakage_risk':'low','role':'predictor'} for n in cols]
        combined=specs+[{'name':'log_total_bytes','dtype':'float','training_candidate':True,'leakage_risk':'low'}]
        write_json(base/'phase5'/'base_feature_schema.json',{'columns':specs})
        write_json(base/'phase5'/'feature_manifest.json',{'feature_specs':[dict(s,source='raw.'+s['name']) for s in specs]})
        write_json(base/'phase6'/'computed_feature_schema.json',{'columns':[{'name':'total_bytes','dtype':'float','training_candidate':True,'inputs':['flow.bytes_toserver']}]})
        write_json(base/'phase6'/'computed_feature_rules.json',{'rules':[{'name':'total_bytes','inputs':['flow.bytes_toserver'],'expression':'bytes_toserver + bytes_toclient'}]})
        write_json(base/'phase7'/'final_schema.json',{'columns':specs})
        drops=['application','src_ip','window_start','Target_alert','Target_refined','label_source','suspicious_by_probe','has_alert','alert_severity','absent_guard']
        write_json(base/'phase7'/'leakage_drop_list.json',{'drop_columns':drops,'drop_reasons':{n:'direct_policy_drop' for n in drops}})
        features=['event_count_window','total_bytes','constant','partly_numeric']
        write_json(base/'phase7'/'training_feature_list.json',{'approved_low_risk_features':features,'medium_risk_review_features':[],'rejected_features':{}})
        write_json(base/'phase8'/'schema.json',{'columns':specs})
        write_json(base/'phase8'/'feature_roles.json',{s['name']:s for s in specs})
        w='2026-01-01T00:00:00Z'; w2='2026-01-01T00:05:00Z'; common={'app':app,'src_ip':'10.0.0.1','window_start':w,'event_count_window':4,'unique_dest_ip_window':2,'unique_dest_port_window':3,'total_bytes_window':1000,'total_pkts_window':10,'event_type_alert_count_window':2,'valid_alert_count_window':2,'base_alert_positive_count_window':2,'alert_count_window':2,'no_alert_count_window':2,'probe_score_no_alert':9.0,'probe_score_with_alert':10.,'fanout_high':1,'is_suspicious_window':1,'probe_level':'high'}
        second=dict(common,window_start=w2,src_ip='10.0.0.2',event_count_window=8,no_alert_count_window=6,probe_score_no_alert=8.)
        (base/'phase3'/'probe_features.jsonl').write_text('\n'.join(json.dumps(r) for r in [common,second])+'\n')
        keys=[dict(common,label_action='probe_refined_same_window',Target_refined_for_no_alert=1,alert_support_count_window=2,estimated_conversion_rows=2,same_alert_window=1,near_alert_window=0,suspicious_by_probe=1,refinement_reason='eligible'),dict(second,label_action='suspicious_probe_only',Target_refined_for_no_alert=0,alert_support_count_window=2,estimated_conversion_rows=0,same_alert_window=0,near_alert_window=1,suspicious_by_probe=1,refinement_reason='near_only')]
        (base/'phase4'/'suspicious_keys.jsonl').write_text('\n'.join(json.dumps(r) for r in keys)+'\n')
        write_json(base/'phase3'/'summary.json',{'app':app,'window_minutes':5,'aggregate_key':['app','window_start','src_ip'],'probe_windows':2,'suspicious_windows':2,'threshold_policy':{'min_unique_dest_ip':2}})
        active={'allow_same_window_conversion':True,'allow_near_window_conversion':False,'min_valid_alert_count_for_refinement':2,'max_conversion_per_key':500,'require_fanout_for_refinement':True}
        write_json(base/'phase4'/'refined_label_summary.json',{'app':app,'keys_written':2,'action_counts':{'probe_refined_same_window':1,'suspicious_probe_only':1},'active_refinement_policy':active,'thresholds':{'same_window_score_threshold':8},'conversion_guard':{'estimated_conversion_rows_after_guard':2},'max_benign_conversion_pct':50})
        write_json(base/'phase4'/'label_policy.json',{'app':app,'min_valid_alert_count_for_refinement':2,'safety_guards':{'requires_same_alert_window_for_target_change':True}})
        table=[]
        for i in range(12):
            initial=1 if i<4 else 0; target=1 if i<6 else 0
            table.append({'application':app,'src_ip':'10.0.0.1' if i<6 else '10.0.0.2','window_start':w if i<6 else w2,'Target_alert':initial,'Target_refined':target,'label_source':'base' if initial else ('probe_refined_same_window' if target else 'suspicious_probe_only'),'suspicious_by_probe':1 if not initial else 0,'has_alert':initial,'alert_severity':initial*3,'event_count_window':4 if i<6 else 8,'total_bytes':10*(i+1),'constant':3,'category':'alpha' if i<6 else 'beta','partly_numeric':'oops' if i%3==0 else i})
        for name,rr in [('train.csv',table[:8]),('test.csv',table[8:]),('corr_leak_sample.csv',table)]: write_csv(base/'phase8'/name,rr,cols)
        transitions={'alert1_refined1':4,'alert0_refined1':2,'alert0_refined0':6}
        write_json(base/'phase8'/'export_summary.json',{'app':app,'target_column':'Target_refined','label_transition_counts':transitions,'phase8_label_diagnostics':{'suspicious_only_rows':6,'max_benign_conversion_pct':50,'phase8_guard_downgraded_rows':0}})
        write_json(base/'phase8'/'split_summary.json',{'label_transition_counts':transitions})
        write_json(base/'phase10'/'features_for_modeling.json',{'approved_numeric_features':features})
        (base/'phase11'/'modeling_features.txt').write_text('\n'.join(features)+'\n')
        write_json(base/'phase12'/'selected_features.json',{'MI':features[:2],'RFE':features[:2],'PCA_feature_columns':features})
        write_json(base/'phase12'/'feature_sets.json',{'PCA':{'feature_columns':features,'n_components':2}})
        write_json(base/'phase12'/'pca_meta.json',{'n_components':2,'cumulative_variance':.95})
        write_json(base/'phase12'/'summary.json',{'top_k':2})

class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(); cls.root=Path(cls.tmp.name); fixture(cls.root); cls.out=cls.root/'results'
    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()
    def call(self,script,*args,success=True):
        r=subprocess.run([sys.executable,str(PACKAGE/script),'--project-root',str(self.root),'--app','all','--out-dir',str(self.out),*args],capture_output=True,text=True)
        if success: self.assertEqual(r.returncode,0,r.stdout+'\n'+r.stderr)
        else: self.assertNotEqual(r.returncode,0,r.stdout)
        return r
    def test_01_resume_exact_counts(self):
        self.call('01_profile_raw_features.py','--max-rows','2','--checkpoint-rows','1')
        p=self.out/'http'/'01_profile'/'raw_profile.json'; self.assertEqual(json.loads(p.read_text())['status'],'partial')
        self.call('01_profile_raw_features.py','--resume','--checkpoint-rows','1')
        data=json.loads(p.read_text()); self.assertEqual(data['status'],'complete'); self.assertEqual(data['counts'],{'valid':3,'lines':6,'malformed':1,'blank':1,'non_object':1})
        self.assertEqual(data['fields']['/flow/bytes_toserver']['missing'],1)
        self.assertEqual(data['fields']['/flow/bytes_toserver']['numeric_mean'],20)
        self.assertAlmostEqual(data['fields']['/flow/bytes_toserver']['numeric_std_sample'],np.std([10,30],ddof=1))
        self.assertEqual(data['fields']['/http/value']['null'],1); self.assertEqual(data['fields']['/http/value']['top_values'][0]['count'],2)
        self.assertEqual(data['fields']['/a.b']['present'],1)
        self.assertEqual(data['fields']['/nested_array/0/name']['present'],1)
        self.assertEqual(data['fields']['/nested_array/1/name']['present'],1)
        self.call('01_profile_raw_features.py','--resume'); after=json.loads(p.read_text()); self.assertEqual(after['counts'],data['counts'])
        self.assertEqual(after['fields'],data['fields'])
    def test_02_correlations_and_filter(self):
        self.call('02_audit_correlation.py','--chunksize','3','--heatmap-rows','7')
        data=json.loads((self.out/'http'/'02_correlation'/'correlation_summary.json').read_text()); rows={r['feature']:r for r in data['correlations']}
        y=np.array([1]*6+[0]*6); x=np.arange(1,13)*10
        self.assertAlmostEqual(rows['total_bytes']['correlation'],np.corrcoef(x,y)[0,1],places=12)
        self.assertFalse(rows['has_alert']['kept_after_policy']); self.assertTrue(rows['event_count_window']['kept_after_policy'])
        self.assertEqual(rows['constant']['status'],'constant_feature'); self.assertIsNone(rows['constant']['correlation'])
        self.assertEqual(rows['category']['status'],'non_numeric_or_all_missing'); self.assertEqual(rows['partly_numeric']['missing_or_nonfinite_values'],4)
        self.assertEqual(data['heatmap']['sample_rows'],7)
        for name in ['top_correlation_before.png','top_correlation_after.png','heatmap_before.png','heatmap_after.png']: self.assertGreater((self.out/'http'/'02_correlation'/name).stat().st_size,1000)
        self.call('02_audit_correlation.py','--source','full','--chunksize','3','--missing','pairwise','--out-dir',str(self.root/'full'))
        full=json.loads((self.root/'full'/'http'/'02_correlation'/'correlation_summary.json').read_text()); part=next(r for r in full['correlations'] if r['feature']=='partly_numeric'); self.assertEqual(part['n_pairs'],8)
    def test_03_flow_contract(self):
        self.call('03_audit_feature_flow.py')
        d=json.loads((self.out/'http'/'03_feature_flow'/'feature_flow.json').read_text()); self.assertTrue(all(c['passed'] for c in d['checks']),d['checks'])
        self.assertEqual(d['overlapping_base_computed_names'],['total_bytes'])
        self.assertEqual(d['drop_policy']['guard_names_absent_from_export'],['absent_guard'])
        counts={s['stage']:s['count'] for s in d['stages']}; self.assertEqual(counts['Modeling input contract'],4); self.assertEqual(counts['MI selected'],2); self.assertEqual(counts['PCA output components'],2)
    def test_04_probing_recount_and_guard_detection(self):
        self.call('04_audit_probing.py','--verify-export','--chunksize','3')
        p=self.out/'http'/'04_probing'/'probing_audit.json'; d=json.loads(p.read_text()); self.assertFalse(d['finding_counts'],d['finding_counts']); self.assertTrue(all(c['passed'] for c in d['checks']),d['checks'])
        self.assertEqual(d['refinement']['target_changing_keys'],1); self.assertEqual(d['final_row_impact']['converted_benign_to_attack_rows'],2); self.assertEqual(d['final_row_impact']['converted_pct_of_initial_benign'],25)
        keypath=self.root/'work_test'/'apps'/'http'/'outputs'/'phase4'/'suspicious_keys.jsonl'; original=keypath.read_text(); rows=[json.loads(x) for x in original.splitlines()]; rows[0]['alert_support_count_window']=1; keypath.write_text('\n'.join(json.dumps(x) for x in rows)+'\n')
        try:
            self.call('04_audit_probing.py','--out-dir',str(self.root/'bad'))
            bad=json.loads((self.root/'bad'/'http'/'04_probing'/'probing_audit.json').read_text()); self.assertEqual(bad['status'],'needs_review'); self.assertIn('conversion_below_minimum_alert_support',bad['finding_counts'])
        finally: keypath.write_text(original)
    def test_05_ambiguous_and_invalid_inputs(self):
        self.call('02_audit_correlation.py','--outputs-dir',str(self.root/'work_test'/'apps'/'http'/'outputs'),success=False)
        self.call('02_audit_correlation.py','--target','missing',success=False)

if __name__=='__main__': unittest.main(verbosity=2)
