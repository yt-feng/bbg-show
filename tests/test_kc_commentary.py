import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_commentary as kc
from render_clips_linux import commentary_gaps


class KCCommentaryTests(unittest.TestCase):
    def test_alignment_with_absolute_and_relative_subtitle_times(self):
        clip = {"start": 90, "end": 127, "subtitles": [
            {"start": 90, "end": 110, "en": "first"},
            {"relative_start": 20, "relative_end": 37, "zh": "第二句"},
        ]}
        windows = kc.commentary_windows(clip)
        self.assertEqual([(w["start"], w["end"], w["dialogue"]) for w in windows],
                         [(0, 20, "first"), (20, 37, "第二句")])

    def test_editor_sections_follow_subtitle_numbers_and_reading_time(self):
        starts = [0, 6, 12, 22, 29, 40, 48, 56, 62, 70, 78]
        ends = starts[1:] + [88]
        clip = {"start": 100, "end": 188, "subtitles": [
            {"relative_start": a, "relative_end": b, "en": f"cue {n}"}
            for n, (a, b) in enumerate(zip(starts, ends), 1)
        ]}
        windows = kc.commentary_windows(clip, [4, 6, 8, 10])
        self.assertEqual([w["start"] for w in windows], [0, 22, 40, 56, 70])
        self.assertEqual(windows[0]["dialogue"], "cue 1 cue 2 cue 3")
        self.assertGreater(windows[0]["reading_target"], windows[3]["reading_target"])
        for invalid in ([2, 6, 8], [6, 4], [4, 99], [4, 4], [True]):
            self.assertEqual(kc.commentary_windows(clip, invalid), kc.commentary_windows(clip))

    def test_missing_or_fabricated_citation_is_rejected(self):
        window = [{"index": 1, "start": 0, "end": 18}]
        analysis = "对本来就打算等会员上线的观众来说，影院如果要卖出这张票，就得给他们一个今天就出门的理由。"
        source = {"id": "S1", "passage": "The film streams on November 18."}
        extractions = {"facts": [
            {"excerpt_id": "S2.1", "window_index": 1, "zh": "这部电影十一月十八日上线"},
            {"excerpt_id": "S1.1", "window_index": 1, "zh": "这部电影十一月十八日上线"},
        ]}
        with patch.object(kc, "request_deepseek_json", return_value=extractions):
            facts = kc.verified_facts("abc", "电影", window, [source], "2026-11-29")
        self.assertEqual(len(facts), 1)
        item = {"index": 1, "observation": "不应覆盖来源", "analysis": analysis}
        card = kc.validate_cards({"cards": [item]}, window, facts)[0]
        self.assertEqual(card["evidence"][0]["quote"], source["passage"])
        self.assertTrue(card["comment"].startswith("这部电影十一月十八日上线。"))
        self.assertIn(card["evidence"][0]["claim"], card["comment"])
        item["analysis"] = facts[0]["claim"] + "。" + analysis
        enriched = kc.validate_cards({"cards": [item]}, window, facts)[0]
        self.assertEqual(enriched["comment"].count(facts[0]["claim"]), 1)
        item.update(use_fact=False, observation="节目提到，首映窗口越来越短", analysis=analysis)
        card = kc.validate_cards({"cards": [item]}, window, facts)[0]
        self.assertFalse(card["evidence"])
        self.assertTrue(card["comment"].startswith(item["observation"]))

    def test_discussion_of_a_choice_does_not_declare_a_private_motive(self):
        window = [{"index": 1, "start": 0, "end": 18}]
        item = {"index": 1, "observation": "片方先安排了小范围放映。",
                "analysis": "这说明片方压根没打算靠票房回本，宣传带动的会员收入才是重点。"}
        with self.assertRaisesRegex(ValueError, "private motive"):
            kc.validate_cards({"cards": [item]}, window, [])
        item["analysis"] = "承接45天这个数字，观众等待期间会根据实际票价和上网日期来判断什么时候看。"
        with self.assertRaisesRegex(ValueError, "editing instructions"):
            kc.validate_cards({"cards": [item]}, window, [])

    def test_past_announcement_is_framed_as_a_plan_not_a_future_event(self):
        claim = "《马登》将于11月18日上线"
        self.assertEqual(kc.dated_source_claim(claim, "2026-11-29"), "按当时公布的安排，《马登》于11月18日上线")
        self.assertEqual(kc.dated_source_claim(claim, "2026-11-01"), claim)

    def test_partial_plan_only_fills_uncovered_subtitle_times(self):
        cards = [{"start": 0, "end": 17}, {"start": 34, "end": 51}]
        self.assertEqual(commentary_gaps(15, 39, cards), [(17, 34)])
        self.assertEqual(commentary_gaps(4, 9, cards), [])
        self.assertEqual(commentary_gaps(55, 60, cards), [(55, 60)])

    def test_repair_preserves_accepted_cards_and_reuses_valid_draft(self):
        clip = {"title": "影院", "start": 0, "end": 34, "subtitles": [
            {"start": 0, "end": 17, "en": "The release window is shrinking."},
            {"start": 17, "end": 34, "en": "Cinema tickets still cost money."},
        ]}
        first = {"index": 1, "observation": "节目提到影院的独占窗口正在缩短。",
                 "analysis": "这可能让原本就想在家看片的观众少去一次影院，片方要算的是少卖一张票能换来多少新会员。"}
        second = {"index": 2, "observation": "受访者谈到家庭观众会考虑周末的票价。",
                  "analysis": "想带孩子看电影的一家人更可能对比出门的总成本，愿不愿多付这笔钱要看大银幕体验。"}
        draft = {"cards": [first, second]}
        partial = {"cards": [first, {"index": 2, "analysis": ""}]}
        with patch.object(kc, "search_sources", return_value=[]), patch.object(
                kc, "request_deepseek_json", side_effect=[{"query": "cinema"}, draft, partial, {"cards": []}]):
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["status"], "ready")
        self.assertEqual([c["copy_stage"] for c in result["cards"]], ["reviewed", "validated_draft"])
        with patch.object(kc, "search_sources", return_value=[]), patch.object(
                kc, "request_deepseek_json", side_effect=[{"query": "cinema"}, partial, partial, {"cards": []}]):
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["status"], "partial")
        self.assertEqual([(c["start"], c["end"]) for c in result["cards"]], [(0, 17)])

    def test_long_card_keeps_its_specific_consequence_when_shortening_a_draft(self):
        window = [{"index": 1, "start": 0, "end": 20}]
        item = {"index": 1, "observation": "受访者谈到观众习惯会改变发行安排。",
                "analysis": "在家点开和专程出门是两种决定，片方能先拿到一些初步反馈。"}
        with self.assertRaisesRegex(ValueError, "follow_through"):
            kc.validate_cards({"cards": [item]}, window, [])
        item["analysis"] += "有些人能在周末找出时间，也有人要等到假期才方便安排，这两群人的等待成本并不相同。" * 2
        item["follow_through"] = "如果播放量增加而预售票纹丝不动，片方就有理由重新核算加场的代价。"
        card = kc.validate_cards({"cards": [item]}, window, [])[0]
        self.assertTrue(card["comment"].endswith(item["follow_through"]))
        self.assertNotIn(item["analysis"], card["comment"])

    def test_issuer_domain_is_kept_when_a_long_lookup_is_shortened(self):
        query = kc.focused_query("release window " * 18 + "site:secondary.example", "press.studio.example")
        self.assertTrue(query.startswith("site:press.studio.example "))
        self.assertNotIn("site:secondary.example", query)
        self.assertLessEqual(len(query), 128)
        self.assertEqual(kc.focused_query("measure ticket sales", ""), "measure ticket sales")

    def test_refreshes_earlier_comments_once_and_keeps_old_cards_if_incomplete(self):
        old = {"status": "ready", "cards": [{"comment": "旧版完整内容"}]}
        clip = {"kc_commentary": old}
        fresh = {"version": kc.COMMENTARY_VERSION, "status": "ready", "cards": [{"comment": "新版完整内容"}]}
        with patch.dict(kc.os.environ, {"DEEPSEEK_API_KEY": "test"}), patch.object(
                kc, "write_commentary", side_effect=[{"status": "partial", "cards": []}, fresh]) as generate:
            kc.add_kc_commentary({"clips": [clip]})
            self.assertIs(clip["kc_commentary"], old)
            kc.add_kc_commentary({"clips": [clip]})
            kc.add_kc_commentary({"clips": [clip]})
            self.assertIs(clip["kc_commentary"], fresh)
            self.assertEqual(generate.call_count, 2)

    def test_distinct_searches_share_unique_source_ids_and_duplicate_urls_once(self):
        clip = {"title": "影院", "start": 0, "end": 25,
                "subtitles": [{"start": 0, "end": 25, "en": "The release windows have changed."}]}
        primary = {"id": "S1", "url": "https://studio.example/release", "title": "Issuer", "passage": "first"}
        mechanism = {"id": "S1", "url": "https://cinema.example/data", "title": "Ticket data", "passage": "second"}
        analysis = "独占期缩短之后，想马上知道结局的观众可能仍会抢首映，周末只想消遣的人却更愿意等到在家也能看。"
        output = {"cards": [{"index": 1, "observation": "主持人提到新片的发行时间变了。", "analysis": analysis,
                             "follow_through": "两种人看上了同一部电影，但只有前一种人愿意为少等几天单独付钱。"}]}
        with patch.object(kc, "search_sources", side_effect=[[primary], [primary, mechanism]]) as search, patch.object(
                kc, "verified_facts", return_value=[]) as facts, patch.object(kc, "request_deepseek_json",
                side_effect=[{"query": "issuer", "context_query": "ticket reports"}, output, output]):
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(search.call_count, 2)
        self.assertEqual([s["scope"] for s in facts.call_args.args[3]], ["subject", "context"])
        self.assertEqual([(s["id"], s["url"]) for s in facts.call_args.args[3]],
                         [("S1", primary["url"]), ("S2", mechanism["url"])])
        self.assertEqual(result["status"], "ready")
        self.assertIn(output["cards"][0]["follow_through"], result["cards"][0]["comment"])

    def test_search_failure_can_produce_transcript_only_cards(self):
        clip = {"title": "院线窗口期", "start": 300, "end": 318,
                "subtitles": [{"start": 300, "end": 318, "en": "The release window has shrunk."}]}
        response = {"cards": [{"index": 1, "observation": "等一部片在家上线，以前可能要花几个月。",
                               "analysis": "要是等待时间缩短，原本犹豫要不要出门的一家人，就有理由把票钱留给更想看的下一部片。", "evidence": []}]}
        with patch.object(kc, "search_sources", side_effect=TimeoutError), patch.object(
                kc, "request_deepseek_json", side_effect=[{"query": "cinema window"}, response, response]):
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["search_status"], "unavailable")
        self.assertEqual(result["sources"], [])
        self.assertEqual(result["cards"][0]["end"], 18)


if __name__ == "__main__":
    unittest.main()
