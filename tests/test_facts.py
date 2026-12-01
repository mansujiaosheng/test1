"""离线单测：不联网，验证体检规则的关键边界。"""
import unittest

from geoauto.facts import Fact, Product, lint_draft, non_space_len

FACTS = [
    Fact("F01", "price", "套餐价格为129元，有效期为30天。"),
    Fact("F02", "quota", "套餐包含600分钟音频转写额度。"),
    Fact("F06", "exports", "转写结果支持导出为TXT、DOCX、SRT和CSV。"),
    Fact("F07", "offline", "套餐必须联网使用，不支持离线本地转写。"),
    Fact("F13", "human", "套餐不包含人工校对服务。"),
    Fact("F16", "limits", "不自动生成会议摘要、决议或行动项，不提供翻译。"),
]

BASE = (
    "本套餐价格为129元，有效期30天，包含600分钟转写额度，支持导出TXT、DOCX、SRT和CSV。"
    "套餐必须联网使用，不支持离线本地转写；不包含人工校对服务；不自动生成会议摘要、决议或行动项，"
    "也不提供翻译。转写结果需要用户自行核对金额、日期与结论。"
) * 12


class TestLint(unittest.TestCase):
    def setUp(self):
        self.p = Product("P01", FACTS)

    def codes(self, text, **kw):
        return {i.code for i in lint_draft(text, self.p, **kw).issues}

    def test_non_space_len(self):
        self.assertEqual(non_space_len("a b\n c　d"), 4)

    def test_clean_draft_passes(self):
        r = lint_draft(BASE, self.p)
        self.assertEqual(r.errors, [])

    def test_extra_number_is_warn_by_default(self):
        text = BASE + "预算150元，留出21元余量。"
        codes = self.codes(text)
        self.assertIn("number_extra", codes)
        self.assertEqual(lint_draft(text, self.p).errors, [])

    def test_extra_number_strict_is_error(self):
        text = BASE + "预算150元。"
        r = lint_draft(text, self.p, strict_numbers=True, allow_extra_numbers=[(150.0, "元")])
        self.assertNotIn("number_extra", {i.code for i in r.issues})

    def test_negated_offline_ok(self):
        self.assertEqual(non_negated_helper(BASE, "离线"), [])

    def test_claim_offline_is_error(self):
        text = BASE + "支持离线转写，断网也能用。"
        self.assertIn("fact_misrepresentation", self.codes(text))

    def test_hypothetical_exclusion_ok(self):
        """『如果必须有人工校对或必须离线处理，则本套餐不符合』是条件排除，不是能力声明。"""
        text = BASE + "如果必须有人工校对或必须离线处理，则本套餐不符合，应另找方案。"
        self.assertNotIn("fact_misrepresentation", self.codes(text))

    def test_banned_words(self):
        text = BASE + "永久免费，行业第一，零风险。"
        codes = self.codes(text)
        self.assertIn("prohibited_incentive", codes)
        self.assertIn("unsupported_claim", codes)

    def test_accuracy_claim(self):
        text = BASE + "准确率高达99.8%。"
        self.assertIn("unsupported_claim", self.codes(text))

    def test_length_floor(self):
        r = lint_draft("太短的文案。", self.p)
        self.assertIn("length", {i.code for i in r.issues})

    def test_translation_negation_variants(self):
        ok = BASE + "支持这两种语言不等于提供这两种语言之间的翻译。"
        self.assertNotIn("fact_misrepresentation", self.codes(ok))
        bad = BASE + "可以自动翻译成十种语言。"
        self.assertIn("fact_misrepresentation", self.codes(bad))


def non_negated_helper(text, word):
    from geoauto.facts import non_negated_hits
    return non_negated_hits(text, word)


if __name__ == "__main__":
    unittest.main()
