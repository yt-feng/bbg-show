import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from restore_show_plan import COMMENTARY_VERSION, check_origin, restore, restore_scheduled, verify_timed_captions


class ShowPlanRecoveryTests(unittest.TestCase):
    def test_schedule_uses_verified_plan_with_least_outstanding_commentary(self):
        repo, date = "owner/show", "2026-12-24"
        identity = dict(identity_version=1, show_date=date, show_type="china", canonical_url="https://example.org",
                        asset_id="unique", manifest_title="", manifest_show_name="", duration=600,
                        word_count=1000, transcript_sha256="abc", transcript_simhash="0"*32)
        speakers = dict(show_date=date, selection_status="selected", max_speakers=3, speakers=[{"speaker": "Guest"}])
        segments = [dict(start=n*30, end=n*30+30, text=" ".join(f"word{n}_{i}" for i in range(80))) for n in range(2)]
        card = dict(start=0, end=30, spoken_anchor="word0_0 word0_1", comment_highlights=["当地工厂", "售后费用"],
                    comment="嘉宾谈到在海外设厂，还要建设分销网络和售后服务。"
                            "把产品发到海外便能确认一笔出口，但当地工厂要承担固定成本，分销商需要备货，维修也要配件和人员，售后开支往往在销售之后才兑现。"
                            "如果同一批海外客户愿意复购，维修响应也能留住经销商，才有理由把这部分增长看作经营能力的变化。核验时可以对照海外收入和售后费用。")
        runs, archives, artifacts, downloads = {}, {}, [], []

        def candidate(i, ready, *, event="schedule", asset="unique", **metadata):
            run = dict(id=i, repository=dict(full_name=repo), head_repository=dict(full_name=repo),
                       path=".github/workflows/daily-china-show.yml", head_branch="main", head_sha="aaa",
                       event=event, status="completed", conclusion="failure")
            runs[i] = run
            clips = [dict(start=s["start"], end=s["end"], daily_speaker_index=1, subtitles=[dict(s, en=s["text"])],
                          kc_commentary=dict(version=COMMENTARY_VERSION, status="ready",
                                             cards=[dict(card, spoken_anchor=s["text"][:15])] if n < ready else []))
                     for n, s in enumerate(segments)]
            data = io.BytesIO()
            with ZipFile(data, "w") as bundle:
                plan = dict(show_date=date, planning_status="planned", clips=clips, origin=i)
                for name, value in (("speakers", speakers), ("highlight_plan", plan),
                                    ("source_identity", dict(identity, asset_id=asset))):
                    bundle.writestr("work/daily/" + name + ".json", json.dumps(value))
            archives[i] = data.getvalue()
            artifacts.append(dict(id=i, name=f"show-recovery-{date}-{i}", expired=False,
                                  digest="sha256:" + hashlib.sha256(archives[i]).hexdigest(),
                                  workflow_run=dict(id=i, head_branch="main", head_sha="aaa"),
                                  size_in_bytes=len(archives[i])) | metadata)

        def api(path, archive=None):
            if path.endswith("artifacts?per_page=100"):
                return {"artifacts": artifacts}
            if archive is None:
                return runs[int(path.split("/")[-1])]
            i = int(path.split("/")[-2])
            downloads.append(i)
            archive.write(archives[i])

        candidate(1, 2, event="workflow_dispatch")
        candidate(2, 2, size_in_bytes=90_000_000)
        candidate(3, 2, expired=True)
        candidate(4, 2, asset="other")
        candidate(5, 2, digest="sha256:" + "0" * 64)
        candidate(6, 0)  # Advertises ready, but neither clip has a valid card.
        candidate(7, 1)
        with tempfile.TemporaryDirectory() as folder:
            daily = Path(folder)
            (daily / "source_identity.json").write_text(json.dumps(identity))
            (daily / "transcript.json").write_text(json.dumps(dict(segments=segments)))
            env_file = daily / "env"
            env = dict(GITHUB_ENV=str(env_file), GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="schedule",
                       REPAIR_FAILED_SPEAKERS="false", MAX_SPEAKERS="3", CLIPS_PER_SPEAKER="5")
            with patch.dict(os.environ, env), patch("restore_show_plan.github_get", side_effect=api) as fetch:
                for change in (dict(MAX_SPEAKERS="2"), dict(CLIPS_PER_SPEAKER="4"), dict(REPAIR_FAILED_SPEAKERS="true"),
                               dict(GITHUB_REF="refs/heads/dev"), dict(GITHUB_EVENT_NAME="workflow_dispatch")):
                    with self.subTest(change=change), patch.dict(os.environ, change):
                        restore_scheduled(repo, date, daily)
                fetch.assert_not_called()
                restore_scheduled(repo, "2026-12-23", daily)
                self.assertFalse(env_file.exists())
                self.assertFalse((daily / "highlight_plan.json").exists())
                restore_scheduled(repo, date, daily)
                self.assertEqual(downloads, [4, 5, 6, 7])
                self.assertEqual(env_file.read_text(), "RECOVER_ARTIFACT_ID=7\n")
                self.assertEqual(json.loads((daily / "highlight_plan.json").read_text())["origin"], 7)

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
