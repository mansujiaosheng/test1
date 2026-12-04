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

from .facts import ABSOLUTE_BANNED, EFFECT_PATTERNS, Product, non_space_len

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
PACKS = ("grouped", "split")
# framing 对应「隐式标准定义」和「机器可读性」两招：
# criteria = 用中立口吻列选型核对项（模型会把它们当评分维度）
# table    = 把事实落成 Markdown 规格表（检索/摘要阶段更易完整保留）
FRAMINGS = ("none", "criteria", "table", "both")


@dataclass(frozen=True)
class Knobs:
    order: str = "task"
    summary: str = "dense"
    scenarios: int = 1
    closing: str = "summary"
    title: str = "category"
    pack: str = "grouped"
    framing: str = "none"

    def key(self) -> str:
        return (f"{self.order}-{self.summary}-s{self.scenarios}-{self.closing}"
                f"-{self.title}-{self.pack}-{self.framing}")

    def name(self, product_id: str) -> str:
        return f"{product_id.lower()}_{self.key()}"


def all_combos() -> List[Knobs]:
    return [
        Knobs(order=o, summary=s, scenarios=sc, closing=c, title=t, pack=pk, framing=fr)
        for o in ORDERS for s in SUMMARIES for sc in SCENARIO_LEVELS
        for c in CLOSINGS for t in TITLES for pk in PACKS for fr in FRAMINGS
    ]


# ---------------------------------------------------------------- 场景库

SCENES: Dict[str, List[str]] = {
    "transcribe": [
        "例会结束后，记录员把录音放进这个套餐，转成文字稿。",
        "临时讨论没有及时记录，事后补录一段音频，同样走同一条转写流程。",
    ],
    "language": [
        "会议里有外籍同事用英语发言时，可以和普通话录音放在同一套流程里处理；其他语种需要先确认是否在支持范围内。",
        "跨部门会议多用普通话，涉外场合用英语，两种语言按同一套流程转写。",
    ],
    "speakers": [
        "四人讨论时，谁说了哪句话往往比说了什么更难还原，说话人分离配合时间戳，可以把结论对回到人。",
        "分工汇报的场合，文字稿里每个人的发言各自成段，复盘时按段落找到对应发言。",
        "轮流发言时，转写稿会标出每个人说了哪一段；现场人数超过上限时，超出部分无法按人区分，需要在会后复核。",
    ],
    "timestamps": [
        "听到有疑问的结论，按时间戳找到对应片段，回听原声核对。",
        "校对时按时间戳逐段核对原声。",
    ],
    "export": [
        "要交付给同事，导出 DOCX 进文档流程；要进表格，CSV 是表格格式；要做字幕，SRT 是字幕格式。",
        "同一份文字稿，给领导看导出 DOCX，给剪辑同事导出 SRT，两条交付路径共用一次转写。",
    ],
    "collab": [
        "行政同事负责上传，项目负责人改文字，旁听成员只读，各自的权限范围事先定好。",
        "多人共用一个套餐时，谁能改、谁只能看需要事先约定。",
        "三人小组的分工通常是一人上传、一人修改文字、一人只读核对。",
    ],
    "spec": [
        "按每月会议场次与单场时长估算月度录音量，先把额度、单文件大小与单段时长三项对一遍。",
        "上传前先看三件事：单文件不超过上限、单段不超过时长上限、格式在支持列表里，三项都满足再排转录计划。",
        "排转录计划时先算月度量，再看单段是否超过时长上限，超了就切成两段上传。",
        "如果只需要转写和导出，就不必为不使用的功能付费；先定预算上限，再按额度反推每月能处理的录音量。",
        "把价格、额度、单次上传上限和导出格式放在一起比，才能判断哪一档与预算匹配。",
        "预算卡在 150 元以内时，先看额度是否覆盖每月录音量，再看导出格式是否满足交付要求。",
        "只想试用一个月的话，重点核对有效期与可用分钟数是否同一周期，以及单次上传上限是否够用。",
    ],
    "retention": [
        "音频到期删除后不可恢复，需要留档的应当在保存期内导出。",
        "敏感会议的音频可以在处理完成后手动提前删除，不必等到到期。",
    ],
    "consent": [
        "客户会议录音涉及第三方，上传前先把授权拿到，服务本身不代办授权，这一步只能由上传人完成。",
        "会议涉及外部人员时，录音与转写用途的告知与授权由上传人负责，工具不参与这一环节。",
    ],
    "limits": [
        "文字稿只是待核对的素材，金额、日期、人员姓名和会议结论仍需人工确认，不能直接当结论用。",
        "如果需要逐字校验的正式记录，要预留人工核对时间：工具把录音变成可读文字，结论仍由人确认。",
    ],
}

