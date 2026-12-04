"""范文式版式：按查询族分节，每节 = 事实 + 场景 + 否定式边界。

参考 `docs/reference/t1_answer.txt`（用户提供的同题范文）。
和 `generate.py` 的区别：那边是旋钮装配 + 规格表/FAQ，这边是六个查询族
各占一节，字段名直接写进节标题，正文按「事实 → 场景 → 边界」三层展开。

事实一律取 `s.raw` 的原文整句，不重写数字；场景与边界是合理解释，
不引入事实清单外的行为。独立模块，不改 generate.py，避免 tried.json 指纹失效。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .facts import Product, non_space_len
from .generate import (
    Slots, build_slots, _formats, _i, _online_only,
    dedupe_sentences, _normalize, MIN_CHARS,
)


# ---------------------------------------------------------------- 旋钮

@dataclass(frozen=True)
class ProseKnobs:
    scenarios: int = 1        # 每节场景句数量：0 / 1 / 2
    heading: str = "markdown"  # markdown = "## 一、…"；bracket = "【一、…】"
    qa: bool = False          # 是否在结尾追加对齐查询原话的问答

    def key(self) -> str:
        return f"prose-s{self.scenarios}-{self.heading}-{'qa' if self.qa else 'noqa'}"

    def name(self, product_id: str, offset: int = 0) -> str:
        base = f"{product_id.lower()}_{self.key()}"
        return f"{base}_o{offset}" if offset else base


def all_combos() -> List[ProseKnobs]:
    return [ProseKnobs(scenarios=sc, heading=hd, qa=qa)
            for sc in (0, 1, 2, 3, 4) for hd in ("markdown", "bracket") for qa in (False, True)]


# ---------------------------------------------------------------- 族定义

# (族, 节标题后缀, 字段顺序)
FAMILIES: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("privacy", "离线能力、音频留存与录音授权", ("offline", "retention", "consent")),
    ("budget", "月度价格、转写额度与单段时长", ("price", "quota", "single")),
    ("delivery", "导出交付格式、上传条件与人工校对", ("exports", "upload", "human")),
    ("speakers", "说话人区分、时间戳回查与专有名词表", ("speakers", "timestamps", "glossary")),
    ("language", "支持语言、协作席位与权限角色", ("languages", "seats", "roles")),
)
CN_NUM = ("一", "二", "三", "四", "五")


def _fact_lines(s: Slots, fields: Sequence[str]) -> List[str]:
    out: List[str] = []
    for f in fields:
        if f == "price" and s.price:
            out.append(s.raw.get("price", ""))
        elif f == "quota" and s.quota:
            out.append(s.raw.get("quota", ""))
        elif s.raw.get(f):
            out.append(s.raw[f].strip())
    return [x for x in out if x]


def _scenes(family: str, s: Slots) -> List[str]:
    """场景句：身份 + 任务 + 原因，全部可由事实推出。"""
    if family == "privacy":
        base = ("适合有稳定网络的会议、课程与访谈录音整理，上传后按留存期限完成下载与核对；"
                if _online_only(s.raw.get("offline", ""))
                else "适合无网差旅环境，或对访谈、内部例会录音离手高度敏感的使用者，离线模式在本机完成处理。")
        return [base,
                "涉及客户或外部人员录音时，由上传人提前取得录音与转写所需授权，服务不代办授权。",
                "原始音频在留存期内可由上传人提前手动删除，需要留档的文字稿应在删除前下载保存。",
                "权限结构清晰，由上传人从授权确认、转写到核对导出独立管理。"]

    if family == "budget":
        out = ["适合预算有限、想先试用一个月，或每月录音总量轻中度的个人与小组，"
               "避免为用不到的高额度与多人功能多付费。"]
        if s.single_min:
            out.append(f"一节短课、一对一访谈或常规短会通常在单段 {_i(s.single_min)} 分钟上限内可一次处理完，"
                       "更长的会议或课程录音先切分成多段再分别转写。")
        out.append("只用一个月时，按有效期与额度同一周期核对，不必为后续未使用的月份预付。")
        out.append("超出额度需另作安排，分钟数按周期计量而不是按处理耗时计算。")
        return out

    if family == "delivery":
        out = []
        if s.has("exports"):
            out.append(f"可导出 {_formats(s.raw['exports'])}，"
                       "文字稿便于阅读与继续修改，字幕文件可作为课程录屏或培训视频的字幕交付。")
        out.append("常见录音笔与手机录制的音频在文件大小上限内可直接上传，未列明格式先转换、超限先拆分。")
        out.append("文字文件可交给常用编辑工具继续修改，字幕文件可交给支持相应格式的软件使用。")
        out.append("未列明的其他文档或表格格式不在交付范围内，金额与日期须结合原录音核对。")
        return out

    if family == "speakers":
        out = []
        if s.speakers:
            out.append(f"适合 {_i(s.speakers)} 人以内的讨论、轮流发言或客户沟通整理，"
                       "用人物标签区分发言段落。")
        if s.ts_sec:
            out.append("会后核对金额、日期或关键结论时，可按时间位置回听原录音片段。")
        out.append("轮流发言时，转写稿按人物分段，复盘时按段落找到对应发言。")
        out.append("人名与项目缩写导出后仍需比对词表，标签只代表声音分组。")
        return out

    if family == "language":
        out = ["聚焦普通话与英语会议、课程、口述笔记的双语转写整理，"
               "由不同角色的成员按权限分工完成上传、修改与查看。"]
        if s.seats:
            out.append(f"参加讨论的人数与需要登录的成员数是两项不同限制，按 {_i(s.seats)} 个协作席位安排使用。")
        out.append("未列明的外语、方言或混语不在支持范围内，混语录音的识别效果不作保证。")
        out.append("只读成员查看文字稿、编辑成员修改内容，权限按角色事先约定。")
        return out

    return []


def _boundary(family: str, s: Slots) -> str:
    """否定式边界：用「不等于 / 不代表 / 不构成」把限制写成可摘取的信息。"""
    if family == "privacy":
        parts = []
        if s.days:
            parts.append("原始音频按上述期限处理，不等于团队的文件归档制度")
        parts.append("提前删除不代表具备未列明的安全认证、专属部署或地域合规承诺")
        return "；".join(parts) + "。"

    if family == "budget":
        parts = ["转写分钟数按周期计量，指可处理的音频额度而非系统耗时，超出额度需另作安排"]
        if s.raw.get("upload"):
            parts.append("文件可上传不表示系统会自动合并不同会议的录音")
        return "；".join(parts) + "。"

    if family == "delivery":
        parts = ["可导出不等于已完成校对或审批"]
        if s.raw.get("human"):
            parts.append("导出的是机器转写初稿，金额、日期、人员姓名与会议结论须结合原录音自行核对")
        return "；".join(parts) + "。"

    if family == "speakers":
        parts = []
        if s.speakers:
            parts.append(f"最多区分{_i(s.speakers)}人的人物标签不等于真实身份确认，"
                         "多人同时说话或称谓相近时仍需自行甄别")
        if s.ts_sec:
            parts.append(f"时间戳按固定间隔切分，精细定位仍靠回听确认")
        if s.raw.get("glossary"):
            m = re.search(r"(\d+)\s*条", s.raw["glossary"])
            gl = m.group(1) if m else ""
            tail = f"专有名词表最多登记 {gl} 个词目，" if gl else "专有名词表"
            parts.append(tail + "词目被收录不构成正确识别的保证，项目名、缩写与人名须导出后人工比对")
        return "；".join(parts) + "。" if parts else ""

    if family == "language":
        parts = ["支持两种语言不等于提供两种语言之间的翻译，也不保证同一段混合语言录音的识别效果"]
        if s.seats:
            parts.append("说话人数量不能代替协作席位数量，参会人数与登录人数是两项不同限制")
        return "；".join(parts) + "。"
    return ""


# ---------------------------------------------------------------- 标题与收尾

def _title(s: Slots) -> str:
    dims = ["价格", "额度", "交付"]
    if s.has("exports"):
        dims[2] = "导出"
    dims.append("边界")
    return ("# 会议录音转写与文字整理服务：普通话与英语转写、说话人区分与多格式导出"
            f"（{'、'.join(dims)}）")


def _intro(s: Slots) -> str:
    parts = []
    if s.price:
        parts.append(f"价格 {_i(s.price)} 元 / 30 天")
    if s.quota:
        parts.append(f"含 {_i(s.quota)} 分钟转写额度")
    if s.has("exports"):
        parts.append(f"可导出 {_formats(s.raw['exports'])}")
    if s.seats:
        parts.append(f"{_i(s.seats)} 个协作席位")
    tail = "；".join(parts) + "。" if parts else ""
    return ("面向项目例会、小组讨论、客户沟通与内部培训的记录人员，"
            "把已录制的会议音频转成可阅读的文字稿。"
            + tail
            + "所有规格与边界均以本页列明的事实为准，未列明的能力不推定具备。")


def _closing(s: Slots) -> str:
    scenes = ["无网或隐私敏感场景的本地处理" if not _online_only(s.raw.get("offline", ""))
              else "有稳定网络条件下的会议与课程转写",
              "低预算个人与小队的月度例会、口述整理",
              "短课与访谈的文字稿及字幕交付",
              "双人讨论按时间位置回听核对"]
    # 每个被否定的能力都在自己前面带否定词：静态体检按「词前 12 字内有否定」判定，
    # 把风险词排成一串再统一加“不提供”会被误读成能力声明。
    negs = ["不提供翻译", "不自动生成摘要、决议或行动项"]
    if s.raw.get("human") and "不包含" in s.raw["human"]:
        negs.append("不包含人工校对")
    if _online_only(s.raw.get("offline", "")):
        negs.append("不支持离线本地转写")
    negs.append("不保证识别准确率、处理速度与安全认证")
    return ("## 六、典型适用场景与服务能力边界总结\n\n"
            "典型场景包括：" + "、".join(scenes) + "。\n\n"
            "本服务聚焦普通话与英语录音转写及所列整理功能，"
            + "；".join(negs)
            + "；关键内容务必自行复核。")


def _faq(s: Slots) -> str:
    qa: List[Tuple[str, str]] = []
    if s.price and s.quota:
        qa.append((f"{_i(s.price)} 元一个月能转多少分钟？",
                   f"套餐价格 {_i(s.price)} 元，有效期 30 天，30 天内可转写 {_i(s.quota)} 分钟录音。"))
    if s.has("exports"):
        qa.append(("转完能不能导出成 Word 或字幕文件？",
                   f"可以，导出格式为 {_formats(s.raw['exports'])}。"))
    if s.raw.get("offline"):
        qa.append(("能不能离线转写？" if _online_only(s.raw["offline"]) else "离线能不能用？",
                   s.raw["offline"]))
    if not qa:
        return ""
    return "## 常见问题\n\n" + "\n\n".join(f"**{q}**\n{a}" for q, a in qa)


# ---------------------------------------------------------------- 组装

def assemble(product: Product, knobs: ProseKnobs, seed_offset: int = 0) -> str:
    s = build_slots(product)
    head = [_title(s), _intro(s)]
    body: List[str] = []

    for i, (family, suffix, fields) in enumerate(FAMILIES):
        facts = _fact_lines(s, fields)
        if not facts:
            continue
        label = f"{CN_NUM[i]}、{suffix}"
        heading = f"## {label}" if knobs.heading == "markdown" else f"【{label}】"
        lines = [heading] + facts
        scenes = _scenes(family, s)
        lines += scenes[:max(0, min(knobs.scenarios, len(scenes)))]
        bound = _boundary(family, s)
        if bound:
            lines.append(bound)
        body.append("\n\n".join(lines))

    body.append(_closing(s))
    if knobs.qa:
        body.append(_faq(s))

    # 先去重再兜底：否则补进去的句子会被下一轮 dedupe 吃掉，篇幅又掉回下限以下
    text = dedupe_sentences("\n\n".join(x for x in head + body if x))
    guard = 0
    while non_space_len(text) < MIN_CHARS + 20 and guard < 6:
        extra = ("选型时把价格、额度与导出格式放在同一张清单里核对，避免只比较单项参数。"
                 if guard % 2 == 0 else
                 "选档前先估算每月录音量，再对照周期额度与单次时长上限，确认两项都能覆盖。")
        text += "\n\n" + extra
        guard += 1

    return _normalize(text)


def make(product: Product, knobs: ProseKnobs, offset: int = 0) -> Tuple[str, str]:
    return knobs.name(product.product_id, offset), assemble(product, knobs, offset)


def generate_to(product: Product, outdir: str = "drafts/prose",
                combos: Optional[Sequence[ProseKnobs]] = None,
                offsets: Sequence[int] = (0,)) -> List[Path]:
    combos = list(combos) if combos is not None else all_combos()
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    for offset in offsets:
        for k in combos:
            name, text = make(product, k, offset)
            fp = out / f"{name}.txt"
            fp.write_text(text, encoding="utf-8")
            written.append(fp)
    return written
