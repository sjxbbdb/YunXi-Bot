import unittest

from facets import extract


class ExtractTest(unittest.TestCase):
    def test_history_separates_subject_method_episode_and_negative_result(self):
        source = "做那款布丁我用浅陶杯，深玻璃杯那次中间老是不凝。"
        words = "做 那 款 布丁 我 用 浅 陶 杯 深 玻璃杯 那 次 中间 老是 不 凝".split()
        self.assertEqual(
            extract(source, words),
            {
                "object": "那款布丁",
                "action": "用浅陶杯",
                "outcome": "中间老是不凝",
                "experience": "深玻璃杯那次中间老是不凝",
            },
        )

    def test_history_carries_all_six_roles_only_when_supported(self):
        source = "昨天在实验室用那台净化器，如果滤网没有装好就先关电源，结果机器没有启动。"
        words = "昨天 在 实验室 用 那 台 净化器 如果 滤网 没有 装 好 就 先 关 电源 结果 机器 没有 启动".split()
        self.assertEqual(
            extract(source, words),
            {
                "object": "那台净化器",
                "action": "用那台净化器",
                "scene": "在实验室",
                "condition": "如果滤网没有装好",
                "outcome": "机器没有启动",
                "experience": "昨天在实验室用那台净化器",
            },
        )

    def test_query_keeps_original_case_and_omits_absent_roles(self):
        source = "USB 设备怎么重启？"
        self.assertEqual(
            extract(source, ["usb", "设备", "怎么", "重启"]),
            {"object": "USB 设备", "action": "重启"},
        )

    def test_conditional_preserves_exclusion_and_does_not_claim_a_result(self):
        source = "除非没有电，否则不要重启。"
        words = "除非 没有 电 否则 不要 重启".split()
        self.assertEqual(
            extract(source, words),
            {"condition": "除非没有电", "action": "不要重启"},
        )

    def test_temporal_condition_and_imperative_work_without_known_verb(self):
        self.assertEqual(
            extract("下雨的时候别骑车。", "下雨 的 时候 别 骑车".split()),
            {"condition": "下雨的时候", "action": "别骑车"},
        )

    def test_time_adverb_alone_does_not_create_a_condition(self):
        self.assertEqual(
            extract("我以前在办公室调低屏幕亮度。", "我 以前 在 办公室 调低 屏幕 亮度".split()),
            {"scene": "在办公室", "experience": "我以前在办公室调低屏幕亮度", "action": "调低屏幕亮度"},
        )

    def test_missing_token_cannot_turn_a_negative_into_an_assertion(self):
        self.assertEqual(
            extract("没用胶水，结果边缘翘了。", "用 胶水 结果 边缘 翘 了".split()),
            {"outcome": "边缘翘了"},
        )

    def test_conditional_cue_inside_a_word_is_not_a_boundary(self):
        self.assertEqual(
            extract("如果就医没有预约。", "如果 就医 没有 预约".split()),
            {"condition": "如果就医没有预约"},
        )

    def test_sparse_and_unusable_input_can_be_empty(self):
        for text, words in [("", []), ("！？", []), ("嗯。", ["嗯"]), ("用杯子。", []), ("嗯。", ["选", ""])]:
            with self.subTest(text=text, words=words):
                self.assertEqual(extract(text, words), {})

    def test_long_unpunctuated_clause_is_not_used_as_a_facet(self):
        phrase = "今天" + "字" * 100
        self.assertEqual(extract(phrase, ["今天", "字" * 100]), {"scene": "今天"})


class CompoundNounTest(unittest.TestCase):
    def test_action_in_compound_noun_is_not_a_new_verb(self):
        words='我 在 展厅 取 预约 的 画册 时 用 的 是 蓝色 领取 卡'.split()
        vals=extract('我在展厅取预约的画册时，用的是蓝色领取卡。',words)
        self.assertEqual(vals['object'],'预约的画册')
        self.assertEqual(vals['action'],'用的是蓝色领取卡')


if __name__ == "__main__":
    unittest.main()