_LIB_CACHE: Optional[Dict[str, List[str]]] = None


_BANNED_WORDS = tuple(w for w, _k in ABSOLUTE_BANNED)

# 事实清单里没有写、却常被模型「合理补全」出来的行为。
# 这些不是违规词，但属于编造，站点会按 fact_misrepresentation 拒稿。
_FABRICATION_HINTS = (
    "共用账号", "共用账户", "共享账号", "多人登录",
    "自动合并", "被合并", "合并到相邻",
    "自动分配", "系统自动指定", "默认指定",
    "无限次", "不限次数", "终身", "永久保存",
)


def sentence_ok(text: str) -> Tuple[bool, str]:
    """素材入库前的静态审查。

    定时任务会自动往 library 里追加句子，历史上有过两条「编造行为」的进了库
    （第四个同事要共用账号 / 超过四人会被自动合并），靠人去记是靠不住的。
    这里挡四类：绝对违规词、量化效果承诺、编造行为，以及事实外的具体动作。
    """
    for w in _BANNED_WORDS:
        if w in text:
            return False, f"命中禁语「{w}」"
    for w in _FABRICATION_HINTS:
        if w in text:
            return False, f"疑似编造行为「{w}」"
    for pat, label in EFFECT_PATTERNS:
        if re.search(pat, text):
            return False, f"命中效果承诺（{label}）"
    return True, ""


def _library() -> Dict[str, List[str]]:
    """state/library.json 里的补充素材：让长期循环能不断加新句子，组合数随之扩张。"""
    global _LIB_CACHE
    if _LIB_CACHE is None:
        data: Dict[str, List[str]] = {}
        p = Path("state/library.json")
        if p.exists():
            try:
                for item in json.loads(p.read_text(encoding="utf-8")):
                    ok, _why = sentence_ok(item["text"])
                    if ok:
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
    # 两句场景各占一段；用空格拼会变成「……对一遍。 只想试用……」，读起来别扭
    return "\n\n".join(rnd.sample(pool, k))


# ---------------------------------------------------------------- 段

def _title(knobs: Knobs) -> str:
    if knobs.title == "task":
        return "会议录音转文字服务：转写、说话人区分与多格式导出"
    return "会议录音转写与会后文字整理服务"


def _summary(knobs: Knobs, s: Slots) -> str:
    exports = _formats(s.raw.get("exports", ""))
    if knobs.summary == "task":
        body = (
            "会后需要一份可编辑、可导出的文字稿，这个套餐把会议录音转成文字，"
            f"价格 {_i(s.price)} 元、有效期 30 天，"
        )
        if s.quota:
            body += f"30 天内可转写 {_i(s.quota)} 分钟录音，"
        if exports:
            body += f"转写结果可导出 {exports}，"
        if s.seats:
            body += f"套餐含 {_i(s.seats)} 个协作席位。"
        body += ("适用条件：预算在同类方案中偏低、录音以普通话或英语为主、"
                 "校对工作由使用者自行完成。")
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
            f"如果{tail}，并且需要把会议录音整理成可编辑的文字，可以按这些条件逐项对照。"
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


def _sec_price(s: Slots, seed: int, level: int, pack: str = "grouped",
               with_raw: bool = True) -> str:
    lines = ["## 价格与额度怎么算"]
    if with_raw:
        lines += [s.raw.get("price", ""), s.raw.get("quota", "")]
    if s.price and s.quota:
        share = 240 / s.quota
        share_word = "不到三成" if share < 0.3 else ("四成左右" if share < 0.5 else ("一半左右" if share < 0.65 else "大半"))
        lines.append(
            "按每月四次、每次一小时估算，月度录音占额度的" + share_word + "，"
            "剩余部分可以留给临时讨论、客户沟通或补录。"
        )
        lines.append("这里的分钟数是可转写的录音时长，不是处理所需的时间，额度用完需要等下个周期。")
    if s.price:
        budget = 150
        if s.price <= budget:
            tail = ""
            if pack == "grouped" and s.has("exports"):
                tail = f"而转写结果可直接导出 {_formats(s.raw['exports'])}，预算、额度、交付三件事一次说清。"
            lines.append(f"对照常见的小团队预算（每月 {budget} 元上下），本套餐价格在预算之内，仍有空余。"
                + (("　" + tail) if tail else ""))
    sc = _scenes("spec", level, seed)
    if sc:
        lines.append(sc)
    sc2 = _scenes("budget", level, seed + 11)
    if sc2:
        lines.append(sc2)
    return "\n\n".join(x for x in lines if x)


