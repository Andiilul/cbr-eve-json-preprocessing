import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cbr.config import LabelingConfig, create_default_large_config
from cbr.labeling import PROBING_FEATURES, read_existing_label
from cbr.phases.phase8_export_dataset import run_phase8
from cbr.phases.phase5_feature_engineering import run_phase5

class LabelModes(unittest.TestCase):
    def config(self, root, existing=True):
        c = create_default_large_config()
        c.storage.internal_work_root = root / "work"
        c.storage.archive_output_dir = root / "outputs"
        c.phases.phase3 = not existing
        c.phases.phase4 = not existing
        if existing:
            c.labeling = LabelingConfig(mode="existing_labels", input_field="metadata.label",
                value_map={"benign": 0, "attack": 1}, include_probing_features=False)
        c.validate()
        return c

    def events(self):
        # Deliberately contradict alert evidence to test preservation of supplied labels.
        return [dict(timestamp=f"2026-01-01T00:{i:02d}:00Z", src_ip=f"10.0.0.{i+1}",
                     dest_ip="192.0.2.1", event_type="alert" if i % 2 == 0 else "ssh",
                     app_proto="ssh", metadata={"label": "benign" if i % 2 == 0 else "attack"},
                     flow={"pkts_toserver": 2, "bytes_toserver": 100}) for i in range(20)]

    def export(self, root, cfg, events):
        source = root / "eve_ssh.jsonl"
        source.write_text("".join(json.dumps(e)+"\n" for e in events), encoding="utf-8")
        directory = root / "work/apps/ssh/outputs/phase8"
        result = run_phase8(cfg=cfg, app="ssh", app_input_path=source, phase_dir=directory)
        rows=[]
        for name in ("train.csv", "test.csv"):
            with (directory/name).open(encoding="utf-8", newline="") as f:
                rows.extend(csv.DictReader(f))
        return result, rows, directory

    def test_existing_labels_override_alerts_and_ignore_stale_files(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); cfg=self.config(root)
            for phase, name in [(3,"phase3_ssh_probe_features.jsonl"),(4,"phase4_ssh_suspicious_keys.jsonl")]:
                directory=root/f"work/apps/ssh/outputs/phase{phase}"
                directory.mkdir(parents=True)
                (directory/name).write_text("invalid stale data must never be read",encoding="utf-8")
            summary, rows, directory=self.export(root,cfg,self.events())
            self.assertEqual(len(rows),20)
            for row in rows:
                self.assertNotEqual(int(row["Target"]),int(row["Target_alert"]))
                self.assertEqual(row["Target"],row["Target_refined"])
                self.assertEqual(row["label_source"],"existing_labels")
                self.assertFalse(PROBING_FEATURES.intersection(row))
            self.assertIsNone(summary["input"]["phase3_probe_features"])
            self.assertIsNone(summary["input"]["phase4_suspicious_keys"])
            self.assertFalse(summary["phase8_label_diagnostics"]["conversion_limit_exceeded"])
            self.assertEqual(summary["phase8_label_diagnostics"]["no_alert_refined_to_attack_rows"],0)
            self.assertEqual(summary["labeling"]["mode"],"existing_labels")

    def test_missing_and_unknown_labels_fail_export(self):
        for value in [None,"unknown"]:
            with self.subTest(value=value), tempfile.TemporaryDirectory() as d:
                root=Path(d); cfg=self.config(root); events=self.events()
                if value is None: events[0].pop("metadata")
                else: events[0]["metadata"]["label"]=value
                with self.assertRaisesRegex(ValueError,"label.*line 1"):
                    self.export(root,cfg,events)

    def test_legacy_and_disabled_phase_contract(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); cfg=self.config(root,existing=False)
            summary,rows,_=self.export(root,cfg,self.events())
            self.assertTrue(all(row["Target"]==row["Target_alert"] for row in rows))
            self.assertTrue(PROBING_FEATURES.issubset(rows[0]))
            cfg.phases.phase3=False; cfg.phases.phase4=False
            summary,rows,_=self.export(root,cfg,self.events())
            self.assertFalse(PROBING_FEATURES.intersection(rows[0]))
            self.assertIsNone(summary["input"]["phase4_suspicious_keys"])

    def test_manifest_omits_unavailable_probing_features(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); cfg=self.config(root)
            source=root/"input.jsonl";source.write_text(json.dumps(self.events()[0])+"\n")
            directory=root/"work/apps/ssh/outputs/phase5"
            run_phase5(cfg=cfg,app="ssh",app_input_path=source,phase_dir=directory)
            manifest=json.loads((directory/"feature_manifest.json").read_text())
            self.assertFalse(PROBING_FEATURES.intersection(s["name"] for s in manifest["feature_specs"]))
            self.assertFalse(manifest["join_requirements"]["phase3_probe_features"]["required"])
            self.assertFalse(manifest["join_requirements"]["phase4_suspicious_keys"]["required"])

    def test_existing_labels_flow_through_engineering_and_selection(self):
        from cbr.phases.phase6_computed_features import run_phase6
        from cbr.phases.phase7_cleaning import run_phase7
        from cbr.phases.phase10_correlation_leakage import run_phase10
        from cbr.phases.phase11_modeling_split import run_phase11
        from cbr.phases.phase12_fs import run_phase12
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); cfg=self.config(root)
            source=root/"input.jsonl"
            events=self.events()
            for i,event in enumerate(events):
                event["flow"]["bytes_toserver"] = 100 + (i * 17) % 29
                event["flow"]["pkts_toserver"] = 2 + (i * 7) % 5
                event["src_port"] = 10000 + (i * 13) % 37
                event["timestamp"] = f"2026-01-01T{i:02d}:00:00Z"
            source.write_text("".join(json.dumps(e)+"\n" for e in events),encoding="utf-8")
            base=root/"work/apps/ssh/outputs"
            for number,runner in [(5,run_phase5),(6,run_phase6),(7,run_phase7)]:
                runner(cfg=cfg,app="ssh",app_input_path=source,phase_dir=base/f"phase{number}")
            self.export(root,cfg,events)
            for number,runner in [(10,run_phase10),(11,run_phase11),(12,run_phase12)]:
                runner(cfg=cfg,app="ssh",app_input_path=source,phase_dir=base/f"phase{number}")
            selected=json.loads((base/"phase12/selected_features.json").read_text())
            self.assertEqual(selected["status"],"completed", selected)
            self.assertTrue(selected["MI"])
            self.assertTrue(selected["RFE"])
            self.assertFalse(PROBING_FEATURES.intersection(selected["MI"]+selected["RFE"]))
            self.assertNotIn("metadata.label",selected["MI"]+selected["RFE"])

    def test_mapping_and_configuration_validation(self):
        c=create_default_large_config()
        enabled = c.enabled_phases()
        self.assertFalse(enabled["phase3"])
        self.assertFalse(enabled["phase4"])
        self.assertTrue(all(value for name, value in enabled.items() if name not in {"phase3", "phase4"}))
        c.labeling=LabelingConfig(mode="existing_labels",input_field="label",value_map={"false":0,"true":1})
        c.phases.phase4=True
        with self.assertRaisesRegex(ValueError,"phase4=False"): c.validate()
        c.phases.phase4=False;c.validate()
        self.assertEqual(read_existing_label({"label":True},c,line_number=1),1)
        c.labeling.input_field="metadata.label"
        self.assertEqual(read_existing_label({"metadata.label":False},c,line_number=1),0)
        for mapping in [{"a":2},{"a":True},{"A":0,"a":1}]:
            with self.assertRaises(ValueError): LabelingConfig(value_map=mapping).validate()

if __name__=="__main__": unittest.main()
