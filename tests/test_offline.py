"""生成器与离线评分的离线单测（不联网、不需要令牌）。"""
import unittest
from pathlib import Path

from geoauto.facts import non_space_len
from geoauto.generate import Knobs, all_combos, assemble, build_slots, stable_seed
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
        self.assertEqual(len(all_combos()), 108)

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