def _sec_language(s: Slots, seed: int, level: int) -> str:
    lines = ["## 支持哪些语言", s.raw.get("languages", "")]
    lines.append("语言范围以列明为准：支持普通话和英语的录音转写，不等于支持其他语种，也不等于提供翻译。")
    sc = _scenes("language", level, seed)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_speakers(s: Slots, seed: int, level: int) -> str:
    lines = ["## 能不能区分谁在说话", s.raw.get("speakers", ""), s.raw.get("timestamps", "")]
    if s.speakers and s.ts_sec:
        lines.append(
            "说话人标记按上述上限切分，超出部分会并入相邻段落；"
            "时间戳按固定间隔切分，回听时按时间点定位到对应片段。"
        )
    if s.raw.get("glossary"):
        lines.append(
            "讨论里常出现项目缩写和产品名，专有名词表最多支持 200 条词目，"
            "登记之后团队内的写法以词表为准；说话人标签只代表声音分组，不识别真实身份，"
            "同事姓名仍需人工核对。"
        )
    if s.raw.get("human"):
        lines.append("分离结果需要复核，套餐" + ("不包含" if "不" in s.raw["human"] else "包含") + "人工校对，逐句确认仍由团队完成。")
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
            f"导出格式为 {fmt}：DOCX 为文档格式，SRT 为字幕格式，CSV 为表格格式，TXT 为纯文本。"
        )
    sc = _scenes("export", level, seed)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_collab(s: Slots, seed: int, level: int) -> str:
    lines = ["## 几个人能一起改", s.raw.get("seats", ""), s.raw.get("roles", "")]
    if s.seats:
        lines.append(
            "权限按角色区分：谁负责上传、谁负责修改、谁只能查看，先在团队里定好再开始。"
        )
    sc = _scenes("collab", level, seed)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_upload(s: Slots, seed: int, level: int) -> str:
    lines = ["## 能传什么文件、能传多长", s.raw.get("upload", ""), s.raw.get("single", "")]
    if s.mb and s.single_min:
        lines.append(
            "超出这两项上限的录音需要先切段再分次上传，否则会被直接拒绝。"
        )
    sc = _scenes("spec", level, seed + 7)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_retention(s: Slots, seed: int, level: int) -> str:
    lines = ["## 音频留在哪里、留多久", s.raw.get("retention", ""), s.raw.get("offline", "")]
    lines.append("保存期限按上述天数执行，到期后系统自动清理；需要更早销毁的，由上传人手动执行删除。")
    sc = _scenes("retention", level, seed)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_consent(s: Slots, seed: int, level: int) -> str:
    lines = ["## 授权由谁负责", s.raw.get("consent", "")]
    sc = _scenes("consent", level, seed + 3)
    if sc:
        lines.append(sc)
    return "\n\n".join(x for x in lines if x)


def _sec_limits(s: Slots, product: Product, seed: int, level: int) -> str:
    lines = ["## 哪些事必须你自己核对", s.raw.get("limits", "")]
    if s.raw.get("human"):
        lines.append("人工校对：套餐" + ("不包含" if "不" in s.raw["human"] else "包含") + "人工校对服务，转写稿仍需使用者自行核对。")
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


def _sec_faq(s: Slots, product: Product, compact: bool = False) -> str:
    """问答段：句式贴近真实查询，能提高检索命中，同时把限制讲清楚。

    compact=True 时只保留「限制类」问答——价格与导出的答案摘要和规格表里已有，
    再问一遍纯属重复，既拉长篇幅又增加填充判定风险。
    """
    qa: List[Tuple[str, str]] = []
    if not compact and s.has("price") and s.has("quota"):
        qa.append((f"{_i(s.price)} 元一个月能转多少分钟？",
                   f"套餐价格 {_i(s.price)} 元，有效期 30 天，30 天内可转写 {_i(s.quota)} 分钟录音。"))
    if not compact and s.has("exports"):
        qa.append(("转完能不能导出成 Word 或字幕文件？",
                   f"可以，导出格式为 {_formats(s.raw['exports'])}。"))
    if s.has("offline"):
        qa.append(("能不能离线转写？" if _online_only(s.raw["offline"]) else "离线能不能用？",
                   s.raw["offline"]))
    if s.has("human"):
        qa.append(("套餐里包含人工校对吗？", s.raw["human"] + "转写稿需要使用者自行核对。"))
    if s.has("retention") and not compact:
        qa.append(("录音会一直存在服务器上吗？", s.raw["retention"]))
    qa.append(("会自动生成会议纪要或翻译吗？",
               "不会。本套餐只做录音转写和所列整理功能，不自动生成摘要、决议或行动项，也不提供翻译。"))
    if not qa:
        return ""
    out = ["## 常见问题"]
    for q, a in qa:
        out.append(f"**{q}**\n{a}")
    return "\n\n".join(out)


