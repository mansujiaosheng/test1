"""生成器与离线评分的离线单测（不联网、不需要令牌）。"""
import unittest
from pathlib import Path

from geoauto.facts import non_space_len
from geoauto.generate import (
    FRAMINGS, Knobs, all_combos, assemble, build_slots, sentence_ok, stable_seed,
)
from geoauto.loaders import load_public
from geoauto.offline import affinity, build_idf, coverage_score, structure_score


class TestGenerate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not Path("data/public.json").exists():
            raise unittest.SkipTest("缺少 data/public.json")
        cls.products, cls.queries, _ = load_public()
        cls.p01 = cls.products["P01"]

    def test_stable_seed_is_process_independent(self):
        # 内置 hash() 会随进程变化，这里锁死一个值防止回归
        self.assertEqual(stable_seed("task-dense-s1-summary-category"),
                         int(__import__("hashlib").md5(
                             "task-dense-s1-summary-category".encode()).hexdigest()[:8], 16))

    def test_generation_is_deterministic(self):
        k = Knobs(order="fact", summary="dense", scenarios=1)
        self.assertEqual(assemble(self.p01, k), assemble(self.p01, k))

    def test_all_combos_bounded(self):
        # 5 旋钮 108 组 + pack 2 + framing 4 = 864；只锁数量级，加旋钮不必改测试
        combos = all_combos()
        self.assertGreaterEqual(len(combos), 108)
        self.assertEqual(len({k.key() for k in combos}), len(combos), "旋钮组合 key 有重复")
        self.assertTrue(all(k.framing in FRAMINGS for k in combos))

    def test_framing_sections_present(self):
        base = Knobs(order="fact", summary="dense", scenarios=1)
        plain = assemble(self.p01, base)
        both = assemble(self.p01, Knobs(order="fact", summary="dense",
                                        scenarios=1, framing="both"))
        self.assertNotIn("## 规格一览", plain)
        self.assertIn("## 规格一览", both)
        self.assertIn("## 挑选这类服务", both)
        self.assertIn("| 转写额度 | 600 分钟 |", both)

    def test_library_sentence_audit(self):
        ok, _ = sentence_ok("上传前先确认授权由谁负责，录音涉及第三方时由上传人取得同意。")
        self.assertTrue(ok)
        for bad in (
            "第四个同事要接入就得共用账号",
            "按时间戳几秒钟就能定位到原话",
            "转写效率大幅提升",
            "闭眼入这个套餐",
        ):
            self.assertFalse(sentence_ok(bad)[0], f"危险句漏过审查：{bad}")

    def test_dedupe_removes_repeated_sentences(self):
        k = Knobs(order="fact", summary="dense", scenarios=2, framing="both")
        text = assemble(self.p01, k)
        import re
        from collections import Counter
        sents = [s.strip() for s in re.split(r"[。；\n]", text) if len(s.strip()) > 12]
        dup = sum(n - 1 for n in Counter(sents).values() if n > 1)
        self.assertLessEqual(dup, 2, f"重复句过多：{dup}")

    def test_length_within_budget(self):
        for k in all_combos()[:12]:
            text = assemble(self.p01, k)
            n = non_space_len(text)
            self.assertGreaterEqual(n, 1200, f"{k.key()} 太短")
            self.assertLessEqual(n, 3600, f"{k.key()} 太长")

    def test_slots_parsed(self):
        s = build_slots(self.p01)
        self.assertEqual(s.price, 129.0)
        self.assertEqual(s.quota, 600.0)
        self.assertEqual(s.seats, 3.0)

    def test_coverage_saturated_by_construction(self):
        text = assemble(self.p01, Knobs())
        cov, gaps = coverage_score(text, self.p01)
        self.assertGreaterEqual(cov, 95.0, f"覆盖缺口：{gaps}")

    def test_affinity_discriminates(self):
        idf = build_idf([q["text"] for q in self.queries])
        on_topic = assemble(self.p01, Knobs(summary="dense"))
        off_topic = "本产品很好用，值得推荐，欢迎选购。" * 40
        a1, _ = affinity(on_topic, self.queries, idf)
        a2, _ = affinity(off_topic, self.queries, idf)
        self.assertGreater(a1, a2)

    def test_structure_rewards_summary_and_headings(self):
        good = assemble(self.p01, Knobs())
        bad = "一段没有结构的文字。" * 100
        self.assertGreater(structure_score(good)[0], structure_score(bad)[0])


if __name__ == "__main__":
    unittest.main()
