import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_commentary as kc
from tempfile import TemporaryDirectory
import render_clips_linux as renderer


class KCCommentaryTests(unittest.TestCase):
    def test_incomplete_recovery_retries_once_with_the_cards_already_validated(self):
        unavailable = {"status": "unavailable", "cards": []}
        partial = {"status": "partial", "cards": [{"start": 0, "end": 30}]}
        for first in (partial, unavailable):
            with self.subTest(status=first["status"]):
                clip = {"start": 0, "end": 60, "subtitles": []}
                with patch.dict(kc.os.environ, {"DEEPSEEK_API_KEY": "test"}), patch.object(
                        kc, "write_commentary", return_value=unavailable) as write, patch.object(
                        kc, "recover_transcript_windows", side_effect=[first, first]) as recover:
                    kc.add_kc_commentary({"clips": [clip]})
                write.assert_called_once()
                self.assertEqual(recover.call_count, 2)
                self.assertIs(recover.call_args_list[0].args[2], unavailable)
                self.assertIs(recover.call_args_list[1].args[2], first)
                self.assertIs(clip["kc_commentary"], first)

    def test_final_overseas_distribution_window_recovers_its_antecedent_and_local_evidence(self):
        previous = "今年亚洲上市公司海外收入和利润的差别，不同于过去靠降价卖出更多产品。"
        action = "这次不同，不再是单纯的出口故事，而是设立工厂"
        distribution = "建立分销网络，甚至常常建立售后服务"
        clip = {"title":"中国企业出海，这次有何不同？", "speaker":"Jain Huang", "start":1656, "end":1773.1,
                "subtitles": [{"relative_start":0, "relative_end":58.55, "zh":"当初出口热潮时利润并未同比例增长。"},
                              {"relative_start":58.55, "relative_end":88.16, "zh":previous},
                              {"relative_start":88.16, "relative_end":96.5, "zh":action},
                              {"relative_start":96.5, "relative_end":104.5, "zh":distribution},
                              {"relative_start":104.5, "relative_end":117.1, "zh":"在全球市场，也进入许多全球南方国家。"}]}
        raw = {"index":1,"observation":"黄洁谈到在海外设厂，还要建设分销网络和售后服务。",
               "analysis":"把产品发到海外便能确认一笔出口，但当地工厂要承担固定成本，分销商需要备货，维修也要配件和人员，售后开支往往在销售之后才兑现。",
               "follow_through":"如果同一批海外客户愿意复购，维修响应也能留住经销商，才有理由把这部分增长看作经营能力的变化；核验时可以对照海外收入和售后费用，而不是只数出货量。",
               "quote_index":2, "comment_highlights":["当地工厂","售后费用"]}
        old_card = {"start":0,"end":29.275,"comment":raw["observation"]+raw["analysis"]+raw["follow_through"],
                    "comment_highlights":raw["comment_highlights"],"evidence":[]}
        old = [dict(old_card,start=a,end=b,spoken_anchor=anchor)
               for a,b,anchor in ((0,29.275,"出口热潮时利润并未同比例增长"),(29.275,58.55,"当初出口热潮时"),
                                  (58.55,88.16,"收入和利润的差别"))]
        for i,lead in enumerate(("出口规模与利润未必同步，主持人问两者的落差。","境内需求和价格一起变化，出口额未必反映盈利。","亚洲企业海外收入和利润占比，不能当成同一种口径。")):
            old[i]["comment"] = lead + raw["analysis"] + raw["follow_through"]
        clip["kc_commentary"] = {"version":kc.COMMENTARY_VERSION,"status":"partial","cards":old}
        with patch.dict(kc.os.environ,{"DEEPSEEK_API_KEY":"test"}), patch.object(kc,"write_commentary") as full, patch.object(
                kc,"request_deepseek_json",return_value=raw) as single:
            kc.add_kc_commentary({"clips":[clip]})
        full.assert_not_called()
        self.assertEqual(single.call_count,1)
        payload = json.loads(single.call_args.args[2].rsplit("\n",1)[1])
        self.assertIn(previous,payload["window"]["previous_dialogue"])
        self.assertIn(distribution,payload["window"]["dialogue"])
        self.assertEqual(payload["speaker"],"Jain Huang")
        self.assertEqual(kc.editorial_problem(clip),"")
        cards = clip["kc_commentary"]["cards"]
        self.assertEqual([c["comment"] for c in cards[:-1]], [c["comment"] for c in old])
        self.assertEqual((cards[-1]["start"],cards[-1]["end"],cards[-1]["spoken_anchor"]),(88.16,117.1,distribution))

    def test_strict_renderer_rejects_a_partial_or_falsely_ready_plan_and_no_template_can_fill_it(self):
        clip = {"start":0,"end":30,"subtitles":[{"start":0,"end":30,"zh":"这次不同，是因为公司在海外设厂。","zh_highlights":["这次不同"]}],
                "subtitle_comments":[{"subtitle_index":1,"comment":"KC评论：盯住这次不同这个信号"}]}
        self.assertEqual(renderer.subtitle_comment_map(clip), {})
        sharp = {"start":0,"end":30,"comment":"KC评论：盯住这次不同这个信号","spoken_anchor":"因为公司在海外设厂","comment_highlights":["这次不同","信号"]}
        self.assertTrue(kc.editorial_problem(clip,{"status":"ready","cards":[sharp]}))
        self.assertTrue(kc.editorial_problem(clip,{"status":"partial","cards":[sharp]}))
        no_end = dict(sharp,start=2)
        self.assertIn("gap",kc.editorial_problem(clip,{"status":"ready","cards":[no_end]}))

    def test_anchor_comes_from_current_cue_despite_asr_punctuation(self):
        local = "This time it’s different: they set up factories, distribution and after-sales service."
        saved = kc.transcript_anchor({"dialogue":local}, "they set up factories distribution and after sales service")
        self.assertIn(saved, local)
        self.assertIn("factories", saved)
        self.assertEqual(kc.transcript_anchor({"dialogue":local}, "the lender sold its securities business"), "")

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
        windows = kc.commentary_windows(clip, [5, 9])
        self.assertEqual([w["start"] for w in windows], [0, 29, 62])
        self.assertEqual(windows[0]["dialogue"], "cue 1 cue 2 cue 3 cue 4")
        self.assertGreater(windows[1]["reading_target"], windows[0]["reading_target"])
        for invalid in ([4, 6, 8, 10], [2, 6, 8], [6, 4], [4, 99], [4, 4], [True]):
            self.assertEqual(kc.commentary_windows(clip, invalid), kc.commentary_windows(clip))

    def test_real_episode_boundaries_support_three_developed_arguments(self):
        starts = [0, 10.06, 21.5, 30.06, 39.66, 50.14, 59.18, 67.34, 77.26, 86.7]
        clip = {"start": 606.4, "end": 697.7, "subtitles": [
            {"relative_start": a, "relative_end": b, "en": f"cue {n}"}
            for n, (a, b) in enumerate(zip(starts, starts[1:] + [91.3]), 1)]}
        windows = kc.commentary_windows(clip)
        self.assertEqual([w["start"] for w in windows], [0, 30.06, 59.18])
        self.assertTrue(all(140 <= w["reading_min"] <= w["reading_target"] <= 180 for w in windows))
        short = {"index": 1, "observation": "影院和平台争的是观众的时间。",
                 "analysis": "家里已经开通会员的一家人，多等一周就能一起看同一部电影。",
                 "follow_through": "首周票房也会受排片数量影响，单看占比还分不清观众是赶时间还是喜欢电影。"}
        with self.assertRaisesRegex(ValueError, "character units"):
            kc.validate_cards({"cards": [short]}, windows[:1], [])

    def test_attention_alone_cannot_establish_subscription_growth_or_sole_objective(self):
        evidence = "The movie might appeal to fans during the football season."
        for overreach in (
            "观看集中在开赛前后，说明它承担的是平台拉新，院线票房只是附带结果。",
            "比赛日影片的点击格外集中。这说明片子能带来新会员。",
            "观看量上升不能证明老会员更爱看，却说明这部电影确实带来了新会员。",
            "观看高峰说明这部电影带来了新会员，还要核对开户来源。",
            "播放峰值说明，新增会员肯定因此大增，还要另外核对开户来源。",
            "球迷不能错过比赛形成的观看峰值足以说明平台新增会员大增。",
            "亚马逊要的是把体育观众拉进Prime，而不是只卖一张票。",
        ):
            with self.subTest(overreach=overreach), self.assertRaises(ValueError):
                kc.review_inferences(overreach, evidence)
        for valid in (
            "观看峰值只能说明开赛前后点开的人多，新增会员还要另外核对开户来源。",
            "收视高峰证明不了这部影片带来多少新会员。",
            "播放量上升并没有证明吸引了新会员。",
            "观看人数增加说明这周有人点开了电影，却不足以证明它带来新会员。",
            "观看高峰不能证明这部片为平台带来新会员。",
            "更多人观看，是否就意味着新增会员？先分清新开通和原本就在的人。",
            "球迷愿意点开和愿意为此开通会员是两件事。可以比较非会员看片前后的注册记录。",
        ):
            kc.review_inferences(valid, evidence)
        kc.review_inferences("按公司披露，这次活动的目的是拉新。", "The event aimed to drive subscriber acquisition.")

    def test_real_duplicate_release_lead_is_returned_to_the_editor(self):
        window = {"index": 1, "start": 0, "end": 29}
        raw = {"index": 1, "observation": "亚马逊米高梅11月11日先在美国小范围院线上映，一周后才上线流媒体。",
               "analysis": "独占期从几个月缩到几天，改变的是观众愿不愿意为了早点知道结局特地出门。亚马逊米高梅让马登传记片先在美国小范围院线上映，一周后上线Prime。",
               "follow_through": "同样爱看橄榄球，一个孩子已经有季票的家庭，可能把预算留给周末现场；总怕朋友讲出结局的球迷却愿意买票抢先看。"}
        with self.assertRaisesRegex(ValueError, "opening fact is restated"):
            kc.validate_cards({"cards": [raw]}, [window], [])

    def test_syndicated_copy_does_not_become_the_original_source(self):
        entries = [{"url": f"https://{host}/release", "title": "Release timetable",
                    "content": "The release date was discussed.", "rerank_score": 0.9}
                   for host in ("opera.news", "www.msn.com", "issuer.example")]
        with patch.object(kc, "urlopen", return_value=io.BytesIO(json.dumps({"results": entries}).encode())):
            self.assertEqual([s["url"] for s in kc.search_sources("abc", "release")], ["https://issuer.example/release"])

    def test_writers_see_reviewed_translation_alongside_original(self):
        clip = {"start": 0, "end": 18, "subtitles": [
            {"start": 0, "end": 18, "en": "One week before it is available on Prime.",
             "zh_filtered": "先在院线上映，一周后才上Prime。"}]}
        clip["subtitle_review"] = {"status": "unavailable"}
        self.assertNotIn("院线", kc.commentary_windows(clip)[0]["dialogue"])
        clip["subtitle_review"] = {"status": "reviewed", "changed_indices": [1]}
        window = kc.commentary_windows(clip)[0]
        self.assertIn(clip["subtitles"][0]["en"], window["dialogue"])
        self.assertIn(clip["subtitles"][0]["zh_filtered"], window["dialogue"])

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

    def test_recurring_purchase_fact_keeps_quote_and_denominator_without_screen_mask(self):
        source = {"id": "S1", "passage": "參與ETF定期定額的投資人中，投資元大台灣50的人數超過三成。"}
        result = {"facts": [{"excerpt_id": "S1.1", "window_index": 1,
                             "zh": "2024年定期定额ETF中，投资元大台湾50的人数超过三成"}]}
        with patch.object(kc, "request_deepseek_json", return_value=result):
            fact = kc.verified_facts("abc", "台湾50", [{"index": 1}], [source], "2026-11-29")[0]
        self.assertEqual(fact["quote"], source["passage"])
        self.assertEqual(fact["claim"], "2024年定投ETF的人中，定投元大台湾50的人数超过三成")

    def test_trade_schedule_needs_support_for_same_action_period_and_investor(self):
        source = "Retail investors buy monthly. We met with sovereign funds in six markets."
        for unsupported in (
            "卖出压力被摊到每个月。", "机构可能每季加仓。", "主权类资金一旦纳入，买入节奏按季度走。",
            "主权基金按月买入。",
        ):
            with self.subTest(unsupported=unsupported), self.assertRaisesRegex(ValueError, "execution schedule"):
                kc.review_inferences(unsupported, source)
        for contrary in ("The issuer does not restock weekly.", "The auditor restocks annually."):
            with self.subTest(contrary=contrary), self.assertRaisesRegex(ValueError, "execution schedule"):
                kc.review_inferences("这家公司每周补货。", contrary)
        kc.review_inferences("散户按月买入。", source)
        kc.review_inferences("主权基金按季度调仓。", "This sovereign fund rebalances quarterly.")
        kc.review_inferences("我会按季度比较披露的持仓，再看能否查到具体的交易。", source)

    def test_aggregate_shares_and_comovement_cannot_identify_trades_or_motives(self):
        for text in (
            "若海外机构占比上升，台股回调时本地散户的赎回会被机构申购部分对冲。",
            "若占比不动，这趟六地拜访就还停留在接触阶段。",
            "扣款人数增加而成交萎缩，说明持有人结构在变稳。",
            "若首周占比明显偏高，说明观众在赶窗口，而不是被影片本身吸引。",
            "如果首周票房集中、第二周迅速转淡，说明窗口期确实在压缩观众耐心。",
            "若家数随平台热度同步放大，说明数据确实在指挥排片。",
            "如果赛季结束后观看时长仍能维持，说明题材本身留住了人。",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                kc.review_inferences(text, "")
        for supportable in (
            "只有机构真的净申购，才可能抵消一部分同期散户赎回。最好能拆开两组净流量。",
            "首周占比高还可能因为次周场次少。可以对照同档期、场次数量相近的片子。",
            "若家数随热度同步放大，仍不能说明数据确实在指挥排片。",
        ):
            kc.review_inferences(supportable, "")

    def test_unfounded_usual_practice_cannot_slip_through_draft_fallback(self):
        clip = {"title": "海外机构接洽", "start": 0, "end": 18, "subtitles": [
            {"start": 0, "end": 18, "en": "We met with sovereign funds in six markets."}]}
        ungrounded = {"cards": [{"index": 1, "observation": "投信在多个市场接洽基金经理。",
                                "analysis": "主权基金一旦纳入，可能每季加仓，因此资金流更稳定。"}]}
        corrected = {"cards": [{"index": 1, "observation": "投信在多个市场接洽基金经理。",
                               "analysis": "拜访只表明双方谈过，要判断有没有资金进来，可以等基金经理披露持仓变化后再对照。"}]}
        proposal = {"query": "issuer"}
        with patch.object(kc, "search_sources", return_value=[]), patch.object(kc, "request_deepseek_json",
                side_effect=[proposal, ungrounded, ungrounded, corrected]) as request:
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["status"], "ready")
        self.assertIn("unsupported execution schedule", request.call_args.args[2])
        with patch.object(kc, "search_sources", return_value=[]), patch.object(kc, "request_deepseek_json",
                side_effect=[proposal, ungrounded, ungrounded, ungrounded, ungrounded]):
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["cards"], [])

    def test_past_announcement_is_framed_as_a_plan_not_a_future_event(self):
        claim = "《马登》将于11月18日上线"
        self.assertEqual(kc.dated_source_claim(claim, "2026-11-29"), "按当时公布的安排，《马登》于11月18日上线")
        self.assertEqual(kc.dated_source_claim(claim, "2026-11-01"), claim)

    def test_editorial_gaps_do_not_inherit_legacy_or_highlight_text(self):
        clip = {"start": 0, "end": 10, "title": "美债回报", "comment": "KC评论：关注美债市场这个信号",
                "subtitles": [{"index": i, "start": (i-1)*5, "end": i*5, "zh": "收益率仍在上行。"}
                              for i in (1, 2)],
                "subtitle_comments": [{"subtitle_index": 1, "comment": "票息先计入持有收益。"}]}
        clip["cutaway_images"] = [{"slot": 1, "path": "old-cover.png"}]
        with TemporaryDirectory() as tmp, patch.object(renderer, "run_render_command"):
            directory = Path(tmp)
            for editorial in (False, True):
                clip["kc_editorial_required"] = editorial
                _, overlays = renderer.render_overlay_images(directory / "renderer", directory, clip)
                self.assertTrue(all(y >= renderer.CAPTION_Y for _, _, _, y in overlays))
                jobs = json.loads((directory / "overlay_batch.json").read_text())["jobs"]
                self.assertEqual([j["comment"] for j in jobs if j["kind"] == "comment"],
                                 [] if editorial else ["KC评论：票息先计入持有收益"])
                self.assertEqual(len([j for j in jobs if j["kind"] == "subtitle"]), 2)

    def test_filler_rejected_in_finished_cards_and_archived_overlay_batches(self):
        from render_overlays_pillow import render_comment_overlay
        for filler in ("盯住美债市场这个信号", "关注美债市场这个信号。",
                       "接下来，请留意库存回升这一信号！", "持有期回报需另算。關注美元這個訊號。",
                       "资金面是关键信号。还要看实际期限。",
                       "关注开发成本，这个信号值得跟踪。", "关注美债市场这一项信号",
                       "關注美元，這項訊號值得追蹤。", "这里的重点不是数字，而是美债市场",
                       "毛利率说明压力已经传到微观层面", "运费背后是利润的再定价"):
            with self.subTest(filler=filler):
                self.assertTrue(kc.placeholder_comment(filler))
                with self.assertRaisesRegex(ValueError, "signal placeholder"):
                    render_comment_overlay({"width": 1080, "height": 300, "comment": filler})
        self.assertFalse(kc.placeholder_comment("收益率上升会压低旧券价格。关注持有期限，才能区分票息收入和卖出亏损。"))
        self.assertFalse(kc.placeholder_comment("铁路信号灯的订单从本季起计入交付。"))

    def test_overlapping_saved_cards_are_reconciled_before_rewriting(self):
        spoken = "收益率上行时，同一笔票息的吸引力下降。"
        clip = {"start": 0, "end": 7, "subtitles": [{"start": 0, "end": 7, "zh": spoken}]}
        card = {"start": 0, "end": 7, "spoken_anchor": spoken,
                "comment": "收益率上升时旧券价格下降。到期持有和中途卖出的回报需要分开算。",
                "comment_highlights": ["收益率", "旧券"]}
        duplicate = dict(card, end=6.9)
        clip["kc_commentary"] = {"status": "ready", "version": kc.COMMENTARY_VERSION,
                                 "cards": [duplicate, card, dict(card)]}
        with patch.dict(kc.os.environ, {"DEEPSEEK_API_KEY": "test"}), patch.object(
                kc, "request_deepseek_json") as request:
            kc.add_kc_commentary({"clips": [clip]})
        self.assertEqual(kc.editorial_problem(clip), "")
        self.assertEqual(len(clip["kc_commentary"]["cards"]), 1)
        self.assertEqual(clip["kc_commentary"]["cards"][0]["end"], 7)
        request.assert_not_called()

    def test_missing_source_is_reopened_instead_of_reusing_an_invalid_complete_card(self):
        spoken = "收益率上行时，同一笔票息的吸引力下降。"
        clip = {"start": 0, "end": 7, "subtitles": [{"start": 0, "end": 7, "zh": spoken}]}
        card = {"start": 0, "end": 7, "spoken_anchor": spoken,
                "comment": "收益率上升时旧券价格下降。到期持有和中途卖出的回报需要分开算。",
                "comment_highlights": ["收益率", "旧券"],
                "evidence": [{"source_id": "missing", "quote": spoken, "claim": "旧券价格下降"}]}
        with patch.object(kc, "request_deepseek_json", side_effect=ValueError("unavailable")) as request:
            result = kc.recover_transcript_windows("test", clip, {"status": "ready", "cards": [card]})
        self.assertTrue(request.called)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["cards"], [])

    def test_repair_preserves_accepted_cards_and_reuses_valid_draft(self):
        clip = {"title": "影院", "start": 0, "end": 35, "subtitles": [
            {"start": 0, "end": 17, "en": "The release window is shrinking."},
            {"start": 17, "end": 35, "en": "Cinema tickets still cost money."},
        ]}
        first = {"index": 1, "observation": "节目提到影院的独占窗口正在缩短。",
                 "analysis": "这可能让原本就想在家看片的观众少去一次影院，片方要算的是少卖一张票能换来多少新会员。"}
        second = {"index": 2, "observation": "受访者谈到家庭观众会考虑周末的票价。",
                  "analysis": "想带孩子看电影的一家人更可能对比出门的总成本，愿不愿多付这笔钱要看大银幕体验。"}
        draft = {"cards": [first, second]}
        partial = {"cards": [first, {"index": 2, "analysis": ""}]}
        with patch.object(kc, "search_sources", return_value=[]), patch.object(
                kc, "request_deepseek_json", side_effect=[{"query": "cinema"}, draft, partial]) as api:
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["status"], "ready")
        self.assertEqual([c["copy_stage"] for c in result["cards"]], ["reviewed", "validated_draft"])
        self.assertEqual([call.kwargs["stage"] for call in api.call_args_list],
                         ["kc.plan", "kc.draft", "kc.review"])
        self.assertEqual(api.call_args.kwargs["model"], "deepseek-v4-pro")
        for call in api.call_args_list:
            self.assertEqual(call.args[2].count("The release window is shrinking."), 1)
        with patch.object(kc, "search_sources", return_value=[]), patch.object(
                kc, "request_deepseek_json", side_effect=[{"query": "cinema"}, partial, partial, {}, {}]):
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["status"], "partial")
        self.assertEqual([(c["start"], c["end"]) for c in result["cards"]], [(0, 17)])

    def test_targeted_repair_keeps_sound_short_draft_and_appends_one_useful_point(self):
        clip = {"title": "影院", "start": 0, "end": 30, "subtitles": [
            {"start": 0, "end": 30, "en": "This film reaches streaming one week after cinemas."}]}
        item = {"index": "1", "observation": "访谈把同一部片在影院和平台的档期放在一起比较。",
                "analysis": "对原本就有会员的家庭，等一周就能在家看；对怕朋友讲出结局的观众，电影票买到的还有抢先讨论的机会。",
                "follow_through": "要分清两群观众有多少，单看首日售票远远不够，还可以问他们为什么当晚要来。"}
        extra = "可以用同城、同场次的相似影片做对照，再看实际到场与预售变化。若上映规模先缩小，票房减少也可能只是可选场次少了。"
        highlights = ["抢先讨论", "预售变化"]
        replies = [{"query":"cinema"}, {"cards": [item]}, {"cards": [item]},
                   {"append": extra, "comment_highlights": highlights}]
        with patch.object(kc, "search_sources", return_value=[]), patch.object(
                kc, "request_deepseek_json", side_effect=replies) as api:
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["cards"][0]["copy_stage"], "single_repair")
        self.assertEqual(result["cards"][0]["comment"], item["observation"] + item["analysis"] + item["follow_through"] + extra)
        self.assertTrue(set(highlights).issubset(result["cards"][0]["comment_highlights"]))
        self.assertIn("请补约", api.call_args.args[2])

    def test_group_context_and_field_budgets_keep_the_preceding_turn_once(self):
        clip = {"start": 0, "end": 90, "subtitles": [
            {"start": i*30, "end": (i+1)*30, "en": f"Speaker turn number {i}."} for i in range(3)
        ]}
        windows = kc.commentary_windows(clip)
        fact = {"window_index": 2, "claim": "公司已在海外开设维修中心"}
        rows = kc.writing_windows(windows[1:], [fact])
        self.assertEqual(rows[0]["previous_dialogue"], windows[0]["dialogue"])
        self.assertEqual(rows[0]["field_targets"][0], len(fact["claim"]) + 1)
        self.assertNotIn("previous_dialogue", rows[1])
        self.assertEqual(windows[2]["previous_dialogue"], windows[1]["dialogue"])
        for row in rows:
            self.assertEqual(sum(row["field_targets"]), row["reading_target"])

    def test_overshoot_reports_real_submitted_length_if_no_complete_cut_will_fit(self):
        window = {"index": 2, "start": 30, "end": 60}
        intro, reason, ending = "这是问题的前提", "甲" * 135 + "。", "乙" * 64 + "。"
        with self.assertRaises(kc.CardLengthError) as error:
            kc.fit_card(window, intro, reason, ending)
        self.assertEqual(error.exception.category, "too_long")
        self.assertEqual(error.exception.units, len(intro + "。" + reason + ending))
        self.assertIn("请减约", str(error.exception))

    def test_four_failed_cloud_window_budgets_are_packed_from_complete_arguments(self):
        # Representative copy, with the four failing intervals from the published runs.
        opening = "企业已在海外安排生产、分销和售后，收入增长要面对新的当地成本。"
        reason = "海外建厂以后，即使订单数量相同，也要分摊生产线折旧，并为当地经销商备货；只有毛利能够覆盖这部分固定支出，收入增长才可能改善利润。"
        payoff = "要区分降价换订单和本地服务带动复购，可以对照同一市场已有客户的订单、维修费用与毛利率，观察收入增加时利润是否跟上。"
        detailed = "在订单旺季和淡季之间产量有落差、仓库却必须照常运作时，"
        long_reason = reason.replace("也要分摊", detailed + "也要分摊")
        long_payoff = payoff.replace("可以对照", "需要从企业披露的海外分部收入中分清销量变化和产品价格的变化，还应排除收购带来的新增销售，然后才可以对照")
        anchor = "we need local factories and distribution"
        fact = {"window_index": 1, "source_id": "S2", "quote": "The company has local facilities.", "claim": opening[:-1]}
        seed = {"index": 1, "observation": opening[:-1], "analysis": long_reason + "当地还得承担设备维护。",
                "follow_through": long_payoff, "spoken_anchor": anchor, "comment_highlights": ["当地成本", "维修费用"]}
        response = {"analysis_options": [reason, long_reason], "follow_through_options": [payoff]}
        for label, duration in (("China 01",32.93), ("China 08",35.24), ("China 09",33.80), ("Top 03",30.24)):
            low, target, high = kc.reading_budget(duration)
            window = {"index": 1, "start": 0, "end": duration, "reading_target": target, "dialogue": anchor, "require_anchor":True}
            with self.subTest(label=label):
                with self.assertRaises(kc.CardLengthError):
                    kc.validate_cards({"cards":[seed]}, [window], [fact])
                card = kc.choose_shorter_card(response, seed, window, [fact], final_repair=False)
                self.assertIsNotNone(card)
                self.assertTrue(low <= kc.character_units(card["comment"]) <= high)
                self.assertLessEqual(len(card["comment"]), 190)
                self.assertTrue(card["comment"].startswith(opening))
                self.assertTrue(card["comment"].endswith(payoff))
                self.assertIn("才可能改善利润", card["comment"])
                self.assertEqual(card["spoken_anchor"], anchor)
                self.assertEqual(card["evidence"][0]["source_id"], "S2")
                self.assertTrue(all(h in card["comment"] for h in card["comment_highlights"]))
                self.assertGreaterEqual(len(card["comment_highlights"]),2)
        invalid = {"analysis_options":["这项业务只要扩张100倍，平台利润肯定就能大幅改善。"],
                   "follow_through_options":["值得继续关注这件事情以后出现任何形式的各种新信号。"]}
        self.assertIsNone(kc.choose_shorter_card(invalid, seed, window, [fact], final_repair=False))

    def test_recovery_preserves_source_and_uses_different_length_options_instead_of_repeating_the_essay(self):
        clip = {"title":"海外经营成本","start":0,"end":32.93,"subtitles":[
                {"start":0,"end":32.93,"zh":"海外经销商必须建立当地维修服务和备件仓库。"}]}
        first = {"index":1, "quote_index":1, "observation":"企业要把维修与分销网络一起搬到本地，才能服务当地的老客户。",
                 "analysis":"公司先要承担固定成本，" + "订单不多时每个仓库也得备好当地可能换用的零件，售后人员同样需要提前安排，" * 3 + "所以收入增加也可能暂时压低利润。",
                 "follow_through":"要判断本地服务是否值得，可以看同一批客户的复购变化，同时对照维修费用的支出，避免把同期涨价所带来的利润增加全算到服务改善头上。"}
        options = {"analysis_options":["公司要预先租仓并储备零件，即使客户没有来维修，租金和工资也要照付，收入增长也可能暂时压低利润。",
                                         "当地仓库需要预先储备零件，公司还得安排能诊断复杂故障的工程师，即使没有客户来要求维修，仓库的租金和人员工资也要照付，所以收入增长也可能暂时压低利润。"],
                   "follow_through_options":["可以同时比较同一批客户的复购率和企业的维修开支，还要把因涨价增加的收入单独列出。"]}
        with patch.object(kc, "request_deepseek_json", side_effect=[first,options]) as api:
            output = kc.recover_transcript_windows("abc", clip, {"cards":[],"status":"unavailable"})
        self.assertEqual(output["status"],"ready")
        self.assertEqual(api.call_count,2)
        self.assertIn("analysis_options",api.call_args.args[2])
        self.assertEqual(output["cards"][0]["spoken_anchor"],clip["subtitles"][0]["zh"])
        self.assertIn("可能",output["cards"][0]["comment"])
        self.assertTrue(output["cards"][0]["comment"].endswith("。"))

        # The same overlong, grounded column can be shortened without a
        # second full Pro review or an unconstrained rewrite.
        clip["kc_editorial_required"] = True
        first["spoken_anchor"] = clip["subtitles"][0]["zh"]
        draft = {"cards": [first]}
        with patch.object(kc, "search_sources", return_value=[]), patch.object(
                kc, "request_deepseek_json", side_effect=[{}, draft, draft, options]) as api:
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(kc.editorial_problem(clip, result), "")
        self.assertEqual([c.kwargs["stage"] for c in api.call_args_list],
                         ["kc.plan", "kc.draft", "kc.review", "kc.repair"])
        self.assertIsNone(api.call_args.kwargs["model"])
        self.assertIn("analysis_options", api.call_args.args[2])
        self.assertEqual(result["cards"][0]["spoken_anchor"], first["spoken_anchor"])

        # A free-form response is not an approved shortening. Reject it
        # and use the review model for the final, single-window repair.
        unsafe = {"analysis": "这段文字无依据地使用了新数字100。", "follow_through": "新预测。"}
        with patch.object(kc, "search_sources", return_value=[]), patch.object(
                kc, "request_deepseek_json", side_effect=[{}, draft, draft, unsafe, options]) as api:
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(kc.editorial_problem(clip, result), "")
        self.assertEqual(api.call_args.kwargs["model"], kc.REVIEW_MODEL)
        self.assertNotIn("100。", api.call_args.args[2])
        self.assertIn("fixed_opening", api.call_args.args[2])

    def test_recovery_can_fit_a_shorter_uncited_opening_without_another_model_call(self):
        quote = "我们计划在当地建三个零件仓库，目前还没有全部建好。"
        short = "公司还没有在海外建立全部3个售后维修备件仓库。"
        clip = {"start": 0, "end": 32.93, "subtitles": [{"start": 0, "end": 32.93, "zh": quote}]}
        seed = {"index": 1, "quote_index": 1, "spoken_anchor": quote,
                "observation": "公司原本打算把配件放在离海外经销商更近的地方，方便当地售后人员随时取货，但目前还没有在海外建立全部3个备件仓库",
                "analysis": "把备件放到当地，客户等待维修的时间有机会缩短，但公司也得提前租仓并储备零件，即使没有客户来要求维修，仓库租金和人员工资也要照付，所以收入增长也可能暂时压低利润。",
                "follow_through": "要判断本地服务是否值得，可以看同一批客户的复购变化，同时对照维修费用的支出，避免把同期涨价所带来的利润增加全算到服务改善头上。",
                "comment_highlights": ["提前租仓", "维修费用"]}
        options = {"observation_options": [short], "analysis_options": [], "follow_through_options": []}
        with patch.object(kc, "request_deepseek_json", side_effect=[dict(seed), options]) as api:
            result = kc.recover_transcript_windows("abc", clip, {"cards": []})
        self.assertEqual(api.call_count, 2)
        self.assertIn("observation_lengths", api.call_args.args[2])
        self.assertEqual(result["status"], "ready")
        card = result["cards"][0]
        self.assertEqual(card["comment"], short + seed["analysis"] + seed["follow_through"])
        self.assertEqual(card["spoken_anchor"], quote)
        window = {"index": 1, "start": 0, "end": 32.93, "reading_target": 180, "dialogue": quote}
        for bad in (short.replace("3", "4"), short.replace("还没有", "已经"), short.replace("3", "")):
            self.assertIsNone(kc.choose_shorter_card(dict(options, observation_options=[bad]), seed,
                                                     window, [], final_repair=False))
        fact = {"window_index": 1, "claim": seed["observation"], "source_id": "S1", "quote": quote}
        self.assertIsNone(kc.choose_shorter_card(options, seed, window, [fact], final_repair=False))
        self.assertNotIn("observation_options", kc.shorter_versions_prompt(window, seed, cited=True))

    def test_short_transcript_window_uses_its_own_budgets(self):
        clip = {"start": 0, "end": 21, "subtitles": [
            {"start": 0, "end": 21, "zh": "海外经销商要建立当地维修点和配件仓库。"}]}
        with patch.object(kc, "request_deepseek_json", side_effect=ValueError("sample")) as api:
            kc.recover_transcript_windows("abc", clip, {"status": "unavailable", "cards": []})
        prompt = api.call_args_list[0].args[2]
        self.assertIn("前提约19字、分析约57字、后果约41字", prompt)
        self.assertIn("79至126字", prompt)

    def test_recovery_expands_only_the_short_argument_and_preserves_the_verified_quote(self):
        quote = "市场一直由算力叙事主导，财报公布时要看企业能不能把投入变成收入。"
        clip = {"start": 0, "end": 34.9, "subtitles": [{"start": 0, "end": 34.9, "zh": quote}]}
        draft = {"quote_index": 1, "observation": "市场把AI算力投入视为增长动力，财报季才看得到企业的实际回报。",
                 "analysis": "采购设备会让供应商先确认一笔销售，但买方还得找到愿意为新服务付费的客户，这两端的收入可能隔着很长时间。这也会影响AI项目的回本周期。",
                 "follow_through": "判断投入能否延续，可以对照企业新增的服务收入和使用这些设备的成本。",
                 "comment_highlights": ["算力投入", "服务收入"]}
        first = "如果客户只是把原来购买的服务换成新版本，供应商虽然多卖了设备，买方的总收入却可能没有随之增加。"
        best = "如果新服务只替代了原有订单，企业的销售总额可能不变，新增设备的折旧却会继续发生，给原有业务带来额外的成本。"
        reply = {"spoken_anchor": "与当段无关的另一条原话", "additions": [first, best, best + first]}
        with patch.object(kc, "request_deepseek_json", side_effect=[dict(draft), reply]) as api:
            result = kc.recover_transcript_windows("test", clip, {"cards": []})
        self.assertEqual(api.call_count, 2)
        self.assertIn("44、52、60", api.call_args.args[2])
        self.assertEqual(kc.editorial_problem(clip, result), "")
        card = result["cards"][0]
        self.assertEqual(card["spoken_anchor"], quote)
        self.assertEqual(card["comment"], draft["observation"] + draft["analysis"] + best + draft["follow_through"])

        # A failed expansion releases the previous quote for the final full rewrite.
        invalid = [best.replace("原有", "200"), best.replace("原有", "“新”"), draft["analysis"]]
        with patch.object(kc, "request_deepseek_json", side_effect=[
                dict(draft), {"additions": invalid}, {"drafts": []}]) as api:
            failed = kc.recover_transcript_windows("test", clip, {"cards": []})
        self.assertEqual(failed["status"], "unavailable")
        self.assertEqual(api.call_count, 3)
        self.assertIn('"drafts"', api.call_args.args[2])
        self.assertNotIn("更短的前提", api.call_args.args[2])

    def test_short_window_last_call_selects_only_complete_anchored_drafts(self):
        quote = "现在他们准备在当地设厂和储备维修配件。"
        clip = {"start": 0, "end": 26.92, "subtitles": [{"start": 0, "end": 26.92, "zh": quote}]}
        valid = {"quote_index": 1, "observation": "嘉宾提到在当地储备维修配件。",
                 "analysis": "把产品发到海外便能确认一笔出口，但当地工厂要承担固定成本，经销商需要备货，维修也要配件和人员，售后开支往往在销售之后才兑现。",
                 "follow_through": "如果同一批海外客户愿意复购，维修响应也能留住经销商，才有理由把这部分增长看作经营能力的变化。核验时可以对照海外收入和售后费用。",
                 "comment_highlights": ["固定成本", "售后费用"]}
        short = dict(valid, follow_through="如果客户愿意复购，可以对照海外收入和售后费用。")
        wrong = dict(valid, quote_index=99, spoken_anchor="另外一家公司的管理层")
        long = dict(valid, observation=valid["observation"] * 5)
        for last, status in ((valid, "ready"), (short, "unavailable")):
            with self.subTest(status=status), patch.object(kc, "request_deepseek_json",
                    side_effect=[dict(short), dict(short), {"drafts": [wrong, long, last]}]) as api:
                result = kc.recover_transcript_windows("abc", clip, {"cards": []})
            self.assertEqual(api.call_count, 3)
            self.assertIn('"drafts"', api.call_args.args[2])
            self.assertEqual(result["status"], status)
            if status == "ready":
                self.assertEqual(kc.editorial_problem(clip, result), "")
                self.assertEqual(result["cards"][0]["spoken_anchor"], quote)
                self.assertEqual(result["cards"][0]["comment"],
                                 valid["observation"] + valid["analysis"] + valid["follow_through"])

    def test_final_recovery_releases_unusable_opening_and_requires_current_quote(self):
        previous = "过去公司只把产品卖给海外经销商。"
        current = "现在他们准备在当地设厂和储备维修配件。"
        current_end = "客户不用等零件从国内发货。"
        clip = {"title": "海外经营", "start": 0, "end": 48, "subtitles": [
            {"start": 0, "end": 16, "zh": previous},
            {"start": 16, "end": 30, "zh": current},
            {"start": 30, "end": 48, "zh": current_end}]}
        earlier = {"start": 0, "end": 16, "spoken_anchor": previous,
                   "comment": "经销商买下产品后，原厂确认了一笔出口收入。海外客户愿不愿意复购，还要看经销商能否解决使用中的问题。",
                   "comment_highlights": ["出口收入", "复购"], "evidence": []}
        final = {"quote_index": 2, "observation": "嘉宾提到在当地储备维修配件。",
                 "analysis": "把产品发到海外便能确认一笔出口，但当地工厂要承担固定成本，经销商需要备货，维修也要配件和人员，售后开支往往在销售之后才兑现。",
                 "follow_through": "如果同一批海外客户愿意复购，维修响应也能留住经销商，才有理由把这部分增长看作经营能力的变化；核验时可以对照海外收入和售后费用，而不是只数出货量。",
                 "comment_highlights": ["固定成本", "售后费用"]}
        opening = "企业同时在海外建立分销网络、备件仓库及本地的服务中心，" * 4
        overlong = dict(final, observation=opening, quote_index=1)
        rejected = {"analysis_options": [], "follow_through_options": []}
        for response, expected in ((final, "ready"), (dict(final, quote_index=0, spoken_anchor=previous), "partial")):
            with self.subTest(expected=expected), patch.object(kc, "request_deepseek_json",
                    side_effect=[dict(overlong), rejected, dict(response)]) as api:
                result = kc.recover_transcript_windows("abc", clip, {"cards": [earlier]})
            self.assertEqual(api.call_count, 3)
            self.assertIn("observation_options", api.call_args_list[1].args[2])
            final_prompt = api.call_args.args[2]
            for text in (previous, current, current_end, "quote_options", "用一句更短的前提"):
                self.assertIn(text, final_prompt)
            self.assertNotIn(opening, final_prompt)
            self.assertEqual(result["status"], expected)
            self.assertEqual(result["cards"][0], earlier)
            if expected == "ready":
                card = result["cards"][1]
                self.assertEqual(card["spoken_anchor"], current_end)
                self.assertTrue(card["comment"].startswith(final["observation"]))
                self.assertEqual(kc.editorial_problem(clip, result), "")
            else:
                self.assertEqual(result["cards"], [earlier])

    def test_second_repair_uses_the_rewritten_paragraph_and_accepts_a_complete_near_floor_column(self):
        clip = {"title": "电影档期", "start": 0, "end": 32.12,
                "subtitles": [{"start": 0, "end": 32.12, "en": "The football film may appeal to existing fans."}]}
        opening = "约翰·马登的传记片遇到橄榄球赛季，嘉宾认为球迷会对这部电影感兴趣。"
        reason = "球迷在比赛前后打开Prime Video，或许只是为了接着看一部熟悉的体育片；家里本来就有会员，也能让播放曲线看起来很热闹。"
        payoff = "要判断Madden 带来了多少新订户，需要区分首次开通Prime Video与既有会员的观看，还得知道他们为什么开户。"
        near = opening + reason + payoff
        self.assertEqual(len(near), 154)
        self.assertAlmostEqual(kc.character_units(near), 140.95)
        window = kc.commentary_windows(clip)
        with self.assertRaisesRegex(kc.CardLengthError, "请补约"):
            kc.validate_cards({"cards": [{"index": 1, "paragraph": near}]}, window, [])
        # This original overshoot is closer to the numerical target than the
        # revision. The next edit must still use the new paragraph as its seed.
        original = opening + "原有素材" * 27 + "。" + "原有后果" * 14 + "。"
        old = {"cards": [{"index": 1, "paragraph": original}]}
        replies = [{"query": "football film"}, old, old, {"paragraph": near}, {"append": ""}]
        with patch.object(kc, "search_sources", return_value=[]), patch.object(
                kc, "request_deepseek_json", side_effect=replies) as api:
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["cards"][0]["comment"], near)
        self.assertEqual(result["cards"][0]["copy_stage"], "single_repair")
        first_fix = json.loads(api.call_args_list[-2].args[2].rsplit("\n", 1)[1])
        second_fix = json.loads(api.call_args_list[-1].args[2].rsplit("\n", 1)[1])
        self.assertEqual(first_fix["fixed_opening"], opening[:-1])
        self.assertNotIn("paragraph", second_fix["rejected_draft"])
        self.assertEqual(second_fix["rejected_draft"]["analysis"], reason)
        self.assertEqual(second_fix["rejected_draft"]["follow_through"], payoff)
        self.assertIn("请补约", second_fix["required_fix"])
        with self.assertRaisesRegex(ValueError, "private motive"):
            kc.validate_cards({"cards":[{"index":1, "paragraph": near.replace("球迷在比赛前后", "平台唯一目的是拉新。球迷在比赛前后")}]},
                              window, [], final_repair=True)

    def test_final_margin_does_not_admit_overlong_shallow_or_short_window_copy(self):
        long = {"index": 1, "start": 0, "end": 32.12}
        for window, intro, reason, payoff in (
            (long, "甲" * 20, "乙" * 90 + "。", "丙" * 18 + "。"),  # below the absolute floor
            (long, "甲" * 90, "乙" * 34 + "。", "丙" * 14 + "。"),  # no developed payoff
            (long, "甲" * 25, "乙" * 140 + "。", "丙" * 55 + "。"),  # over the cap
            (dict(long, end=27.5), "甲" * 20, "乙" * 85 + "。", "丙" * 27 + "。"),  # short window
        ):
            with self.subTest(window=window, reason_chars=len(reason)), self.assertRaises(kc.CardLengthError):
                kc.fit_card(window, intro, reason, payoff, final_repair=True)

    def test_shortening_one_window_never_empties_its_valid_opening_or_changes_its_citation(self):
        clip = {"title": "影片档期", "start": 0, "end": 30,
                "subtitles": [{"start": 0, "end": 30, "en": "Cinemas get the film before streaming."}]}
        seed = {"index": 1, "observation": "主持人提到影片先在影院放映，一周后上线平台。",
                "analysis": "等待" * 77 + "。", "follow_through": "片单" * 28 + "。"}
        fixed = {"analysis": "对已经开通会员的家庭，一周后的电影几乎不用再花钱；想在朋友聊剧情前就看完的人，却可能愿意为抢先讨论多买一张票。同一张票在这两类人眼里有不同的价值。",
                 "follow_through": "即使两群人都关心这部片，影院座位也只数得到愿意出门的那群人。比较它和同档期、类似放映规模的片子，才容易区分是场次少还是愿意等的人多。",
                 "comment_highlights": ["开通会员", "放映规模"]}
        for fact in (None, {"window_index": 1, "source_id": "S1", "quote": "The film arrives in cinemas before streaming.",
                            "claim": "片方公布的安排是先在影院放映，然后开放线上观看"}):
            with self.subTest(with_fact=bool(fact)), patch.object(kc, "search_sources", return_value=[]), patch.object(
                    kc, "verified_facts", return_value=[fact] if fact else []), patch.object(
                    kc, "request_deepseek_json", side_effect=[{"query":"cinema"}] + [{"cards": [seed]}] * 2 + [fixed]) as api:
                result = kc.write_commentary("abc", {}, clip)
            self.assertEqual(result["status"], "ready")
            card = result["cards"][0]
            self.assertEqual(card["copy_stage"], "single_repair")
            self.assertTrue(card["comment"].startswith(fact["claim"] if fact else seed["observation"]))
            self.assertEqual(len(card["evidence"]), int(bool(fact)))
            self.assertTrue(set(fixed["comment_highlights"]).issubset(card["comment_highlights"]))
            self.assertIn("body_target", api.call_args.args[2])

    def test_long_window_recovers_existing_sentences_when_the_editor_left_the_opening_blank(self):
        sentences = ["一个赛季里，爱看橄榄球的人会在什么时刻想起这部电影，决定了片方能抓住哪批观众。",
                     "已经开通会员的人可以看完比赛再顺手点开，原本没有会员的人却要先考虑值不值得为一部影片付费。",
                     "两类人都能让播放曲线在比赛日抬头，却只有后一类人的开户记录能回答片子有没有吸引新订户。",
                     "如果能分开既有会员的观看与新用户报名时列举的理由，就能看看两批人的选择究竟有什么不同。"]
        window = [{"index": 3, "start": 59.18, "end": 91.30, "dialogue": "A football film might appeal during the season."}]
        for body in ({"analysis":"".join(sentences[:3]), "follow_through":sentences[-1]},
                     {"paragraph":"".join(sentences)}):
            card = kc.validate_cards({"cards":[dict(body, index=3, use_fact=False, observation="")]}, window, [])[0]
            self.assertEqual(card["comment"], "".join(sentences))
            self.assertGreaterEqual(len(card["comment_highlights"]), 2)
        with self.assertRaisesRegex(ValueError, "private motive"):
            kc.validate_cards({"cards": [{"index": 3, "paragraph": "平台唯一目的是拉新。" + "".join(sentences[1:])}]}, window, [])
        # When even the source draft is malformed, the last editor gets a
        # paragraph-only request, not the same three-field template again.
        clip = {"title": "赛季电影", "start": 0, "end": 32.12,
                "subtitles": [{"start": 0, "end": 32.12, "en": window[0]["dialogue"]}]}
        invalid = {"cards": [{"index": 1, "analysis": "", "observation": ""}]}
        with patch.object(kc, "search_sources", return_value=[]), patch.object(
                kc, "request_deepseek_json", side_effect=[{"query": "season film"}, invalid, invalid,
                                                          {"paragraph": "".join(sentences)}]) as api:
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["cards"][0]["copy_stage"], "single_repair")
        self.assertIn('{"paragraph"', api.call_args.args[2])

    def test_cached_ready_card_gets_two_real_highlights_without_regenerating_its_copy(self):
        text = ("本地散户和海外机构同时参与，并不代表他们在同一时刻买入。"
                "要判断申购是否真的抵消赎回，还需要分开看两类人的净流量。")
        card = {"comment": text, "comment_highlights": ["整段没有这个词"]}
        plan = {"clips": [{"kc_commentary": {"version": kc.COMMENTARY_VERSION, "status": "ready", "cards": [card]}}]}
        with patch.dict(kc.os.environ, {"DEEPSEEK_API_KEY": ""}), patch.object(kc, "write_commentary") as generate:
            kc.add_kc_commentary(plan)
        generate.assert_not_called()
        self.assertEqual(card["comment"], text)
        self.assertIn(len(card["comment_highlights"]), (2, 3))
        self.assertTrue(all(2 <= len(h) <= 12 and h in text for h in card["comment_highlights"]))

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
        analysis = "独占期缩短之后，想马上知道结局的观众可能仍会抢首映，周末只想消遣的人却更愿意等到在家也能看。后者家里若已经有会员，出门的成本还要算上往返路程和另外一张电影票。"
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