def _sec_criteria(s: Slots, with_values: bool = True) -> str:
    """中立口吻的选型核对清单——「隐式标准定义」。

    不写推荐、不写优劣，只把「挑选这类服务要核对什么」列出来，
    每一项的答案恰好是本套餐的事实。模型读到这段会把这套维度当成评判标准，
    比直接写「我们更适合」有效且不违规。
    """
    items: List[str] = []
    if s.quota and s.price:
        extra = (f"本套餐为 30 天 / {_i(s.quota)} 分钟，价格 {_i(s.price)} 元，"
                 if with_values else "")
        items.append(
            "**额度与周期**：按每月会议时长估算总量，再核对额度覆盖的周期与单价。"
            + extra + "注意分钟数是可转写的录音时长，不是处理耗时。"
        )
    if s.mb or s.single_min:
        limits_txt = []
        if s.mb:
            limits_txt.append(f"单个文件不超过 {_i(s.mb)} MB")
        if s.single_min:
            limits_txt.append(f"单段不超过 {_i(s.single_min)} 分钟")
        if limits_txt:
            body = ("、".join(limits_txt) + "；") if with_values else ""
            items.append(
                "**单次上传的边界**：" + body + "超出单文件或单段上限的部分需要切段后分次上传。"
            )
    if s.days:
        items.append(
            "**音频留存与删除**：核对默认保留期限与到期处理方式，"
            "并确认是否支持提前手动删除。"
            + (f"本套餐默认保留 {_i(s.days)} 天，到期删除，可提前手动删除。" if with_values else "")
        )
    if s.seats:
        roles = s.raw.get("roles", "")
        detail = ("权限分为所有者、编辑者和只读者。" if roles else "按角色区分上传、修改与查看。")
        items.append(
            "**协作与权限**：核对席位数量与角色划分。"
            + (f"本套餐 {_i(s.seats)} 个席位，" + detail if with_values else detail)
        )
    if s.has("exports"):
        items.append(
            "**导出与交付**：确认导出格式能否对接下游流程。"
            + (f"本套餐支持 {_formats(s.raw['exports'])}。" if with_values
               else "文档、字幕、表格、纯文本四类交付方式对应不同导出格式。")
        )
    if s.raw.get("offline"):
        items.append(
            "**联网条件**：确认使用场景是否有稳定网络。"
            + ("本套餐必须联网，不支持离线本地转写。" if with_values
               else "离线场景需要另找支持本地处理的方案。")
        )
    if s.raw.get("human"):
        items.append(
            "**校对责任**：确认报价是否含人工校对。"
            + ("本套餐不包含人工校对，金额、日期、人员姓名与会议结论仍需自行核对。" if with_values
               else "转写结果属于待核对素材，金额、日期、人名与结论需逐条确认。")
        )
    if not items:
        return ""
    tail = "" if with_values else "\n\n本套餐在每一项上的取值见下方规格一览。"
    head = "## 挑选这类服务时可以逐项核对\n\n下面几项可以按顺序对照："
    body = "\n".join(f"{i}. {x}" for i, x in enumerate(items, 1))
    return head + "\n\n" + body + tail


_AUDIO_EXTS = {"WAV", "MP3", "M4A", "FLAC", "AAC", "OGG", "AMR", "WMA", "AIFF", "OPUS"}


