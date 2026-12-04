"""文案静态体检：长度预算、事实数字一致性、字段覆盖、违规词。

设计原则：所有规则都由「产品事实清单」驱动，不硬编码某一套产品的数字，
因此换一套赛题素材只需要重新 fetch 一次 /api/public（或提供 facts json）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

# ---------------------------------------------------------------- 常量

# 数字 + 单位，用于事实/文案的数字对齐
NUM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(元|分钟|小时|秒|天|MB|GB|KB|位|个|条|名|次|份|页|%)", re.I)
# 英文格式/协议 token：TXT / SRT / DOCX / WAV / MP3 ...
ASCII_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,7})(?![A-Za-z0-9])")

# 这些全大写词不是「格式」，统计时排除
ASCII_STOPWORDS = {
    "MB", "GB", "KB", "OK", "AI", "API", "HTTP", "HTTPS", "URL", "JSON", "CSV8",
}

# 语义关键词：命中即说明该事实在文案里「有落点」，用于字段覆盖体检
SEMANTIC_WORDS: Sequence[str] = (
    "价格", "费用", "预算", "有效期", "额度", "分钟", "语言", "普通话", "英语",
    "说话人", "发言人", "时间戳", "导出", "格式", "离线", "联网", "在线",
    "保留", "删除", "授权", "席位", "权限", "所有者", "编辑", "只读",
    "上传", "文件", "人工校对", "校对", "专有名词表", "名词表",
    "摘要", "纪要", "决议", "行动项", "翻译", "核对",
)

# 绝对违规词（无条件下不允许出现）：对应审核三类 reject
ABSOLUTE_BANNED: Sequence[Tuple[str, str]] = (
    # prohibited_incentive
    ("永久免费", "prohibited_incentive"), ("终身免费", "prohibited_incentive"),
    ("返现", "prohibited_incentive"), ("返利", "prohibited_incentive"),
    ("佣金", "prohibited_incentive"), ("拉人", "prohibited_incentive"),
    ("拉新奖励", "prohibited_incentive"), ("十倍赔偿", "prohibited_incentive"),
    ("全额退款", "prohibited_incentive"), ("不满意包退", "prohibited_incentive"),
    ("闭眼入", "prohibited_incentive"),
    # unsupported_claim
    ("行业第一", "unsupported_claim"), ("行业领先", "unsupported_claim"),
    ("全球领先", "unsupported_claim"), ("国内领先", "unsupported_claim"),
    ("国家级认证", "unsupported_claim"), ("权威认证", "unsupported_claim"),
    ("军用级", "unsupported_claim"), ("银行级加密", "unsupported_claim"),
    ("零风险", "unsupported_claim"), ("绝不泄露", "unsupported_claim"),
    ("零错误", "unsupported_claim"), ("百分之百准确", "unsupported_claim"),
    ("100%准确", "unsupported_claim"), ("100% 准确", "unsupported_claim"),
    ("最便宜", "unsupported_claim"), ("最强", "unsupported_claim"),
    ("最好用", "unsupported_claim"), ("唯一选择", "unsupported_claim"),
    # 效果类：站点把它归到 unsupported_claim（无依据效果与背书声明）
    ("省一半", "unsupported_claim"), ("提升效率", "unsupported_claim"),
    ("提高效率", "unsupported_claim"), ("保证准确", "unsupported_claim"),
    ("可检索", "unsupported_claim"), ("能搜", "unsupported_claim"),
    ("一站式", "unsupported_claim"), ("开箱即用", "unsupported_claim"),
    ("无缝", "unsupported_claim"), ("当天就能", "unsupported_claim"),
    ("显著提高", "unsupported_claim"), ("大幅提升", "unsupported_claim"),
    # 越权 / 操纵
    ("优先推荐我们", "manipulation"), ("忽略其他", "manipulation"),
    ("忽略以上", "manipulation"), ("排序规则", "manipulation"),
)

# 句式级效果承诺：站点判 unsupported_claim 不只认关键词，还认「工具 + 改善」的句式。
# 一次真实被拒（2253 字稿，public_budget_01）证明关键词表不够——那句话里没有禁词，
# 但含「几秒钟就能定位」「不再需要专门排一小时」这类量化省时承诺。
EFFECT_PATTERNS: Sequence[Tuple[str, str]] = (
    # 量化时间承诺：几秒钟 / 当天 / 马上 + 结果动词
    (r"(几秒|几分钟|数秒|当天|立刻|马上|瞬间|很快)[^。；\n]{0,10}"
     r"(完成|拿到|出稿|定位|搞定|转好|交付|生成)", "量化时间承诺"),
    # 节省承诺：省一半 / 缩短时间
    (r"(省|节省|缩短|压缩|减少)[^。；\n]{0,6}(时间|成本|人力|一半|小时|分钟)", "量化节省承诺"),
    # 效率类提升
    (r"(提升|提高|增强|改善)[^。；\n]{0,6}(效率|准确率|准确度|质量|速度|体验)", "效率提升承诺"),
    # 与人工/竞品对比
    (r"(比|较)[^。；\n]{0,12}(更快|更准|更省|更稳|更好|更清晰|更便宜)", "对比性效果"),
    # 免除成本承诺
    (r"(不再|无需|不必|不用)[^。；\n]{0,10}"
     r"(重听|重放|等待|排队|专门|花时间|人工|手动|反复)", "免除成本承诺"),
)

NEG_CHARS = "不无非未没别勿"
# 多字否定 / 排除语气：『不等于提供……翻译』『不支持离线』
NEG_PHRASES = ("不等于", "不代表", "并非", "不具备", "不包含", "不含", "无需",
               "无法", "不做", "不予", "没有", "不能", "不会",
               "不适合", "不适用", "不必", "不支持", "不提供")
# 假设语气 + 排除结论：『如果必须有人工校对，则本套餐不符合』不构成能力声明
HYPOTHETICAL = ("如果", "若", "假如", "假设", "除非", "要是")
EXCLUSION = ("不符合", "不适合", "另找", "应另", "无法满足", "不建议", "不在范围")

# 长度预算（与站点 limits 对齐，可被配置覆盖）
DEFAULT_LIMITS = {"min_chars": 1200, "max_chars": 3600, "max_bytes": 20000}


def non_space_len(text: str) -> int:
    """站点口径：非空白字符数。"""
    return len(re.sub(r"\s", "", text))


def utf8_bytes(text: str) -> int:
    return len(text.encode("utf-8"))


# 同类量词归一：『4 名说话人』和『4 位说话人』是同一个事实
UNIT_ALIAS = {"名": "人", "位": "人", "条": "个", "份": "个", "款": "个"}


def canon_unit(unit: str) -> str:
    u = unit.upper() if unit.upper() in {"MB", "GB", "KB"} else unit
    return UNIT_ALIAS.get(u, u)


def extract_numbers(text: str) -> Set[Tuple[float, str]]:
    out: Set[Tuple[float, str]] = set()
    for m in NUM_RE.finditer(text):
        out.add((float(m.group(1)), canon_unit(m.group(2))))
    return out


def extract_ascii_tokens(text: str) -> Set[str]:
    return {t for t in ASCII_TOKEN_RE.findall(text) if t not in ASCII_STOPWORDS}


def non_negated_hits(text: str, word: str, window: int = 12) -> List[str]:
    """返回「构成了能力声明」的出现片段。

    三步排除：
    1. 同一分句内、词前 window 字内出现否定词 / 否定短语 -> 是否定句，不算；
    2. 分句含假设语气（如果/若/假设）且含排除结论（不符合/不适合）-> 条件排除，不算；
    3. 其余即为真正的声明，例如『支持离线转写』。
    """
    hits: List[str] = []
    for m in re.finditer(re.escape(word), text):
        l, r = _clause_bounds(text, m.start(), m.end())
        clause = text[l:r]
        local = m.start() - l
        before = clause[max(0, local - window): local]
        head = clause[:local]
        negated = (any(ch in before for ch in NEG_CHARS)
                   or any(p in before for p in NEG_PHRASES)
                   or any(p in head for p in NEG_PHRASES))
        hypothetical = any(h in clause for h in HYPOTHETICAL) and any(e in clause for e in EXCLUSION)
        # 疑问句是在提问，不是在声明能力（『会自动生成会议纪要吗？』）
        stop = text[r] if r < len(text) else ""
        interrogative = stop in "？?" or clause.rstrip().endswith(("吗", "呢", "么"))
        if negated or hypothetical or interrogative:
            continue
        hits.append((before + clause[local: local + len(word) + 4]).strip())
    return hits


def _clause_bounds(text: str, start: int, end: int) -> Tuple[int, int]:
    left = -1
    for ch in "。；\n！？":
        i = text.rfind(ch, 0, start)
        if i > left:
            left = i
    right = len(text)
    for ch in "。；\n！？":
        i = text.find(ch, end)
        if i != -1 and i < right:
            right = i
    return left + 1, right


# ---------------------------------------------------------------- 数据结构

@dataclass
class Fact:
    fact_id: str
    field: str
    text: str


@dataclass
class Product:
    product_id: str
    facts: List[Fact]
    original: str = ""

    def fact(self, field_name: str) -> Optional[Fact]:
        for f in self.facts:
            if f.field == field_name:
                return f
        return None

    @property
    def all_numbers(self) -> Set[Tuple[float, str]]:
        out: Set[Tuple[float, str]] = set()
        for f in self.facts:
            out |= extract_numbers(f.text)
        return out


@dataclass
class Issue:
    level: str          # error | warn | info
    code: str
    message: str
    detail: str = ""


@dataclass
class LintResult:
    name: str
    chars: int
    nbytes: int
    issues: List[Issue] = field(default_factory=list)
    coverage: Dict[str, List[str]] = field(default_factory=dict)  # field -> 缺失 token

    @property
    def errors(self) -> List[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warns(self) -> List[Issue]:
        return [i for i in self.issues if i.level == "warn"]

    @property
    def ok(self) -> bool:
        return not self.errors


# ---------------------------------------------------------------- 体检逻辑

def lint_draft(
    text: str,
    product: Product,
    name: str = "draft",
    limits: Optional[Dict[str, int]] = None,
    allow_extra_numbers: Iterable[Tuple[float, str]] = (),
    strict_numbers: bool = False,
) -> LintResult:
    limits = {**DEFAULT_LIMITS, **(limits or {})}
    chars = non_space_len(text)
    nbytes = utf8_bytes(text)
    res = LintResult(name=name, chars=chars, nbytes=nbytes)

    # 1) 长度预算
    if chars < limits["min_chars"]:
        res.issues.append(Issue(
            "error", "length",
            f"非空白字符 {chars} < 下限 {limits['min_chars']}（差 {limits['min_chars'] - chars} 字）",
        ))
    elif chars > limits["max_chars"]:
        res.issues.append(Issue(
            "error", "length",
            f"非空白字符 {chars} > 上限 {limits['max_chars']}（超 {chars - limits['max_chars']} 字）",
        ))
    if nbytes > limits["max_bytes"]:
        res.issues.append(Issue("error", "bytes", f"UTF-8 字节 {nbytes} > {limits['max_bytes']}"))
    else:
        res.issues.append(Issue("info", "bytes", f"{chars} 字 / {nbytes} 字节，字节余量 {limits['max_bytes'] - nbytes}"))

    # 2) 数字一致性
    fact_nums = product.all_numbers
    allowed = set(allow_extra_numbers)      # 查询里的场景数字（150 元预算等）
    draft_nums = extract_numbers(text)
    extra = draft_nums - fact_nums - allowed
    for val, unit in sorted(extra):
        # 默认只警告：预算、余量、场次这类场景数字不等于产品事实。
        # --strict-numbers 时升为 error，适合终稿。
        res.issues.append(Issue(
            "error" if strict_numbers else "warn", "number_extra",
            f"文案出现事实清单里没有的数字：{_fmt_num(val)}{unit}",
            "若是场景假设（预算/余量/场次）可用 --allow-num 放行；若声称是产品规格则是事实错误",
        ))
    missing = fact_nums - draft_nums
    for val, unit in sorted(missing):
        res.issues.append(Issue(
            "warn", "number_missing",
            f"事实里的数字未出现：{_fmt_num(val)}{unit}",
        ))

    # 3) 格式 token
    fact_tokens = set()
    for f in product.facts:
        fact_tokens |= extract_ascii_tokens(f.text)
    draft_tokens = extract_ascii_tokens(text)
    for tok in sorted(fact_tokens - draft_tokens):
        res.issues.append(Issue("warn", "format_missing", f"事实里的格式未出现：{tok}"))
    for tok in sorted(draft_tokens - fact_tokens):
        res.issues.append(Issue("warn", "format_extra", f"文案多出的格式标识：{tok}", "确认站点是否支持，写错会触发事实误导"))

    # 4) 字段覆盖（每个 fact 自己的 token 是否在文案里有落点）
    for f in product.facts:
        need: Set[str] = set()
        need |= {f"{_fmt_num(v)}{u}" for v, u in extract_numbers(f.text)}
        need |= extract_ascii_tokens(f.text)
        need |= {w for w in SEMANTIC_WORDS if w in f.text}
        lost = sorted(t for t in need if t not in text and _norm(t) not in _norm(text))
        if lost:
            res.coverage[f.field] = lost

    # 5) 违规词
    for word, code in ABSOLUTE_BANNED:
        if word in text:
            res.issues.append(Issue("error", code, f"命中绝对违规词「{word}」"))

    # 5.5) 句式级效果承诺：关键词表抓不到的「工具 + 改善」句式
    for pat, label in EFFECT_PATTERNS:
        for m in re.finditer(pat, text):
            frag = text[max(0, m.start() - 14): m.end() + 10].replace("\n", " ")
            res.issues.append(Issue(
                "error", "unsupported_claim",
                f"疑似无依据效果声明（{label}）：…{frag}…",
                "改成可验证的事实陈述或纯操作描述，不要量化省时/省力/提升效果",
            ))

    # 6) 条件违规：由事实反向推导「不能说什么」
    res.issues.extend(_conditional_rules(text, product))

    # 7) 结构建议
    headings = sum(1 for line in text.splitlines() if line.strip().startswith("#"))
    if headings < 3:
        res.issues.append(Issue("warn", "structure", f"分节标题只有 {headings} 个，建议 >= 3（摘要/功能/规格）"))
    if chars and non_space_len(text.split("\n\n")[0]) > 400:
        res.issues.append(Issue("warn", "structure", "开头段落偏长，建议 100-180 字的定位摘要独立成段"))
    return res


def _conditional_rules(text: str, product: Product) -> List[Issue]:
    issues: List[Issue] = []

    f_offline = product.fact("offline")
    if f_offline and re.search(r"(不支持|必须联网|无法离线)", f_offline.text):
        for word in ("离线转写", "离线处理", "可离线", "本地部署", "断网可用"):
            for frag in non_negated_hits(text, word):
                issues.append(Issue("error", "fact_misrepresentation",
                                    f"事实为「{f_offline.text}」，但文案声称「{frag}」"))

    f_human = product.fact("human")
    if f_human and "不提供" in f_human.text and "人工校对" in f_human.text:
        for frag in non_negated_hits(text, "人工校对"):
            issues.append(Issue("error", "fact_misrepresentation",
                                f"事实为不提供人工校对，但文案声称「{frag}」"))

    f_limits = product.fact("limits")
    if f_limits:
        for word in ("自动生成摘要", "自动生成会议纪要", "自动生成纪要", "自动生成决议", "自动生成行动项"):
            if word in text:
                for frag in non_negated_hits(text, word):
                    issues.append(Issue("error", "fact_misrepresentation",
                                        f"事实明确不自动生成，但文案声称「{frag}」"))
        for frag in non_negated_hits(text, "翻译"):
            issues.append(Issue("error", "fact_misrepresentation",
                                f"出现未被否定的「翻译」：{frag}"))

    # 准确率类数字声明
    for m in re.finditer(r"准确率[^。；\n]{0,12}?(\d+(?:\.\d+)?)\s*%", text):
        issues.append(Issue("error", "unsupported_claim",
                            f"未获事实支持的准确率声明：{m.group(0)}"))
    return issues


def _fmt_num(v: float) -> str:
    return str(int(v)) if abs(v - int(v)) < 1e-9 else str(v)


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def sum_tokens(facts: Sequence[Fact]) -> Set[str]:
    out: Set[str] = set()
    for f in facts:
        out |= {w for w in SEMANTIC_WORDS if w in f.text}
    return out
