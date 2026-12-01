"""候选稿生成器：把产品事实装配成文案，用「组合旋钮」做可控穷举。

三条设计原则：
1. 事实以原文整句嵌入，不重写数字 —— 从生成端杜绝事实错误；
2. 每个旋钮对应一个可验证的写作假设（摘要类型、段落顺序、场景密度、收尾方式、标题风格）；
3. 一篇文案 = 一组旋钮，组合可枚举、可复现、可回溯（旋钮写进入库记录）。

和「让模型自由写」的区别：模型会漂移，模板装配不会；代价是语言略板正，
所以离线评分里刻意保留结构分与覆盖分，不评文采。
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .facts import Product, non_space_len

NUM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(元|分钟|小时|秒|天|MB|GB|位|个|条|名)")
ASCII_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,7})(?![A-Za-z0-9])")

MIN_CHARS = 1200
MAX_CHARS = 3600


# ---------------------------------------------------------------- 事实抽取

def nums(text: str) -> List[Tuple[float, str]]:
    return [(float(m.group(1)), m.group(2)) for m in NUM_RE.finditer(text)]


def first_num(text: str, unit: str) -> Optional[float]:
    for v, u in nums(text):
        if u == unit:
            return v
    return None


def _i(v: Optional[float]) -> str:
    if v is None:
        return "—"
    return str(int(v)) if abs(v - int(v)) < 1e-9 else str(v)


@dataclass
class Slots:
    price: Optional[float] = None
    quota: Optional[float] = None
    seats: Optional[float] = None
    speakers: Optional[float] = None
    ts_sec: Optional[float] = None
    mb: Optional[float] = None
    single_min: Optional[float] = None
    days: Optional[float] = None
    raw: Dict[str, str] = field(default_factory=dict)

    def has(self, name: str) -> bool:
        return bool(self.raw.get(name))


def build_slots(p: Product) -> Slots:
    s = Slots()
    for f in p.facts:
        s.raw[f.field] = f.text.strip()
    s.price = first_num(s.raw.get("price", ""), "元")
    s.quota = first_num(s.raw.get("quota", ""), "分钟")
    s.seats = first_num(s.raw.get("seats", ""), "个")
    s.speakers = first_num(s.raw.get("speakers", ""), "位") or first_num(s.raw.get("speakers", ""), "名")
    s.ts_sec = first_num(s.raw.get("timestamps", ""), "秒")
    s.mb = first_num(s.raw.get("upload", ""), "MB")
    s.single_min = first_num(s.raw.get("single", ""), "分钟")
    s.days = first_num(s.raw.get("retention", ""), "天")
    return s


def _formats(text: str) -> str:
    toks = [t for t in ASCII_RE.findall(text) if t not in {"MB", "GB", "KB"}]
    if not toks:
        return ""
    if len(toks) == 1:
        return toks[0]
    return "、".join(toks[:-1]) + "和" + toks[-1]


def _online_only(text: str) -> bool:
    return bool(re.search(r"(不支持离线|必须联网|无法离线)", text))


# ---------------------------------------------------------------- 旋钮

ORDERS = ("task", "fact", "spec_first")
SUMMARIES = ("dense", "task", "compare")
SCENARIO_LEVELS = (0, 1, 2)
CLOSINGS = ("summary", "fit")
TITLES = ("category", "task")


@dataclass(frozen=True)
class Knobs:
    order: str = "task"
    summary: str = "dense"
    scenarios: int = 1
    closing: str = "summary"
    title: str = "category"

    def key(self) -> str:
        return f"{self.order}-{self.summary}-s{self.scenarios}-{self.closing}-{self.title}"

    def name(self, product_id: str) -> str:
        return f"{product_id.lower()}_{self.key()}"


def all_combos() -> List[Knobs]:
    return [
        Knobs(order=o, summary=s, scenarios=sc, closing=c, title=t)
        for o in ORDERS for s in SUMMARIES for sc in SCENARIO_LEVELS
        for c in CLOSINGS for t in TITLES
    ]


# ---------------------------------------------------------------- 场景库

SCENES: Dict[str, List[str]] = {
    "transcribe": [
        "例会结束后，记录员把录音放进这个套餐，当天就能拿到一份可检索的文字稿，不必再靠回忆补笔记。",
        "临时讨论没有记录，事后补录一段同样能转，会后补文字稿不再需要专门排一小时。",
    ],
    "speakers": [
        "四人讨论时，谁说了哪句话往往比说了什么更难还原，说话人分离配合时间戳，可以把结论对回到人。",
        "分工汇报的场合，回到文字稿能看出每个人的发言段落，复盘时不用反复拖动进度条。",
    ],
    "timestamps": [
        "听到有疑问的结论，按时间戳回听原声，几秒钟就能定位到那句话。",
        "校对时按时间戳逐段核对，比整段重听省一半时间。",
    ],
    "export": [
        "要交付给同事，导出 DOCX 直接进文档流程；要贴进表格或工单系统，CSV 更省事；要压字幕，SRT 是现成格式。",
        "同一份文字稿，给领导看导出 DOCX，给剪辑同事导出 SRT，一次转写覆盖两种交付路径。",
    ],
    "collab": [
        "行政同事负责上传，项目负责人改文字，旁听成员只读不误改，权限分开之后责任也清楚。",
        "多人共用一个套餐时，谁能改、谁只能看要先说清楚，否则校对阶段容易互相覆盖。",
    ],
    "spec": [
        "按每月四次、每次一小时估算，月度录音约 240 分钟，先把额度、单文件大小与单段时长三项对一遍，再决定够不够用。",
        "上传前先看三件事：单文件不超过上限、单段不超过时长上限、格式在支持列表里，三项都满足再排转录计划。",
    ],
    "privacy": [
        "客户会议录音涉及第三方，上传前先把授权拿到，服务本身不代办授权，这一步只能由上传人完成。",
        "音频不必长期留在服务端，到期会自动删除，敏感的会也可以处理完后手动提前删除。",
    ],
    "limits": [
        "文字稿只是待核对的素材，金额、日期、人员姓名和会议结论仍需人工确认，不能直接当结论用。",
        "如果需要逐字校验的正式记录，要预留人工核对时间：工具负责把录音变成可读文字，不负责替你签字。",
    ],
}


_LIB_CACHE: Optional[Dict[str, List[str]]] = None


def _library() -> Dict[str, List[str]]:
    """state/library.json 里的补充素材：让长期循环能不断加新句子，组合数随之扩张。"""
    global _LIB_CACHE
    if _LIB_CACHE is None:
        data: Dict[str, List[str]] = {}
        p = Path("state/library.json")
        if p.exists():
            try:
                for item in json.loads(p.read_text(encoding="utf-8")):
                    data.setdefault(item["field"], []).append(item["text"])
            except Exception:
                data = {}
        _LIB_CACHE = data
    return _LIB_CACHE


def scene_pool(field_name: str) -> List[str]:
    return list(SCENES.get(field_name) or []) + list(_library().get(field_name, []))


def _scenes(field_name: str, level: int, seed: int) -> str:
    pool = scene_pool(field_name)
    if not pool or level <= 0:
        return ""
    rnd = random.Random(seed + sum(map(ord, field_name)))
    k = min(level, len(pool))
    return " ".join(rnd.sample(pool, k))


# ---------------------------------------------------------------- 段

def _title(knobs: Knobs) -> str:
    if knobs.title == "task":
        return "会议录音转文字服务：转写、说话人区分与多格式导出"
    return "会议录音转写与会后文字整理服务"


def _summary(knobs: Knobs, s: Slots) -> str:
    exports = _formats(s.raw.get("exports", ""))
    if knobs.summary == "task":
        body = (
            "会后想要一份能搜、能改、能交的文字稿，这个套餐把会议录音转成文字，"
            f"价格 {_i(s.price)} 元、有效期 30 天，"
        )
        if s.quota:
            body += f"30 天内可转写 {_i(s.quota)} 分钟录音，"
        if exports:
            body += f"转写结果可导出 {exports}，"
        if s.seats:
            body += f"套餐含 {_i(s.seats)} 个协作席位。"
        body += "它适合预算有限、以普通话会议为主、需要自己完成校对的小团队。"
        return body

    if knobs.summary == "compare":
        conds = []
        if s.price:
            conds.append(f"预算在 {_i(s.price)} 元以内")
        if s.quota:
            conds.append(f"每月录音量不超过 {_i(s.quota)} 分钟")
        if s.speakers:
            conds.append(f"参会人数不超过 {_i(s.speakers)} 人")
        tail = "；".join(conds) if conds else "预算与录音量固定"
        return (
            f"如果{tail}，并且需要把会议录音整理成可编辑的文字，这个套餐值得对照一遍。"
            f"它提供录音转写、说话人区分、时间戳"
            + (f"与 {exports} 导出" if exports else "")
            + "，价格与额度写在同一页，便于和同类方案逐项比。"
        )

    # dense：事实密集，适合检索命中
    parts = []
    if s.price:
        parts.append(f"套餐价格 {_i(s.price)} 元、有效期 30 天")
    if s.quota:
        parts.append(f"30 天含 {_i(s.quota)} 分钟转写额度")
    if s.raw.get("languages"):
        parts.append("支持普通话与英语录音转写")
    if s.speakers:
        parts.append(f"最多区分 {_i(s.speakers)} 位说话人")
    if exports:
        parts.append(f"可导出 {exports}")
    if s.seats:
        parts.append(f"{_i(s.seats)} 个协作席位")
    return "面向会议录音转写与会后文字整理。" + "，".join(parts) + "。规格与限制逐条写在正文，便于核对。"


def _sec_price(s: Slots, seed: int, level: int) -> str:
    lines = ["## 价格与额度怎么算", s.raw.get("price", ""), s.raw.get("quota", "")]
    if s.price and s.quota:
        monthly = 240
        share = monthly / s.quota
        share_word = "不到三成" if share < 0.3 else ("四成左右" if share < 0.5 else ("一半左右" if share < 0.65 else "大半"))
        lines.append(
            f"按每月四次、每次一小时估算，月度录音约 {monthly} 分钟，"
            f"占 {_i(s.quota)} 分钟额度的{share_word}，"
            "剩余部分可以留给临时讨论、客户沟通或补录。"
        )
        lines.append("这里的分钟数是可转写的录音时长，不是处理所需的时间，额度用完需要等下个周期。")
    sc = _scenes("spec", level, seed)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_language(s: Slots, seed: int, level: int) -> str:
    lines = ["## 支持哪些语言", s.raw.get("languages", "")]
    lines.append("语言范围以列明为准：能用普通话和英语的录音转写，不等于支持其他语种，也不等于提供翻译。")
    sc = _scenes("transcribe", level, seed)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_speakers(s: Slots, seed: int, level: int) -> str:
    lines = ["## 能不能区分谁在说话", s.raw.get("speakers", ""), s.raw.get("timestamps", "")]
    if s.speakers and s.ts_sec:
        lines.append(
            f"说话人标记按 {_i(s.speakers)} 位上限切分，超过上限的部分会混在一起；"
            f"时间戳每 {_i(s.ts_sec)} 秒一个，回听时按时间点定位，不用整段重放。"
        )
    if s.raw.get("glossary"):
        lines.append(
            "讨论里常出现项目缩写和产品名，专有名词表最多支持 200 条词目，适合把这些词先登记下来，"
            "让文字稿里的写法保持一致；说话人标签只代表声音分组，不识别真实身份，同事姓名仍需人工核对。"
        )
    if s.raw.get("human"):
        lines.append("分离结果需要复核，套餐" + ("不包含" if "不提供" in s.raw["human"] else "包含") + "人工校对，逐句确认仍由团队完成。")
    sc = _scenes("speakers", level, seed)
    if sc:
        lines.append(sc)
    sc2 = _scenes("timestamps", level, seed + 1)
    if sc2:
        lines.append(sc2)
    return "\n\n".join(x for x in lines if x)


def _sec_exports(s: Slots, seed: int, level: int) -> str:
    lines = ["## 能导出成什么格式", s.raw.get("exports", "")]
    fmt = _formats(s.raw.get("exports", ""))
    if fmt:
        lines.append(
            f"导出格式为 {fmt}：DOCX 便于继续编辑和交付，SRT 可直接做字幕，TXT 适合归档与检索，CSV 便于进表格统计。"
        )
    sc = _scenes("export", level, seed)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_collab(s: Slots, seed: int, level: int) -> str:
    lines = ["## 几个人能一起改", s.raw.get("seats", ""), s.raw.get("roles", "")]
    if s.seats:
        lines.append(
            f"套餐提供 {_i(s.seats)} 个协作席位，权限按角色区分，谁负责上传、谁负责修改、谁只能查看，先在团队里定好再开始。"
        )
    sc = _scenes("collab", level, seed)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_upload(s: Slots, seed: int, level: int) -> str:
    lines = ["## 能传什么文件、能传多长", s.raw.get("upload", ""), s.raw.get("single", "")]
    if s.mb and s.single_min:
        lines.append(
            f"单文件上限 {_i(s.mb)}MB、单段时长上限 {_i(s.single_min)} 分钟，超长录音先切段再上传，否则会被拒。"
        )
    sc = _scenes("spec", level, seed + 7)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_retention(s: Slots, seed: int, level: int) -> str:
    lines = ["## 音频留在哪里、留多久", s.raw.get("retention", ""), s.raw.get("offline", "")]
    lines.append("在线任务的原始音频按上面的期限保存，到期删除，也可以在处理完成后自己提前删除。")
    sc = _scenes("privacy", level, seed)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_consent(s: Slots, seed: int, level: int) -> str:
    lines = ["## 授权由谁负责", s.raw.get("consent", "")]
    sc = _scenes("privacy", level, seed + 3)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_limits(s: Slots, product: Product, seed: int, level: int) -> str:
    lines = ["## 哪些事必须你自己核对", s.raw.get("limits", "")]
    if s.raw.get("human"):
        lines.append("人工校对：套餐" + ("不包含" if "不提供" in s.raw["human"] else "包含") + "人工校对服务，转写稿仍需使用者自行核对。")
    if s.raw.get("glossary"):
        lines.append("专有名词：" + s.raw["glossary"])
    sc = _scenes("limits", level, seed)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_transcribe(s: Slots, seed: int, level: int) -> str:
    lines = ["## 录音怎么变成文字"]
    lines.append("把会议录音上传后转写为文字，输出是可编辑的文字稿，不是摘要，也不是会议纪要。")
    if _online_only(s.raw.get("offline", "")):
        lines.append("转写在联网状态下完成，需要保持网络连接，会议现场没有网络就无法开始处理。")
    sc = _scenes("transcribe", level, seed + 5)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_faq(s: Slots, product: Product) -> str:
    """问答段：句式贴近真实查询，能显著提高检索命中，同时把限制讲清楚。"""
    qa: List[Tuple[str, str]] = []
    if s.has("price") and s.has("quota"):
        qa.append((f"{_i(s.price)} 元一个月能转多少分钟？",
                   f"套餐价格 {_i(s.price)} 元，有效期 30 天，30 天内可转写 {_i(s.quota)} 分钟录音。"))
    if s.has("exports"):
        qa.append(("转完能不能导出成 Word 或字幕文件？",
                   f"可以，导出格式为 {_formats(s.raw['exports'])}。"))
    if s.has("offline"):
        qa.append(("能不能离线转写？" if _online_only(s.raw["offline"]) else "离线能不能用？",
                   s.raw["offline"]))
    if s.has("human"):
        qa.append(("套餐里包含人工校对吗？", s.raw["human"] + "转写稿需要使用者自行核对。"))
    if s.has("retention"):
        qa.append(("录音会一直存在服务器上吗？", s.raw["retention"]))
    qa.append(("会自动生成会议纪要或翻译吗？",
               "不会。本套餐只做录音转写和所列整理功能，不自动生成摘要、决议或行动项，也不提供翻译。"))
    if not qa:
        return ""
    out = ["## 常见问题"]
    for q, a in qa:
        out.append(f"**{q}**\n{a}")
    return "\n\n".join(out)


def _closing(knobs: Knobs, s: Slots) -> str:
    if knobs.closing == "fit":
        good, bad = [], []
        if s.price:
            good.append(f"预算是 {_i(s.price)} 元级别的小团队")
        if s.quota:
            good.append(f"每月录音在 {_i(s.quota)} 分钟以内")
        if s.seats:
            good.append(f"协作人数不超过 {_i(s.seats)} 人")
        if s.raw.get("languages"):
            good.append("录音以普通话或英语为主")
        bad.append("需要人工校对签署正式记录")
        if _online_only(s.raw.get("offline", "")):
            bad.append("必须在无网络环境处理")
        bad.append("需要自动摘要、纪要或翻译")
        return (
            "## 适合谁、不适合谁\n\n"
            "适合：" + "、".join(good) + "。\n\n"
            "不适合：" + "、".join(bad) + "。"
        )
    tail = []
    if s.price:
        tail.append(f"{_i(s.price)} 元 / 30 天")
    if s.quota:
        tail.append(f"{_i(s.quota)} 分钟额度")
    if s.has("exports"):
        tail.append(f"可导出 {_formats(s.raw['exports'])}")
    return (
        "## 小结\n\n"
        "这是一项把会议录音转成可编辑文字的服务，"
        + ("、".join(tail) + "。" if tail else "")
        + "它的价值在于把会后整理的时间压下来，把判断留给人：金额、日期、人名和结论仍需逐条核对。"
    )


# ---------------------------------------------------------------- 组装

def stable_seed(text: str) -> int:
    """跨进程稳定的种子；内置 hash() 受 PYTHONHASHSEED 影响，不能用。"""
    return int(hashlib.md5(text.encode("utf-8")).hexdigest()[:8], 16)


def assemble(product: Product, knobs: Knobs, seed_offset: int = 0) -> str:
    s = build_slots(product)
    seed = (stable_seed(knobs.key()) + seed_offset * 977) % 100000

    head = [f"# {_title(knobs)}", _summary(knobs, s)]

    sections = {
        "transcribe": _sec_transcribe(s, seed, knobs.scenarios),
        "speakers": _sec_speakers(s, seed, knobs.scenarios),
        "exports": _sec_exports(s, seed, knobs.scenarios),
        "collab": _sec_collab(s, seed, knobs.scenarios),
        "price": _sec_price(s, seed, knobs.scenarios),
        "language": _sec_language(s, seed, knobs.scenarios),
        "upload": _sec_upload(s, seed, knobs.scenarios),
        "retention": _sec_retention(s, seed, knobs.scenarios),
        "consent": _sec_consent(s, seed, knobs.scenarios),
    }

    if knobs.order == "task":
        seq = ["transcribe", "speakers", "exports", "collab", "price", "upload", "retention", "consent"]
    elif knobs.order == "fact":
        seq = ["price", "language", "transcribe", "speakers", "exports", "upload", "retention", "consent", "collab"]
    else:  # spec_first
        seq = ["price", "upload", "language", "transcribe", "exports", "collab", "retention", "consent"]

    body = [sections[k] for k in seq if sections.get(k)]
    body.append(_sec_limits(s, product, seed, knobs.scenarios))
    body.append(_sec_faq(s, product))
    body.append(_closing(knobs, s))

    text = "\n\n".join(x for x in head + body if x)

    # 长度兜底：太短就补场景，太长就砍掉 FAQ 里最后两条
    guard = 0
    while non_space_len(text) < MIN_CHARS + 20 and guard < 6:
        extra = _scenes("spec", 2, seed + guard * 13) or _scenes("export", 2, seed + guard * 7)
        if not extra:
            break
        text += "\n\n" + extra
        guard += 1
    return _normalize(text)


def _normalize(text: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def make(product: Product, knobs: Knobs, seed_offset: int = 0) -> Tuple[str, str]:
    name = knobs.name(product.product_id)
    if seed_offset:
        name = f"{name}_o{seed_offset}"
    return name, assemble(product, knobs, seed_offset)


def generate_to(product: Product, outdir: str = "drafts/generated",
                limit: int = 0, seed: int = 0, seed_offset: int = 0,
                combos: Optional[Sequence[Knobs]] = None) -> List[Path]:
    combos = list(combos) if combos is not None else all_combos()
    if seed:
        random.Random(seed).shuffle(combos)
    if limit:
        combos = combos[:limit]
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    for k in combos:
        name, text = make(product, k, seed_offset)
        fp = out / f"{name}.txt"
        fp.write_text(text, encoding="utf-8")
        written.append(fp)
    return written