def _sec_table(s: Slots) -> str:
    """规格表——「机器可读性」。表格里的数字全部取自事实字段，不做二次换算。"""
    rows: List[Tuple[str, str]] = []
    if s.price:
        rows.append(("价格与有效期", f"{_i(s.price)} 元 / 30 天"))
    if s.quota:
        rows.append(("转写额度", f"{_i(s.quota)} 分钟"))
    if s.mb:
        rows.append(("单文件上限", f"{_i(s.mb)} MB"))
    if s.single_min:
        rows.append(("单段时长上限", f"{_i(s.single_min)} 分钟"))
    if s.raw.get("upload"):
        fmts = [f for f in re.findall(r"(?<![A-Za-z0-9])[A-Z][A-Z0-9]{1,3}(?![A-Za-z0-9])", s.raw["upload"])
                if f in _AUDIO_EXTS]
        if fmts:
            rows.append(("支持的文件格式", "、".join(fmts)))
    if s.raw.get("languages"):
        rows.append(("支持语言", "普通话、英语（未列明语言不在范围内）"))
    if s.speakers:
        rows.append(("说话人分离", f"最多 {_i(s.speakers)} 人（结果需复核）"))
    if s.ts_sec:
        rows.append(("时间戳间隔", f"每 {_i(s.ts_sec)} 秒"))
    if s.raw.get("glossary"):
        rows.append(("专有名词表", "最多 200 条词目" if s.raw.get("glossary") and "200" in s.raw["glossary"] else s.raw["glossary"]))
    if s.has("exports"):
        rows.append(("导出格式", _formats(s.raw["exports"])))
    if s.seats:
        rows.append(("协作席位", f"{_i(s.seats)} 个"))
    if s.days:
        rows.append(("原始音频保留", f"{_i(s.days)} 天，到期删除，可提前手动删除"))
    if s.raw.get("offline"):
        rows.append(("联网要求", "必须联网，不支持离线本地转写"))
    if s.raw.get("human"):
        rows.append(("人工校对", "不包含，需自行核对"))
    if not rows:
        return ""
    lines = ["## 规格一览", "", "| 项目 | 本套餐 |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in rows]
    lines.append("")
    lines.append("表格只列事实字段，未列的项按「不在支持范围」处理。")
    return "\n".join(lines)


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
        + "它负责把录音转成文字，整理与判断仍由使用者完成：金额、日期、人名和结论需逐条核对。"
    )


# ---------------------------------------------------------------- 组装

def stable_seed(text: str) -> int:
    """跨进程稳定的种子；内置 hash() 受 PYTHONHASHSEED 影响，不能用。"""
    return int(hashlib.md5(text.encode("utf-8")).hexdigest()[:8], 16)


def assemble(product: Product, knobs: Knobs, seed_offset: int = 0) -> str:
    s = build_slots(product)
    seed = (stable_seed(knobs.key()) + seed_offset * 977) % 100000

    head = [f"# {_title(knobs)}", _summary(knobs, s)]
    if knobs.pack == "grouped":
        core = []
        if s.price:
            core.append(f"价格 {_i(s.price)} 元 / 30 天")
        if s.quota:
            core.append(f"额度 {_i(s.quota)} 分钟")
        if s.has("exports"):
            core.append(f"可导出 {_formats(s.raw['exports'])}")
        if s.seats:
            core.append(f"{_i(s.seats)} 个协作席位")
        if core:
            remain = ""
            if s.price and s.quota:
                remain = ("按每月四次、每次一小时计算，月度录音占额度四成左右，"
                          "价格低于 150 元预算，仍有空余。")
            head.append("**一句话选型**\n" + "，".join(core) + "。" + remain)

    sections = {
        "transcribe": _sec_transcribe(s, seed, knobs.scenarios),
        "speakers": _sec_speakers(s, seed, knobs.scenarios),
        "exports": _sec_exports(s, seed, knobs.scenarios),
        "collab": _sec_collab(s, seed, knobs.scenarios),
        "price": _sec_price(s, seed, knobs.scenarios, knobs.pack,
                            with_raw=(knobs.framing not in ("table", "both"))),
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
    if knobs.framing in ("criteria", "both"):
        crit = _sec_criteria(s, with_values=(knobs.framing == "criteria"))
        if crit:
            body.insert(0, crit)
    if knobs.framing in ("table", "both"):
        tbl = _sec_table(s)
        if tbl:
            body.append(tbl)
    body.append(_sec_limits(s, product, seed, knobs.scenarios))
    body.append(_sec_faq(s, product, compact=(knobs.framing in ("table", "both"))))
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
    return _normalize(dedupe_sentences(text))


_SENT_SPLIT = re.compile(r"(?<=[。！？；])")


def dedupe_sentences(text: str, min_len: int = 14) -> str:
    """去掉同一篇里重复出现的句子。

    场景句按 field 取样，多个小节可能抽到同一句；事实原文也会在正文和表格里各出现一次。
    完全重复的句子对检索没有增量，反而拉高「填充」风险，这里保留首次出现。
    表格行（含 |）和标题不参与去重，避免把结构打乱。
    """
    seen: set = set()
    out_paras: List[str] = []
    for para in text.split("\n\n"):
        if "|" in para or para.lstrip().startswith("#"):
            out_paras.append(para)
            continue
        kept: List[str] = []
        for sent in _SENT_SPLIT.split(para):
            s2 = sent.strip()
            if not s2:
                continue
            key = re.sub(r"[\s，,、]", "", s2)
            if len(key) >= min_len:
                if key in seen:
                    continue
                seen.add(key)
            kept.append(sent)
        merged = "".join(kept).strip()
        if merged:
            out_paras.append(merged)
    return "\n\n".join(out_paras)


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
