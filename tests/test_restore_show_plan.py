import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import textwrap
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from restore_show_plan import check_origin, restore, verify_timed_captions


class ShowPlanRecoveryTests(unittest.TestCase):
    def test_show_render_keeps_but_does_not_count_ark_assets(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/daily-china-show.yml").read_text()
        render = workflow.split("- name: Render KC Desktop clips", 1)[1].split("run: |\n", 1)[1]
        prepare = textwrap.dedent(render.split("          python tools/render_clips_linux.py", 1)[0])
        verify = workflow.split("- name: Verify rendered clips", 1)[1].split("run: |\n", 1)[1]
        verify = textwrap.dedent(verify.split("\n      - name:", 1)[0])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            nested = root / "ark-invest" / "delivered.mp4"
            nested.parent.mkdir()
            nested.write_bytes(b"ark")
            (root / "partial.mp4").touch()
            env = dict(OUTPUT_DIR=folder, REPAIR_FAILED_SPEAKERS="false")
            subprocess.run(["bash", "-ec", prepare], env=env, check=True)
            self.assertEqual(nested.read_bytes(), b"ark")
            self.assertFalse((root / "partial.mp4").exists())
            result = subprocess.run(["bash", "-ec", verify], env=env, capture_output=True)
            self.assertEqual(result.returncode, 1)
            (root / "show.mp4").write_bytes(b"show")
            subprocess.run(["bash", "-ec", verify], env=env, check=True, capture_output=True)

    def test_only_pinned_failed_main_show_runs(self):
        repo = "owner/show"
        run = dict(id=80, repository=dict(full_name=repo), head_repository=dict(full_name=repo),
                   path=".github/workflows/daily-china-show.yml", head_branch="main", head_sha="aaa",
                   event="workflow_dispatch", status="completed", conclusion="failure")
        artifact = dict(id=30, name="show-recovery-2026-12-11-80", expired=False, digest="sha256:" + "a" * 64,
                        workflow_run=dict(id=80, head_branch="main", head_sha="aaa"))
        check_origin(artifact, run, repo, "30", "2026-12-11")
        for change in (dict(head_repository=dict(full_name="other/show")), dict(head_branch="dev"),
                       dict(head_sha="bbb"), dict(path=".github/workflows/other.yml"), dict(event="pull_request"),
                       dict(status="in_progress"), dict(conclusion="success"), dict(id=81)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_origin(artifact, dict(run, **change), repo, "30", "2026-12-11")
        for change in (dict(id=31), dict(expired=True), dict(name="show-recovery-2026-12-10-80"),
                       dict(digest=""), dict(workflow_run=dict(artifact["workflow_run"], head_branch="dev"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_origin(dict(artifact, **change), run, repo, "30", "2026-12-11")

    def test_every_saved_window_needs_matching_phrases_in_order(self):
        words = [f"word{i}" for i in range(180)]
        clips = [dict(start=i * 60, end=i * 60 + 30, subtitles=[dict(en=" ".join(words[i*90:(i+1)*90]))])
                 for i in range(2)]
        segments = [dict(start=i * 60 + j * 10, end=i * 60 + j * 10 + 10,
                         text=" ".join(words[i*90+j*30:i*90+(j+1)*30]))
                    for i in range(2) for j in range(3)]
        # Different cue boundaries and a handful of alternate words are fine.
        segments[1]["text"] = segments[1]["text"].replace("word42", "alternate")
        verify_timed_captions(clips, {"segments": segments})
        for changed in ([dict(s, start=s["start"]+80, end=s["end"]+80) for s in segments],
                        segments[:4] + [dict(segments[4], text="unrelated " * 20 + " ".join(words[140:150]))] + segments[5:],
                        segments[:3] + [dict(s, text=" ".join(reversed(s["text"].split()))) for s in segments[3:]]):
            with self.subTest(), self.assertRaises(ValueError):
                verify_timed_captions(clips, {"segments": changed})

    def test_only_plan_and_speakers_restored_after_integrity_and_source_checks(self):
        date = "2026-12-11"
        identity = dict(identity_version=1, show_date=date, show_type="china", canonical_url="https://example.org",
                        asset_id="unique", manifest_title="", manifest_show_name="", duration=600,
                        word_count=1000, transcript_sha256="abc", transcript_simhash="0"*32)
        text = " ".join(f"phrase{i}" for i in range(80))
        plan = dict(show_date=date, planning_status="planned", clips=[
            dict(start=10, end=50, subtitles=[dict(en=text)])])
        speakers = dict(show_date=date, selection_status="selected", speakers=["Guest"])
        data = io.BytesIO()
        with ZipFile(data, "w") as archive:
            for name, value in (("speakers", speakers), ("highlight_plan", plan), ("source_identity", identity)):
                archive.writestr("work/daily/" + name + ".json", json.dumps(value))
            archive.writestr("work/daily/transcript.json", "ignore unrelated files")
        digest = "sha256:" + hashlib.sha256(data.getvalue()).hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            daily = Path(folder)
            source = daily / "source_identity.json"
            transcript = daily / "transcript.json"
            transcript.write_text('{"segments": []}')
            for changed in (dict(asset_id="other"), dict(duration=610), dict(canonical_url="other"),
                            dict(transcript_sha256="xyz", transcript_simhash="f"*32)):
                source.write_text(json.dumps(dict(identity, **changed)))
                with self.subTest(changed=changed), self.assertRaises(ValueError):
                    restore(data, digest, date, daily)
            source.write_text(json.dumps(dict(identity, duration=610, transcript_sha256="new")))
            original = json.dumps({"segments": [dict(start=10, end=50, text=text)]})
            transcript.write_text(original)
            with self.assertRaisesRegex(ValueError, "digest"):
                restore(data, "sha256:" + "0"*64, date, daily)
            self.assertEqual(set(daily.iterdir()), {source, transcript})
            restore(data, digest, date, daily)
            self.assertEqual(json.loads((daily / "highlight_plan.json").read_text()), plan)
            self.assertEqual(json.loads((daily / "speakers.json").read_text()), speakers)
            self.assertEqual(transcript.read_text(), original)
