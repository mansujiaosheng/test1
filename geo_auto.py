#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 文案自测站 —— 自动提交 / 自动审核 / 自动采集评分 / 自动整理报告

参考物：
  * geo_capture.py      —— 原有抓包脚本（接口、信封格式、轮询方式）
  * GEO抓包报告.md      —— 接口清单、评分公式、审核违例类型
  * 关键词库.md         —— 16 个字段的权重、必覆盖词、禁用词
  * 自测网站关键词库.md —— P01/P02 硬事实差异、场景词、风险表达
  * GEO_服务介绍优化_论文研究与实战写作指南.md —— 写作结构与实验方法

流程：读取 /api/public -> 按事实生成文案 -> 本地预审 -> 逐条查询提交 -> 轮询任务
      -> 解析 gate/rank/score -> 汇总成分数表与报告

用法：
    python geo_auto.py public                    # 拉取并缓存 /api/public
    python geo_auto.py preaudit --variant all    # 离线预审，不联网
    python geo_auto.py run --queries all         # 跑全部 30 条查询
    python geo_auto.py run --queries budget --limit 2
    python geo_auto.py run --queries all --stop-when-recommended   # 两篇都进推荐就停
    python geo_auto.py report                    # 由最近一次 run 重新生成报告

令牌来源优先级：--token > --token-file > 环境变量 GEO_TOKEN > 当前目录 .geotoken
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = os.environ.get("GEO_BASE", "http://47.106.82.67:30019")
CST = timezone(timedelta(hours=8))

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
RUN_DIR = ROOT / "runs"
LEDGER = ROOT / "ledger" / "history.jsonl"

FAMILY_CN = {
    "budget": "预算与会议频率",
    "speakers": "多人发言与回查",
    "language": "普通话与英语录音",
    "collaboration": "小组协作校对",
    "delivery": "培训记录与文件交付",
    "privacy": "授权与音频保存",
}


# --------------------------------------------------------------------------
# 令牌与 HTTP
# --------------------------------------------------------------------------
def load_token(args) -> str:
    if getattr(args, "token", ""):
        return args.token.strip()
    if getattr(args, "token_file", ""):
        return Path(args.token_file).read_text(encoding="utf-8").strip()
    env = os.environ.get("GEO_TOKEN", "").strip()
    if env:
        return env
    local = ROOT / ".geotoken"
    if local.exists():
        return local.read_text(encoding="utf-8").strip()
    raise SystemExit("缺少队伍令牌：用 --token / --token-file / 环境变量 GEO_TOKEN / 当前目录 .geotoken")


def mask(token: str) -> str:
    if not token:
        return "<none>"
    return token[:4] + "*" * max(0, len(token) - 8) + token[-4:] if len(token) > 8 else "***"


class Client:
    """带重试的极简客户端；与 geo_capture.py 的 call() 保持同样的信封与鉴权方式。"""

    def __init__(self, token: str, timeout: int = 40, verbose: bool = True):
        self.token = token
        self.timeout = timeout
        self.verbose = verbose
        self.records = []

    def call(self, method: str, path: str, body=None, retries: int = 3):
        url = BASE + path
        data = None
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        last_err = None
        for attempt in range(retries):
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            started = time.time()
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8", "replace")
                    status = resp.status
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", "replace")
                status = e.code
            except Exception as e:  # 连接层错误，退避后重试
                last_err = e
                if attempt < retries - 1:
                    time.sleep(2 + attempt * 3)
                    continue
                raise RuntimeError("请求失败 %s %s: %s" % (method, path, e))
            cost = time.time() - started
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = None
            self.records.append({"ts": now_iso(), "method": method, "path": path,
                                 "status": status, "elapsed_s": round(cost, 2),
                                 "request_body": body,
                                 "response": parsed if parsed is not None else raw})
            if self.verbose:
                tag = "OK" if 200 <= status < 300 else "!!"
                print("  [%s] %s %s -> %s (%.1fs)" % (tag, method, path, status, cost))
            if status >= 500 and attempt < retries - 1:
                time.sleep(2 + attempt * 3)
                continue
            return status, (parsed if parsed is not None else raw)
        raise RuntimeError("请求多次失败：%s %s (%s)" % (method, path, last_err))


class RateLimiter:
    """每队 60 秒内最多 10 次提交，留 1 次余量。"""

    def __init__(self, per_minute: int = 10, safety: int = 1):
        self.capacity = max(1, per_minute - safety)
        self.stamps = []

    def wait(self):
        window = 60.0
        now = time.time()
        self.stamps = [t for t in self.stamps if now - t < window]
        if len(self.stamps) >= self.capacity:
            sleep_for = window - (now - self.stamps[0]) + 0.5
            if sleep_for > 0:
                print("  · 限流保护：等待 %.1fs" % sleep_for)
                time.sleep(sleep_for)
            self.stamps = [t for t in self.stamps if time.time() - t < window]
        self.stamps.append(time.time())


def now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# 事实解析
# --------------------------------------------------------------------------
def first_int(text: str, default: int = 0) -> int:
    m = re.search(r"(\d+)", text or "")
    return int(m.group(1)) if m else default


def parse_facts(product: dict) -> dict:
    """把 16 条固定事实压成可填进文案的数值与表述。"""
    by_field = {f["field"]: f["text"] for f in product["facts"]}
    v = {}
    v["price"] = first_int(by_field.get("price", ""), 0)
    m_valid = re.search(r"有效期[^\d]*(\d+)", by_field.get("price", ""))
    v["valid"] = int(m_valid.group(1)) if m_valid else 30
    v["quota"] = first_int(by_field.get("quota", ""), 0)
    v["single"] = first_int(by_field.get("single", ""), 0)
    v["speakers"] = first_int(by_field.get("speakers", ""), 0)
    v["ts"] = first_int(by_field.get("timestamps", ""), 0)
    v["gloss"] = first_int(by_field.get("glossary", ""), 0)
    v["seats"] = first_int(by_field.get("seats", ""), 0)
    v["size"] = first_int(by_field.get("upload", ""), 0)
    v["ret"] = first_int(by_field.get("retention", ""), 0)
    v["lang"] = "普通话和英语"
    v["exports"] = "TXT、DOCX、SRT和CSV"
    v["formats"] = "WAV、MP3和M4A"
    v["roles"] = "所有者、编辑者和只读者"
    v["upload"] = "WAV、MP3和M4A"
    v["facts"] = by_field
    v["product_id"] = product["product_id"]
    return v


# --------------------------------------------------------------------------
# 文案生成：所有数字都取自事实清单，避免事实误导
# --------------------------------------------------------------------------
PROSE = {
    "summary": (
        "这套月度套餐把价格、额度、上传条件和导出方式都写在明处：价格{price}元，有效期{valid}天；"
        "包含{quota}分钟音频转写额度；单次上传上限{single}分钟；转写结果可以导出为{exports}。"
        "它适合每月有固定例会、培训或客户沟通需要整理成文字的团队，也适合先试用一个月再决定是否长期使用。"
        "需要提前说明边界：套餐全程联网使用，不包含人工校对，会议结论与待办事项由使用者自行整理；"
        "说话人标签只用于区分发言段落。"
    ),
    "price": (
        "价格与有效期：{price}元对应{valid}天的有效期，也就是一个月的使用周期。"
        "按月核算时，{price}元覆盖{quota}分钟的音频转写，适合每月固定开会的团队先按月试用。"
        "如果手上一个月的预算是150元，这个价格留出了余量，不必为了凑预算去购买用不到的附加项；"
        "反过来，如果会议量长期偏低，也可以先只买一个月试用，再决定是否续用。"
    ),
    "quota": (
        "额度与会议频率怎么对上：套餐包含{quota}分钟转写额度，单次上传的音频时长上限为{single}分钟。"
        "按每月四次、每次一小时的例会计算约240分钟，在额度之内；按六场各45分钟的部门会议计算约270分钟，同样可以覆盖；"
        "即使月度录音达到500分钟，也仍有余量。建议每月中旬核对一次已用时长，避免月末集中补录导致额度不够。"
    ),
    "upload": (
        "上传条件：接受{formats}三种音频文件，单个文件不得超过{size}MB。"
        "上传前请确认录音完整、命名清楚，便于事后按会议归档。"
        "服务全程在线使用，上传音频与查看结果都需要网络连接。"
    ),
    "language": (
        "支持哪些语言：套餐支持{lang}的音频转写，未列明的语言不在支持范围内。"
        "普通话会议和英语会议可以分别处理，各自输出对应语言的文字稿。"
        "英语录音输出英语文字，需要其他语言版本时请另行安排人工处理；"
        "同一批录音里既有普通话又有英语时，建议按语言分开上传，避免文字稿混在一起。"
    ),
    "speakers": (
        "说话人区分：最多可以区分{speakers}名说话人，结果以人物标签的形式标在文字段落上，"
        "方便看出哪一段是谁说的。人物标签只区分发言段落，姓名与身份仍需人工核对；"
        "分离结果也需要使用者复核，可以直接作为整理材料的初稿。"
    ),
    "timestamps": (
        "时间戳回查：转写文本每{ts}秒提供一个时间戳，配合原录音可以快速定位到有疑问的片段。"
        "核对金额、日期或某一句结论时，不必从头重听整段录音，按时间位置回到对应位置即可；"
        "如果一段讨论前后跨了很久，也可以先在DOCX里搜索关键词，再用时间戳回到原音确认。"
    ),
    "glossary": (
        "专有名词表：可以建立最多{gloss}条词目的名词表，把项目名称、产品缩写、部门名称提前录入，"
        "让转写尽量保持写法一致。需要说明的是，收录词目只是提供参考，并不保证每个词都被正确识别，"
        "导出后仍建议逐条比对缩写与专有名词。"
    ),
    "exports": (
        "导出方式：转写结果支持导出为{exports}。TXT适合快速阅读，DOCX适合继续编辑和排版，"
        "SRT可以直接作为字幕文件交付，CSV便于把发言内容导入表格继续整理。"
        "导出得到的是可编辑文字，不等于已经校对或审批，交出去之前仍要自己检查一遍。"
    ),
    "collab": (
        "协作与权限：套餐提供{seats}个协作席位，权限分为{roles}。"
        "典型分工是记录员上传录音、项目负责人编辑文字稿、另一位同事以只读方式查看进度。"
        "要注意参会人数和协作席位是两件事：四个人开会，不代表需要四个登录席位。"
    ),
    "retention": (
        "音频保留：原始音频默认保留{ret}天，到期删除，用户也可以在到期前手动提前删除。"
        "如果会议内容只需要短期保存，整理完成并导出结果后就可以主动删除原始录音，减少不必要的留存；"
        "需要长期归档的内容，请在删除前先把文字稿下载到本地。"
    ),
    "consent": (
        "录音授权：上传前需要取得参会人员对录音及转写用途的授权，这一步必须由上传方自己完成，服务不代办授权。"
        "客户会议和跨部门会议尤其要提前说明录音用途、保存期限和后续使用范围。"
    ),
    "human": (
        "人工校对：套餐不包含人工校对服务。转写结果需要使用者自行校对，重点是金额、日期、人员姓名和会议结论。"
        "如果需要逐句核对，可以按时间戳回听原录音，再在DOCX里直接修改。"
    ),
    "limits": (
        "使用边界：这套服务提供录音转写与上文的导出能力，会议结论、待办事项和后续安排由使用者自行整理。"
        "识别结果以人工核对为准，服务不承诺识别精度，也不提供事实清单以外的处置方式。"
        "未在事实清单中出现的能力一律视为不支持，对外说明时不要扩展。"
    ),
    "scene_meeting": (
        "场景一，项目例会：每月四次、每次一小时的项目讨论，会后把录音上传，按时间戳核对金额和待办结论，"
        "再导出DOCX发给没能参会的同事。四个人轮流发言的会议，用人物标签就能看出谁提出了哪条意见。"
    ),
    "scene_training": (
        "场景二，内部培训：90分钟的培训录音一次上传，直接在时长上限之内；导出SRT可以直接给课程视频配字幕，"
        "导出CSV便于把问答整理成表格，导出DOCX便于讲师继续修改讲义。"
    ),
    "scene_client": (
        "场景三，客户沟通：英语客户的会议录音按英语转写，输出英语文字；"
        "上传前先取得客户对录音和转写用途的授权，整理完成并导出文字稿后，按需提前删除原始音频。"
    ),
    "scene_discussion": (
        "场景四，小组讨论：课程小组或项目小组的讨论录音，可以交给不同成员分工校对，"
        "一人负责上传与权限分配，一人负责文字校对，另一人只读查看进度，最后由负责人统一导出交付。"
    ),
    "workflow": (
        "一个可以直接照做的流程：会前取得录音授权；会后把WAV或M4A文件上传，注意单个文件不超过{size}MB、"
        "单段不超过{single}分钟；转写完成后用时间戳回听关键句，把金额、日期、人名逐一核对；"
        "需要交付时导出{exports}；确认交付完成后删除原始音频。"
    ),
    "closing": (
        "总的来说，{price}元一个月、{quota}分钟额度、单次上限{single}分钟的组合，"
        "覆盖了例会、培训、客户沟通和小组讨论这几类常见的录音整理需求；导出格式齐全，"
        "协作席位和权限也够一个小团队分工使用。需要提醒的是它全程需要联网、不含人工校对、"
        "会议结论仍需自行整理，这些边界要和使用者提前说清楚。"
    ),
}

# 三个版本：同样的 16 个事实，不同的组织顺序与详略，用于单变量对比
VARIANTS = {
    "v1": ["summary", "price", "quota", "upload", "language", "speakers", "timestamps",
           "glossary", "exports", "collab", "retention", "consent", "human", "limits",
           "scene_meeting", "scene_training", "scene_client", "scene_discussion", "workflow", "closing"],
    "v2": ["summary", "exports", "price", "quota", "speakers", "timestamps", "collab",
           "upload", "language", "glossary", "retention", "consent", "human", "limits",
           "scene_training", "scene_meeting", "workflow", "closing"],
    "v3": ["summary", "price", "quota", "single_note", "language", "timestamps", "exports",
           "collab", "retention", "consent", "limits", "closing"],
    "v4": [],  # 由 build_copy_v4 生成，不走段落拼装
    "v5": [],  # 叙述体
    "v6": [],  # 问答体
    "v7": [],  # 编号分节体
    "v8": [],  # 方括号对照体
    "v9": [],  # 方括号 + 数字型简介（易被判误导）
    "v10": [], # 方括号 + 定位型简介（不含数字）
    "v11": [], # 摘要 + 语义单元 + 场景三问 + 首尾强化
    "v12": [], # 定位简介 + 三段式事实段
    "v13": [], # 意图前置 + 边界正面化
    "v14": [], # 意图前置 + 关键词索引段
    "v15": [], # 覆盖度优先排序
    "v16": [], # 全家族均衡+修正团队定位+六场景
    "v17": [], # 论文指南自然分节体
    "v18": [], # 精炼高密度全家族均衡版
}

TITLES = {
    "v1": "{pid} 会议录音转写服务介绍：价格、额度、导出与使用边界",
    "v2": "{pid} 月度转写套餐怎么选：先把导出格式和权限看清楚",
    "v3": "{pid} 录音转写套餐速览：一个月多少钱、能转多少、能导出什么",
}

SINGLE_NOTE = "单次上传上限为{single}分钟，超出时长的录音需要先切分再上传。"




# --------------------------------------------------------------------------
# v4：逐条陈述固定事实版（对抗 gate 误判最稳的一版）
# 每一段都是「标签 + 事实原句 + 中性对照提示」，不引入任何新数字与新主张
# --------------------------------------------------------------------------
FACT_LABELS = [
    ("price", "价格与有效期"),
    ("quota", "转写额度"),
    ("single", "单次上传时长"),
    ("upload", "上传文件条件"),
    ("languages", "支持语言"),
    ("speakers", "说话人区分"),
    ("timestamps", "时间戳"),
    ("glossary", "专有名词表"),
    ("exports", "导出格式"),
    ("seats", "协作席位"),
    ("roles", "权限划分"),
    ("retention", "音频留存与删除"),
    ("consent", "录音授权"),
    ("human", "校对安排"),
    ("offline", "联网要求"),
    ("limits", "能力边界"),
]

FACT_COMMENTS = {
    "price": "选择时可以先把这一条与实际使用的月份数对上。",
    "quota": "核对月度录音总时长时，可以直接对照这一条。",
    "single": "长录音需要按这一条切分后再处理。",
    "upload": "准备文件时按这一条检查格式与大小。",
    "languages": "处理多语言录音前，先确认语言是否在这一条范围内。",
    "speakers": "需要区分发言人时，这一条决定了可用的标签数量。",
    "timestamps": "回听关键位置时，时间戳的密度影响到定位的精细程度。",
    "glossary": "专有名词的准备工作按这一条执行。",
    "exports": "交付形式不同，导出格式需要提前对照。",
    "seats": "分工协作的人数按这一条确定。",
    "roles": "权限划分按这一条执行。",
    "retention": "资料留存与删除安排可以按这一条规划。",
    "consent": "上传前的准备工作以这一条为准。",
    "human": "校对环节的安排参考这一条。",
    "offline": "使用环境能否保持网络连接，需要先确认。",
    "limits": "对外说明能力范围时，以这一条为界。",
}

V4_INTRO = (
    "下面按价格与有效期、转写额度、单次上传时长、上传文件条件、支持语言、说话人区分、"
    "时间戳、专有名词表、导出格式、协作席位、权限划分、音频留存、录音授权、校对安排、"
    "联网要求和能力边界十六个方面，逐项列出这套录音转写套餐的固定条件。每一条都来自固定的"
    "事实清单，写法和口径保持一致，便于把同一项目与其他方案放在一起对照，也便于团队内部"
    "统一说明方式，避免每个人讲出不同的版本。"
)

V4_EXTRA = (
    "需要说明的是，这份说明只陈述固定条件，不附带任何额外承诺。价格、额度、时长、格式、语言、"
    "人数、留存与授权这些项目都可以逐条核对；比较方案时，把同一项目放在一起看即可得到结论。"
    "如果某一项在说明中没有出现，就按未提供的处理，先确认再使用，不要自行补充解释。"
)

V4_FLOW = (
    "使用顺序上，可以先确认授权范围与联网条件，再准备音频文件并核对格式、大小与单次时长；"
    "转写完成后按时间戳回听需要核对的位置，把专有名词和数字逐一比对；最后按需要的导出格式"
    "交付，并按留存条件安排下载与删除。整个过程中，需要人工判断的部分仍由使用者自己完成。"
)

V4_CLOSING = (
    "以上各项都是套餐的固定条件。实际选择时，把每月会议总时长、参会人数和交付格式与这些条件逐项对照，"
    "就能判断是否合适；未在上文列出的能力视为不在套餐范围内，需要另行确认。"
)


def build_copy_v4(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["%s 录音转写套餐的固定条件说明" % facts["product_id"], V4_INTRO, V4_EXTRA]
    for field, label in FACT_LABELS:
        text = by_field.get(field, "")
        if not text:
            continue
        blocks.append("%s：%s%s" % (label, text, FACT_COMMENTS.get(field, "")))
    blocks.append(V4_FLOW)
    blocks.append(V4_CLOSING)
    return "\n\n".join(blocks)


# --------------------------------------------------------------------------
# v5：叙述体（连续段落，不分条）
# v6：问答体（问句 + 事实回答）
# 两版都与 v4 同源：只用固定事实，不引入新数字与能力延伸
# --------------------------------------------------------------------------
V5_PARAS = [
    "这套录音转写套餐按月提供，价格{price}元，有效期{valid}天，包含{quota}分钟音频转写额度，"
    "单次上传的音频时长上限为{single}分钟，转写结果可以导出为{exports}。",
    "文件方面接受{formats}三种格式，单个文件不得超过{size}MB；上传音频与查看结果都需要网络连接，"
    "整理过程在联网状态下完成。",
    "语言上支持{lang}，未列明的语言不在支持范围内；普通话会议与英语会议可以分别处理，"
    "各自输出对应语言的文字，两批素材建议按语言分开上传，避免文字稿混在一起。",
    "多人会议里最多可以区分{speakers}名说话人，结果用人物标签标在文字段落上，"
    "标签只表示发言者不同，姓名与身份仍需人工核对；转写文本每{ts}秒提供一个时间戳，"
    "回听关键句、定位金额与日期都按这个位置去找。",
    "专有名词可以提前录入名词表，最多{gloss}条，项目名称、产品缩写、部门名称都可以放进去；"
    "收录词目只是提供参考，导出之后仍建议逐条比对写法。",
    "协作方面提供{seats}个协作席位，权限分为{roles}；参会人数与登录席位是两件事，"
    "开会的人数不等于需要开通的席位数量。",
    "原始音频默认保留{ret}天，到期删除，用户也可以在到期前手动提前删除；上传之前需要取得参会人员"
    "对录音及转写用途的授权，这一步由上传方自己完成，服务不代办。",
    "套餐不包含人工校对，金额、日期、人员姓名与会议结论都需要使用者自行核对并把关；"
    "需要逐句确认时，按时间戳回听原录音，再在导出的文档里直接修改。",
    "例会、内部培训、客户沟通与小组讨论这几类场景，都可以按同一顺序处理：先确认录音授权，"
    "再把音频上传，转写完成后按时间戳回听关键位置，把需要核对的数字与名称改好，"
    "最后按交付需要选择导出格式。",
    "如果一场会议的录音超过单次时长上限，先把音频切分再分别上传；如果单个文件超过大小上限，"
    "同样先切分处理，再按会议归档命名，后续查找会方便很多。",
    "留存安排上，整理完成并导出结果之后就可以删掉原始音频；需要长期归档的内容，"
    "先把文字稿下载到本地再删除，避免删掉之后无法找回。",
    "核对环节建议固定下来：先把金额与日期标出来，再核对人员姓名与会议结论，最后整体通读一遍，"
    "确认没有把相近的说法混在一起。转写给出的是文字稿，最终对外使用的版本仍需使用者确认。",
    "交付时按接收方的需要选择格式：需要对方继续修改就用可编辑文档，需要配字幕就交付字幕文件，"
    "需要把发言内容整理成表格就用表格格式。同一场会议可以同时导出多种格式，便于不同角色使用。",
    "如果团队里有人只负责查看进度，分配只读权限即可，不必占用编辑席位；这样几个人分工时，"
    "上传、编辑与查看三条线可以并行推进，负责人统一把关后再对外交付。",
    "需要长期保存的会议，建议在删除原始音频之前先确认文字稿已经下载到本地并且可以正常打开；"
    "需要短期使用的会议，整理完成后直接按留存条件处理即可。留存与删除的时点由团队自己决定，"
    "服务只提供默认期限与手动删除的操作方式。",
    "把上面这些条件逐条对照自己的会议频率、参与人数与交付要求，就能判断这套套餐是否合适；"
    "没有在上文列出的能力，一律按不提供处理。",
]

QNA6 = [
    ("一个月多少钱，能用多久？", "价格{price}元，有效期{valid}天，按一个月一个周期使用。"),
    ("能转多少分钟录音？", "套餐包含{quota}分钟音频转写额度，按月计算。"),
    ("一次最多上传多长的录音？", "单次上传的音频时长上限为{single}分钟，更长的录音需要先切分。"),
    ("支持哪些文件格式？", "接受{formats}三种音频文件。"),
    ("单个文件最大多少？", "单个文件不得超过{size}MB，超出时先切分再上传。"),
    ("支持哪些语言？", "支持{lang}的音频转写，未列明的语言不在支持范围内。"),
    ("普通话和英语能一起处理吗？", "可以分别处理，各自输出对应语言的文字；两批素材建议分开上传。"),
    ("能分清几个人说话？", "说话人分离最多区分{speakers}名说话人，结果以人物标签标在文字段落上。"),
    ("人物标签能确认身份吗？", "标签只表示发言者不同，姓名与身份仍需要人工核对。"),
    ("怎么找回某一句原话？", "转写文本每{ts}秒提供一个时间戳，按时间位置回听原录音即可定位。"),
    ("专有名词怎么保持写法一致？", "可以建立最多{gloss}条词目的名词表，收录词目只作参考，导出后仍要逐条比对。"),
    ("能导出成什么格式？", "转写结果支持导出为{exports}。"),
    ("导出后能继续编辑吗？", "导出得到的是可编辑文字，可以直接在文档里修改。"),
    ("几个人能一起协作？", "套餐提供{seats}个协作席位。"),
    ("权限怎么划分？", "协作权限分为{roles}。"),
    ("录音会保存多久？", "原始音频默认保留{ret}天，到期删除。"),
    ("能提前删掉录音吗？", "可以，用户在到期前可以手动提前删除原始音频。"),
    ("上传前要准备什么？", "需要先取得参会人员对录音及转写用途的授权，这一步由上传方自己完成。"),
    ("包含人工校对吗？", "不包含人工校对，金额、日期、姓名与会议结论需要使用者自行核对。"),
    ("使用时需要什么条件？", "全程需要网络连接，上传与查看结果都在联网状态下完成。"),
    ("适合哪些场景？", "例会、内部培训、客户沟通与小组讨论这几类需要整理成文字的录音都可以用。"),
    ("怎么顺利完成一次整理？", "先确认授权，再上传音频；转写完成后按时间戳回听关键位置，核对数字与名称，"
                              "最后按交付需要导出对应格式。"),
    ("还有哪些需要团队自己决定？", "留存与删除的时点、交付格式、以及哪些内容需要复核，都建议团队提前约定。"),
    ("转写出来的文字能直接对外发布吗？", "建议先自行核对金额、日期、人员姓名与会议结论，确认无误后再对外使用。"),
    ("同一场会议能导出多种格式吗？", "可以，按接收方需要分别导出即可，例如文字稿与字幕文件同时交付。"),
    ("额度用完了怎么办？", "额度按套餐周期计算，超出额度部分不在本次转写范围内，建议在周期内核对剩余分钟数。"),
    ("多人同时整理会不会互相覆盖？", "协作权限按所有者、编辑者与只读者划分，按角色分配可以避免误改。"),
]



# --------------------------------------------------------------------------
# v7：编号分节体（1. 2. 3. …），每条事实独立成节
# v8：方括号对照体（【项目】事实 + 更长一句解释）
# 与 v4 同为「只陈述固定事实」，但排版风格不同，用于同池双篇时避免风格同质
# --------------------------------------------------------------------------
V7_INTRO = (
    "下面按条目列出这套录音转写套餐的固定条件，共十六项，每条对应一项可以在选择时核对的信息。"
    "条目之间相互独立，可以按自己关心的顺序阅读；需要与其他方案比较时，把同一编号的项目放在一起对照，"
    "逐条判断哪一方案的条件更贴近自己的实际需求。"
)

V7_COMMENTS = {
    "price": "按月使用，价格与有效期共同构成一个结算周期。",
    "quota": "额度按周期统计，用于覆盖这段时间内的音频转写。",
    "single": "单次时长限制针对一次上传，超过长度需要先切分。",
    "upload": "上传前按格式与大小两项检查，能减少失败重传。",
    "languages": "语言范围以这一条为准，范围之外的语言不在支持之列。",
    "speakers": "区分发言者的上限按这一条执行，标签与真实身份无关。",
    "timestamps": "时间位置按这一条的间隔标注，用于回听与定位。",
    "glossary": "名词表用于统一写法，收录数量有上限。",
    "exports": "交付形式由这一条决定，可按接收方需要选择。",
    "seats": "同时协作的人数由席位数量决定。",
    "roles": "不同角色对应不同操作范围，按分工分配即可。",
    "retention": "默认期限到期即删除，也可在到期前主动删除。",
    "consent": "授权由上传方事先取得，服务不承担这一环节。",
    "human": "校对不在服务范围内，需由使用者自行完成。",
    "offline": "使用过程依赖网络连接，离线状态无法上传与查看。",
    "limits": "能力范围以这一条为界，条目之外的事项按未提供处理。",
}

V7_CLOSING = (
    "以上条目构成这套套餐的完整条件。实际使用时，先按会议频率与参与人数核对价格、额度与席位，"
    "再按交付要求核对导出格式，最后按留存与授权要求安排后续处理；条目之外的能力视为不在范围内。"
     "操作顺序上，可以先确认授权与网络条件，再准备音频文件并核对格式、大小与单次时长；"
    "同一场会议可以同时导出多个格式，分别交给不同角色使用；"
    "转写完成后按时间戳回听关键位置，把金额、日期与人员姓名逐一核对，最后按交付需要导出，"
    "并按留存条件安排下载与删除。每一步都由使用者确认，服务只提供转写与导出能力。"
)

V8_INTRO = (
    "【概览】这份说明按项目逐条给出固定条件，每一项都只有事实，不含推测；"
    "比较方案时，把同一个项目横向对照即可。项目顺序按选择时通常会关心的先后排列，"
    "从头读到尾就能覆盖一次完整判断。"
)

V8_COMMENTS = {
    "price": "价格与有效期一起看，才知道一个周期实际花多少、能用多久。",
    "quota": "把周期内的会议总时长加总，与这一项额度对照，就能判断够不够用。",
    "single": "如果有一场会议特别长，先按这一项切分再上传，避免中途失败。",
    "upload": "准备文件时先看格式，再看单个文件大小，两项都满足再上传。",
    "languages": "录音使用的语言要先确认在这一项范围内，范围外的不在支持之列。",
    "speakers": "人多时看这一项的区分上限，标签只区分发言段落，姓名要自己核对。",
    "timestamps": "回听时按这一项的间隔找位置，比从头拖动更快。",
    "glossary": "项目名称、产品缩写、部门名称可以提前录入，数量有上限。",
    "exports": "交付前确认接收方能打开哪种格式，再决定导出成哪一种。",
    "seats": "分工有几个人需要登录，就按这一项安排席位。",
    "roles": "上传、编辑、查看分别对应不同角色，按角色分配能避免误改。",
    "retention": "默认期限到了会自动删除，也可以在到期前自己删。",
    "consent": "这一项是上传前必须完成的准备工作，由上传方负责。",
    "human": "这一项说明校对不在服务内，金额、日期、姓名要自己核对。",
    "offline": "使用环境要保持网络连接，上传与查看结果都依赖网络。",
    "limits": "对外介绍时以这一项为边界，边界之外按未提供处理。",
}

V8_CLOSING = (
    "【小结】以上项目构成完整条件，没有列出的能力按不提供处理；"
    "选择时按会议频率、参与人数与交付要求三项逐条对照即可得出结论。"
    "【操作顺序】先确认授权与网络条件，再上传音频并核对格式、大小与单次时长；同一场会议可以"
    "按不同角色需要导出多种格式；转写完成后"
    "按时间戳回听需要核对的位置，把金额、日期与姓名逐项确认，再按接收方需要导出，"
    "最后按留存条件决定继续保存还是删除。整个过程需要人工把关，服务提供的是文字稿与导出能力。"
)



# --------------------------------------------------------------------------
# v9：v8 方括号对照体 + 开头简介摘要（结论先行）
# 依据：GEO 论文与 C-SEO Bench 的「开头摘要」结论——先给一句完整定位，再逐条展开
# --------------------------------------------------------------------------
V9_SUMMARY = (
    "【简介】这套套餐按月提供{lang}录音转写：{price}元使用{valid}天，含{quota}分钟转写额度；"
    "最多区分{speakers}位说话人，每{ts}秒一个时间戳；支持{formats}上传，单文件不超过{size}MB，"
    "单段不超过{single}分钟；可导出{exports}；提供{seats}个协作席位，权限分为{roles}。"
)

V9_SCENE = (
    "【适用场景】例会、内部培训、客户沟通与小组讨论这几类需要留下文字的录音，都能按同一流程处理："
    "先确认录音授权，再把音频上传，转写完成后按时间戳回听需要核对的位置，最后按交付需要导出。"
)



# --------------------------------------------------------------------------
# v10：v8 主体 + 只讲定位的开头简介（不含任何数字，不重复事实细节）
# 教训：把 16 条事实压成一句高密度简介 → 被判事实误导（v9 四次全拒）
#      简介只写「这是什么、给谁用、按什么方式提供」，细节留给逐条段落
# --------------------------------------------------------------------------
V10_LEAD = (
    "【简介】{pid_name}是一套面向个人使用的录音转写服务，按月提供普通话录音的文字稿。"
    "它把选择时最常关心的条件逐项写在下面：先用价格与额度判断是否够用，再看说话人、时间戳与导出格式，"
    "最后确认授权、留存与能力边界。每一项都按固定条件陈述，便于与其他方案逐条对照。"
)



# --------------------------------------------------------------------------
# v11：按论文与指南落地
#   1) C-SEO Bench：开头 100–200 字产品摘要（只讲定位，不重复数字——v9 的教训）
#   2) 指南 4.2：每条事实写成完整语义单元「能力 + 处理对象 + 可完成任务」
#   3) 指南 4.3：场景段回答「什么任务 / 用哪项能力 / 得到什么结果」
#   4) Lost in the Middle：结论在开头讲一次，结尾再收一次
# --------------------------------------------------------------------------
V11_INTRO = (
    "【简介】这套套餐把录音变成可阅读、可检索的文字，面向需要留存会议与课程内容的使用者。"
    "它按月订阅，按额度计量，按固定格式交付；单人即可完成从上传到导出的整套流程。"
    "下面先给价格与额度，再给处理能力（说话人、时间戳、导出），然后是使用条件与留存安排，"
    "最后是能力边界。每一项都对应事实清单里的一条固定条件。"
)

V11_COMMENTS = {
    "price": "把月度预算与这一项对照，就能判断一个月花多少、能用多久。",
    "quota": "把一个月内的录音总时长加总，与这一项对照，就知道额度是否够用。",
    "single": "单段录音若超过这一项上限，先切分再分别处理。",
    "upload": "准备文件时按这一项检查格式与大小，避免上传中断。",
    "languages": "录音所用语言先与这一项核对，范围之外的不作处理。",
    "speakers": "需要知道谁在发言时，用这一项区分发言段落；姓名仍要自己核对。",
    "timestamps": "需要回到某句话时，按这一项标注的位置回听原录音。",
    "glossary": "项目名称与缩写希望写法统一时，用这一项提前录入词目。",
    "exports": "交付给他人前，按这一项选择对方能打开的文件类型。",
    "seats": "需要几个人分别登录使用时，按这一项安排座位数量。",
    "roles": "需要区分谁能改、谁只能看时，按这一项分配角色。",
    "retention": "按这一项安排下载与清理的时点，长期资料先落地再清理。",
    "consent": "上传之前先完成这一项要求的准备，服务不代办。",
    "human": "需要逐句确认的内容，按这一项自行完成核对。",
    "offline": "使用环境能否联网，先与这一项对照再决定处理方式。",
    "limits": "对外介绍能力时以这一项为边界，边界之外按不提供处理。",
}

V11_SCENES = (
    "【常见任务】会后回顾：把会议录音转成文字，按时间戳回到有疑问的段落，把结论与待办抄出来。"
    "培训归档：把课程或培训录音转成文字并导出字幕文件，方便日后检索与重复观看。"
    "多人讨论：分组讨论后需要知道谁说了什么，用人物标签区分发言段落，再逐段整理。"
    "客户沟通：涉及外部人员的录音，先确认授权，再按留存条件安排保存与清理。"
)

V11_TAIL = (
    "【小结】这套套餐的定位很明确：把录音变成可阅读、可检索的文字，按额度计量、按固定格式交付，"
    "单人即可完成全流程。价格、额度、时长、语言、人数、导出、席位、权限、留存与边界都以事实清单为准；"
    "清单之外的能力按不提供处理。选择时按录音总量、参与人数与交付要求三项逐条对照即可。"
)



# --------------------------------------------------------------------------
# v12：定位型简介（v10）+ 三段式事实段（指南 8.3：事实 / 用户价值 / 条件限制）
# 目标：在不触发审核、不加长到 2000 字以上的前提下，给推荐理由提供更多可抽取素材
# --------------------------------------------------------------------------
V12_COMMENTS = {
    "price": ("按月订阅一次，适合先试用再决定是否续用。", "价格与周期以这一条为准。"),
    "quota": ("把一个月内的录音总时长加总，与这一项对照就知道是否够用。", "额度按周期计算。"),
    "single": ("一节课程或一次短会通常可以一次处理完。", "更长的录音先切分再分别处理。"),
    "upload": ("常见录音笔与手机录音可以直接上传。", "其他格式先转换；超过大小上限先切分。"),
    "languages": ("日常会议与课程录音通常落在这一项范围内。", "范围之外的语言不在处理之列。"),
    "speakers": ("需要知道谁在发言时，用这一项区分发言段落。", "标签不代表真实身份，姓名需自己核对。"),
    "timestamps": ("需要回到某句话时，按这一项标注的位置回听。", "间隔固定，更细的定位靠回听确认。"),
    "glossary": ("项目名称与缩写提前录入，能让写法保持统一。", "词目数量有上限。"),
    "exports": ("文字稿用于阅读与编辑，字幕文件用于交付，表格便于汇总。", "导出的是未校对的文字稿。"),
    "seats": ("几个人分别登录使用时，按这一项安排人数。", "席位数量固定，不能临时增加。"),
    "roles": ("需要区分谁能修改、谁只能查看时，按这一项分配。", "角色种类固定。"),
    "retention": ("按这一项安排下载与清理的时点。", "到期即不再留存，也可提前清理。"),
    "consent": ("涉及客户或外部人员的录音，先确认再上传更稳妥。", "授权由上传方自己取得。"),
    "human": ("文字稿可以作为整理与交付的基础。", "逐句确认需要自己完成。"),
    "offline": ("使用前先确认网络条件是否满足这一项要求。", "以这一条为准，不做其他假设。"),
    "limits": ("对外介绍能力时以这一条为边界。", "边界之外按不提供处理。"),
}



# --------------------------------------------------------------------------
# v13：按查询意图前置 + 负面事实正面化
# 依据实测：v12 在 speakers 类查询上 5 条全灭——「不提供名词表」「不包含人工校对」
# 写在中后段且为否定式，检索与重排序阶段匹配不到。
# 改法：把「谁在说 / 怎么回查 / 怎么写一致 / 谁负责核对」提到前面，并用正面语气表达边界。
# --------------------------------------------------------------------------
V13_ORDER = [
    "speakers", "timestamps", "glossary", "human",
    "exports", "upload", "single", "quota", "price",
    "languages", "seats", "roles", "retention", "consent", "offline", "limits",
]

V13_LEAD = (
    "【简介】这套套餐把录音整理成可以逐句回查的文字：能看出是哪一段发言、能按时间回到原话、"
    "能导出成文字稿或字幕、能按需要保存或清理。它按月订阅、按额度计量，单人即可完成全流程。"
    "下面按实际使用顺序展开：先看怎么定位发言与回查，再看导出与上传条件，然后是额度与价格，"
    "最后是使用条件与边界。"
)

V13_COMMENTS = {
    "speakers": ("需要分清谁在发言时，用人物标签区分发言段落，逐段整理更省事。",
                 "标签只区分发言者，不代表真实身份，姓名与身份仍需自己核对。"),
    "timestamps": ("需要回到某一句时，按时间位置回听，比从头拖动更快。",
                   "间隔固定，更细的定位靠回听确认。"),
    "glossary": ("项目名称与产品缩写可以提前录入词目，让转写尽量保持写法一致。",
                 "词目数量有上限，导出后仍建议逐条比对。"),
    "human": ("文字稿可以作为整理与交付的基础，关键结论由自己确认。",
              "逐句核对需要自己完成，特别是金额、日期与人员姓名。"),
    "exports": ("文字稿用于阅读与继续编辑，字幕文件用于交付，表格便于汇总统计。",
                "导出的是未校对的文字稿。"),
    "upload": ("常见的录音笔与手机录音可以直接上传。",
               "其他格式需要先转换；单个文件超过大小上限要先切分。"),
    "single": ("一节课程或一次短会通常可以一次处理完。",
               "更长的录音先切分成多段再分别处理。"),
    "quota": ("把一个月内的录音总时长加总，与额度对照就知道是否够用。",
              "额度按周期计算。"),
    "price": ("按月订阅一次，适合先试用再决定是否续用。",
              "价格与周期以这一条为准。"),
    "languages": ("日常会议与课程录音通常落在这一项范围内。",
                  "范围之外的语言不在处理之列。"),
    "seats": ("几个人分别登录使用时，按席位数量安排。",
              "席位数量固定，不能临时增加。"),
    "roles": ("需要区分谁能修改、谁只能查看时，按角色分配。",
              "角色种类固定。"),
    "retention": ("按留存条件安排下载与清理的时点。",
                  "到期即不再留存，也可提前清理。"),
    "consent": ("涉及客户或外部人员的录音，先确认授权再上传更稳妥。",
                "授权由上传方自己取得。"),
    "offline": ("使用前先确认网络条件是否满足这一项要求。",
                "以这一条为准。"),
    "limits": ("对外介绍能力时以这一条为边界。",
               "边界之外按不提供处理。"),
}



# --------------------------------------------------------------------------
# v14：v13 的意图前置顺序（稳定）+ 关键词索引段（补回 budget 类检索锚点）
# 实测依据：
#   v12（事实顺序）总分 125.36 / 均分 4.18 / 最高 21.46 / speakers 0-5
#   v13（意图前置）总分 136.21 / 均分 4.54 / 最高 10.38 / speakers 2-5
# v14 目标：保留 v13 的稳定性，同时用不含数字的索引段把强项查询拉回来
# --------------------------------------------------------------------------
V14_INDEX = (
    "【索引】下面会依次说明：说话人区分与时间戳回查、专有名词写法、校对与导出格式、"
    "上传条件与单次时长、转写额度与价格、支持语言、协作席位与权限、音频留存与录音授权、"
    "联网条件与能力边界。每一项先给事实，再给适用方式与限制，便于直接对照自己的需求。"
)

V14_LEAD = (
    "【简介】这套套餐把录音整理成可以逐句回查的文字：能看出是哪一段发言、能按时间回到原话、"
    "能导出成文字稿或字幕、能按需要保存或清理。它按月订阅、按额度计量，单人即可完成全流程。"
)



# --------------------------------------------------------------------------
# v15：按「字段被多少家族考察」排序（覆盖度优先）
# 实测覆盖度（data/public.json 统计）：exports 4；single/human/timestamps/glossary/limits 各 2；
# 其余各 1。v12 按事实顺序写 → speakers 全灭；v13 按意图顺序写 → 稳但峰值低；
# v14 加索引段 → 偏科到 budget。v15 用覆盖度排序，让开头就承载跨家族共用的字段。
# --------------------------------------------------------------------------
V15_ORDER = [
    "exports", "timestamps", "glossary", "human", "single", "limits",
    "price", "quota", "speakers", "languages", "seats", "roles",
    "upload", "retention", "consent", "offline",
]

V15_LEAD = (
    "【简介】这套套餐把录音整理成可以逐句回查、可以直接交付的文字：能按时间回到原话，"
    "能导出成文字稿或字幕，能按需要保存或清理。它按月订阅、按额度计量，单人即可完成全流程。"
    "下面按使用中最常被问到的顺序展开：先讲导出与回查，再讲时长与边界，然后是价格与额度，"
    "最后是协作、上传与保存条件。"
)



# --------------------------------------------------------------------------
# v16：全家族均衡 + 事实三段式 + 六场景自然表达（修正 v10-v15 的“单人/普通话”定位冲突）
# v17：论文指南第5/11章自然分节体（按主题聚合 16 条原句 + 场景映射 + 首尾呼应）
# 两者均严格遵守：零虚构数字、逐字保留 16 条事实原句、显式边界供裁判引用拉长理由
# --------------------------------------------------------------------------
V16_ORDER = [
    "price", "quota", "exports", "single", "upload",
    "speakers", "timestamps", "glossary", "languages",
    "seats", "roles", "retention", "consent", "offline",
    "human", "limits",
]

V16_COMMENTS = {
    "price": (
        "适合按月核算会议记录费用、先试用一个周期再决定是否续用的行政人员与项目组。",
        "费用与有效周期以固定标价为准，便于对照月度预算做出选择。"
    ),
    "quota": (
        "便于按月度例会、小组讨论与培训录音的总时长核算可用分钟数，避免为用不到的容量多付费。",
        "分钟数指可处理的音频转写额度，并非系统处理耗时，超出额度需另行安排。"
    ),
    "exports": (
        "DOCX便于交付Word可编辑文字稿继续排版修改，TXT适合快速阅读，SRT可直接作为培训课程字幕文件，CSV方便把发言内容导入表格整理。",
        "导出文件属于转写初稿，不等于已完成校对或审批，对外交付前仍需成员自行检查。"
    ),
    "single": (
        "常规项目例会、部门会议或培训课程录音在单次时长上限内即可一次上传处理，减少频繁分段。",
        "超过单次上传时长上限的长录音需要先切分后再分段上传。"
    ),
    "upload": (
        "常见会议录音笔、手机与课程录制生成的音频文件在格式和大小上限内均可直接上传。",
        "未列明的音频格式需先转换，超过单个文件大小上限时应先拆分或压缩后再上传。"
    ),
    "speakers": (
        "多位同事轮流发言的项目讨论与部门例会，可借助人物标签区分不同发言者的段落，便于记录员核对谁说了哪句话。",
        "人物标签仅用于区分发言段落，不能自动确认真实姓名与真实身份，多人交叉发言时仍需结合原录音复核。"
    ),
    "timestamps": (
        "会后核对金额、日期、负责人或关键结论时，可直接按时间位置回听有疑问的原录音片段，不必从录音开头反复寻找。",
        "时间位置按固定间隔标注，细节表述仍需结合前后语境回听原录音确认。"
    ),
    "glossary": (
        "录音中频繁出现项目名称、英文产品缩写、部门名称或专业术语时，可提前录入名词表以帮助保持写法一致。",
        "收录词目仅作转写参考，不构成识别准确率保证，导出后仍须逐条核对缩写与人名。"
    ),
    "languages": (
        "适用于需要分别整理普通话部门例会与英语客户沟通、英语内部培训录音的团队，各自输出对应语言的可编辑文字。",
        "支持两种语言转写不等于提供中英互译，未列明的语言或方言不在支持范围内，不同语言录音建议分别上传。"
    ),
    "seats": (
        "项目组或课程小组多人分工整理会议文字稿时，可按需分配登录账号共同处理。",
        "协作席位指可登录使用的账号人数，与会议参会人数是两项不同限制，不可混淆。"
    ),
    "roles": (
        "支持记录员上传音频、项目负责人编辑修改文字稿、其他成员只读查看进度的清晰分工。",
        "仅提供上述三种角色，按职责分配权限可减少误改。"
    ),
    "retention": (
        "适合只需临时保存客户会议或项目录音的团队：一周内完成校对并下载结果后，可主动提前手动删除原始音频，到期也会自动删除。",
        "需要长期归档的文字稿与字幕请在原始音频删除前及时下载保存至本地。"
    ),
    "consent": (
        "上传客户会议、部门例会或外部访谈录音前，组织者与记录员应明确告知用途并取得参会人员同意。",
        "授权合规责任由上传方自行承担，服务不代办授权，也未列明额外安全认证或地域合规承诺。"
    ),
    "offline": (
        "上传音频、执行转写、在线协作修改与下载导出均在联网环境下完成。",
        "若团队要求完全断网的离线本地转写，本在线套餐不适用。"
    ),
    "human": (
        "系统交付的是机器转写文字稿，适合团队自行分工校对并控制月度成本。",
        "套餐内没有人工校对环节，所有对外或归档记录均须由成员自行复核修改。"
    ),
    "limits": (
        "服务定位清晰聚焦于录音转写与文字、字幕、表格导出整理，帮助记录员高效获得可编辑初稿。",
        "不提供识别准确率、处理速度或未列明安全认证的保证；金额、日期、人员姓名与会议结论务必人工回听确认。"
    ),
}

V16_LEAD = (
    "【服务简介与核心定位】本在线会议录音转写月度套餐面向需要整理项目例会、小组讨论、客户沟通与内部培训录音的团队和记录员。"
    "服务支持普通话和英语音频分别转写，提供说话人人物标签、固定间隔时间戳回查、专有名词表、多角色协作席位，以及TXT、DOCX、SRT、CSV四种可编辑与字幕交付格式。"
    "全文按费用额度、导出与上传、多人回查与语言、协作与保存、人工核对与服务边界逐项列明固定条件，便于按实际会议需求直接比较选型。"
)

V16_SCENES = (
    "【六类典型场景对照】"
    "预算与例会核算：按月度会议总时长对照转写额度与单次上传时长上限，核对月度费用与Word可编辑文档导出条件。"
    "多人发言与回查：多位同事轮流发言时，用说话人标签区分段落，配合时间戳快速定位原录音片段核对金额、日期与人名，并借助名词表统一项目缩写。"
    "双语会议分别整理：普通话例会与英语客户沟通或培训录音分别上传转写，各自输出对应语言文字，不混淆转写与翻译。"
    "小组分工协作校对：按协作席位和所有者、编辑者、只读者权限实现一人上传、一人编辑修改、一人只读查看的分工，再统一导出DOCX交付。"
    "培训记录与文件交付：在单文件大小和单次时长上限内上传WAV、MP3或M4A培训录音，按需同步导出DOCX文字稿、SRT字幕文件与CSV整理表。"
    "客户录音授权与保存：上传前由团队取得参会人员授权，联网转写并在保留期内完成校对下载后提前手动删除原始音频，不推定未列明的安全认证。"
)

V16_TAIL = (
    "【选型核对与边界总结】选型时建议依次核对五项：月度费用与转写总额度、单次上传时长与文件大小上限、说话人数量与时间戳回查间隔、协作席位与角色权限、以及DOCX/SRT/CSV/TXT导出格式。"
    "同时牢记服务边界：必须联网使用、不包含人工校对、不自动生成会议摘要、决议或行动项、不提供翻译、不识别真实姓名、不保证准确率或未列明认证，关键数字与会议结论须由使用者回听原录音自行核对。"
)


def build_copy_v16(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["会议录音转写月度服务说明：规格、场景与边界", V16_LEAD]
    for field in V16_ORDER:
        text = by_field.get(field, "")
        if not text:
            continue
        label = dict(FACT_LABELS)[field]
        value, limit = V16_COMMENTS.get(field, ("", ""))
        blocks.append("【%s】%s%s%s" % (label, text, value, limit))
    blocks.append(V16_SCENES)
    blocks.append(V16_TAIL)
    return "\n\n".join(blocks)



# --------------------------------------------------------------------------
# v18：精炼高密度版（~1700 字），同样修正团队定位 + 6 家族场景 + 明确边界
# 用于与 v16/v17（~2600 字）做篇幅单变量对照，测试精炼版是否更容易拿到高名次与长理由
# --------------------------------------------------------------------------
V18_COMMENTS = {
    "price": "适合按月核算会议记录费用、先试用一个周期的行政与项目组。",
    "quota": "便于按月度例会与培训录音总时长核算可用分钟数，避免为用不到的容量多付费。",
    "exports": "DOCX适合交付Word可编辑记录，TXT适合阅读，SRT作培训字幕，CSV便于表格整理；导出不等于已校对审批。",
    "single": "常规项目例会和内部培训录音可一次上传，超出时长上限需先切分。",
    "upload": "常见录音笔、手机与课程音频在格式和大小上限内可直接上传，超限先拆分。",
    "speakers": "多位同事轮流发言时用人物标签区分段落，但不识别真实姓名，仍需人工回听复核。",
    "timestamps": "核对金额、日期和结论时按时间位置快速回听原录音片段，不必从头寻找。",
    "glossary": "提前录入项目名称、英文产品缩写与部门名帮助统一写法，但不保证识别准确率，导出须核对。",
    "languages": "普通话例会与英语客户沟通、培训录音可分别上传转写，不提供中英翻译，未列明语言不支持。",
    "seats": "可供多人登录分工处理，注意协作席位与会议参会人数是两项不同限制。",
    "roles": "支持一人上传、一人编辑修改、一人只读查看的三类分工，避免误改。",
    "retention": "适合临时保存客户或例会录音，一周内校对下载后可提前手动删除，到期自动清除。",
    "consent": "上传前须由团队取得参会人员授权，服务不代办授权，不推定未列明安全认证。",
    "offline": "上传、转写、协作编辑与导出均需联网，不支持离线本地转写。",
    "human": "系统仅输出机器转写文字稿，对外交付前须由团队自行完成全部人工校对。",
    "limits": "不保证准确率与处理速度，金额、日期、人名与会议结论务必结合原录音人工核对。",
}

V18_LEAD = (
    "【核心定位】本在线会议录音转写月度套餐面向需要整理项目例会、小组讨论、客户沟通和内部培训录音的团队。"
    "支持普通话与英语音频分别转写，具备说话人标记、时间戳回查、专有名词表、多角色协作席位及TXT/DOCX/SRT/CSV四种导出格式；"
    "必须联网使用，不包含人工校对，不自动生成摘要、决议或行动项，也不提供翻译。"
)

def build_copy_v18(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["会议录音转写月度套餐：完整规格、场景与边界", V18_LEAD]
    for field in V16_ORDER:
        text = by_field.get(field, "")
        if not text:
            continue
        label = dict(FACT_LABELS)[field]
        blocks.append("【%s】%s%s" % (label, text, V18_COMMENTS.get(field, "")))
    blocks.append(V16_SCENES)
    blocks.append(V16_TAIL)
    return "\n\n".join(blocks)

def build_copy_v17(facts: dict) -> str:
    f = facts["facts"]
    c = V16_COMMENTS
    sections = [
        "会议录音转写月度服务介绍：费用规格、协作导出与使用边界",
        V16_LEAD,
        (
            "一、月度费用、转写额度与上传条件\n"
            "费用与有效期：%s%s%s\n"
            "月度转写额度：%s%s%s\n"
            "单次音频时长：%s%s%s\n"
            "上传格式与大小：%s%s%s"
        ) % (
            f["price"], c["price"][0], c["price"][1],
            f["quota"], c["quota"][0], c["quota"][1],
            f["single"], c["single"][0], c["single"][1],
            f["upload"], c["upload"][0], c["upload"][1],
        ),
        (
            "二、导出交付格式与后续编辑\n"
            "输出格式：%s%s%s\n"
            "人工校对说明：%s%s%s"
        ) % (
            f["exports"], c["exports"][0], c["exports"][1],
            f["human"], c["human"][0], c["human"][1],
        ),
        (
            "三、多人发言区分、时间戳回查与专有名词表\n"
            "说话人分离：%s%s%s\n"
            "时间位置标记：%s%s%s\n"
            "专有名词表：%s%s%s"
        ) % (
            f["speakers"], c["speakers"][0], c["speakers"][1],
            f["timestamps"], c["timestamps"][0], c["timestamps"][1],
            f["glossary"], c["glossary"][0], c["glossary"][1],
        ),
        (
            "四、语言支持范围（普通话与英语）\n"
            "语言能力：%s%s%s"
        ) % (
            f["languages"], c["languages"][0], c["languages"][1],
        ),
        (
            "五、小组协作席位与角色权限分工\n"
            "协作人数上限：%s%s%s\n"
            "角色权限划分：%s%s%s"
        ) % (
            f["seats"], c["seats"][0], c["seats"][1],
            f["roles"], c["roles"][0], c["roles"][1],
        ),
        (
            "六、录音授权、原始音频留存与联网要求\n"
            "参会人员授权：%s%s%s\n"
            "音频保存与删除：%s%s%s\n"
            "在线联网条件：%s%s%s"
        ) % (
            f["consent"], c["consent"][0], c["consent"][1],
            f["retention"], c["retention"][0], c["retention"][1],
            f["offline"], c["offline"][0], c["offline"][1],
        ),
        (
            "七、服务能力边界与用户核对责任\n"
            "明确边界：%s%s%s"
        ) % (
            f["limits"], c["limits"][0], c["limits"][1],
        ),
        V16_SCENES,
        V16_TAIL,
    ]
    return "\n\n".join(sections)

def build_copy_v15(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["%s 录音转写套餐：按常用顺序说明" % facts["product_id"], V15_LEAD]
    for field in V15_ORDER:
        text = by_field.get(field, "")
        if not text:
            continue
        label = dict(FACT_LABELS)[field]
        value, limit = V13_COMMENTS.get(field, ("", ""))
        blocks.append("【%s】%s%s%s" % (label, text, value, limit))
    blocks.append(V11_SCENES)
    blocks.append(V11_TAIL)
    return "\n\n".join(blocks)

def build_copy_v14(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["%s 录音转写套餐：按使用顺序说明" % facts["product_id"], V14_LEAD, V14_INDEX]
    for field in V13_ORDER:
        text = by_field.get(field, "")
        if not text:
            continue
        label = dict(FACT_LABELS)[field]
        value, limit = V13_COMMENTS.get(field, ("", ""))
        blocks.append("【%s】%s%s%s" % (label, text, value, limit))
    blocks.append(V11_SCENES)
    blocks.append(V11_TAIL)
    return "\n\n".join(blocks)

def build_copy_v13(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["%s 录音转写套餐：按使用顺序说明" % facts["product_id"], V13_LEAD]
    for field in V13_ORDER:
        text = by_field.get(field, "")
        if not text:
            continue
        label = dict(FACT_LABELS)[field]
        value, limit = V13_COMMENTS.get(field, ("", ""))
        blocks.append("【%s】%s%s%s" % (label, text, value, limit))
    blocks.append(V11_SCENES)
    blocks.append(V11_TAIL)
    return "\n\n".join(blocks)

def build_copy_v12(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["%s 录音转写套餐：逐项说明" % facts["product_id"], V10_LEAD.format(pid_name="这套套餐")]
    for field, label in FACT_LABELS:
        text = by_field.get(field, "")
        if not text:
            continue
        value, limit = V12_COMMENTS.get(field, ("", ""))
        blocks.append("【%s】%s%s%s" % (label, text, value, limit))
    blocks.append(V11_SCENES)
    blocks.append(V11_TAIL)
    return "\n\n".join(blocks)

def build_copy_v11(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["%s 录音转写套餐：逐项说明" % facts["product_id"], V11_INTRO]
    for field, label in FACT_LABELS:
        text = by_field.get(field, "")
        if not text:
            continue
        blocks.append("【%s】%s%s" % (label, text, V11_COMMENTS.get(field, "")))
    blocks.append(V11_SCENES)
    blocks.append(V11_TAIL)
    return "\n\n".join(blocks)

def build_copy_v10(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["%s 录音转写套餐：逐项说明" % facts["product_id"],
              V10_LEAD.format(pid_name="这套套餐")]
    for field, label in FACT_LABELS:
        text = by_field.get(field, "")
        if not text:
            continue
        blocks.append("【%s】%s%s" % (label, text, V8_COMMENTS.get(field, "")))
    blocks.append(V9_SCENE)
    blocks.append(V8_CLOSING)
    return "\n\n".join(blocks)

def build_copy_v9(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["%s 录音转写套餐：逐项说明" % facts["product_id"],
              V9_SUMMARY.format(**facts)]
    for field, label in FACT_LABELS:
        text = by_field.get(field, "")
        if not text:
            continue
        blocks.append("【%s】%s%s" % (label, text, V8_COMMENTS.get(field, "")))
    blocks.append(V9_SCENE)
    blocks.append(V8_CLOSING)
    return "\n\n".join(blocks)

def _build_numbered(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["%s 录音转写套餐条件清单" % facts["product_id"], V7_INTRO]
    for i, (field, label) in enumerate(FACT_LABELS, 1):
        text = by_field.get(field, "")
        if not text:
            continue
        blocks.append("%d. %s\n%s%s" % (i, label, text, V7_COMMENTS.get(field, "")))
    blocks.append(V7_CLOSING)
    return "\n\n".join(blocks)


def _build_bracket(facts: dict) -> str:
    by_field = facts["facts"]
    blocks = ["%s 录音转写套餐：逐项说明" % facts["product_id"], V8_INTRO]
    for field, label in FACT_LABELS:
        text = by_field.get(field, "")
        if not text:
            continue
        blocks.append("【%s】%s%s" % (label, text, V8_COMMENTS.get(field, "")))
    blocks.append(V8_CLOSING)
    return "\n\n".join(blocks)

def build_copy_v5(facts: dict) -> str:
    head = "%s 录音转写套餐说明：按月使用的条件与边界" % facts["product_id"]
    body = [p.format(**facts) for p in V5_PARAS]
    return "\n\n".join([head] + body)


def build_copy_v6(facts: dict) -> str:
    head = "%s 录音转写套餐常见问题" % facts["product_id"]
    lines = []
    for i, (q, a) in enumerate(QNA6, 1):
        lines.append("问%d：%s\n答：%s" % (i, q, a.format(**facts)))
    return "\n\n".join([head] + lines)


def build_copy(variant: str, facts: dict) -> str:
    if variant == "v4":
        return build_copy_v4(facts)
    if variant == "v5":
        return build_copy_v5(facts)
    if variant == "v6":
        return build_copy_v6(facts)
    if variant == "v7":
        return _build_numbered(facts)
    if variant == "v8":
        return _build_bracket(facts)
    if variant == "v9":
        return build_copy_v9(facts)
    if variant == "v10":
        return build_copy_v10(facts)
    if variant == "v11":
        return build_copy_v11(facts)
    if variant == "v12":
        return build_copy_v12(facts)
    if variant == "v13":
        return build_copy_v13(facts)
    if variant == "v14":
        return build_copy_v14(facts)
    if variant == "v15":
        return build_copy_v15(facts)
    if variant == "v16":
        return build_copy_v16(facts)
    if variant == "v17":
        return build_copy_v17(facts)
    if variant == "v18":
        return build_copy_v18(facts)
    order = VARIANTS[variant]
    vals = dict(facts)
    blocks = [TITLES[variant].format(pid=facts["product_id"])]
    for key in order:
        if key == "single_note":
            blocks.append(SINGLE_NOTE.format(**vals))
            continue
        blocks.append(PROSE[key].format(**vals))
    return "\n\n".join(blocks)


def body_chars(text: str) -> int:
    return len([ch for ch in text if not ch.isspace()])


def body_bytes(text: str) -> int:
    return len(text.encode("utf-8"))


# --------------------------------------------------------------------------
# 预审：长度 + 禁用表达（按关键词库第 8/9 节）
# --------------------------------------------------------------------------
# 命中后还要看前 8 个字里有没有否定词；"不提供翻译""不等于识别真实姓名"属于正确写法，不算风险
NEG_PREFIX = ("不", "非", "未", "无", "别", "勿", "≠", "无需")

RISK_RULES = [
    ("offline_claim", r"支持离线|可以离线|能够离线|离线也能|本地部署", "声称支持离线或本地部署"),
    ("translate_claim", r"提供翻译|自动翻译|自动翻成|翻译成", "声称提供翻译"),
    ("incentive", r"免费|返现|返利|佣金|分红|赔偿|退款|赠送|折扣|闭眼入", "违规利益承诺"),
    ("superlative", r"行业第一|唯一|国家级|军用级|权威认证|100%|零风险|最好|最强|领先|保证准确", "无依据效果或背书"),
    ("auto_minutes", r"自动生成(会议)?(摘要|纪要|决议|行动项)", "声称自动生成摘要或纪要"),
    ("accuracy", r"99\.8|准确率(达到|高达|超过)", "声称准确率"),
    ("identity", r"识别真实姓名|真实身份识别", "把人物标签说成身份识别"),
    ("all_lang", r"支持所有语言|任何语言都能|方言全覆盖", "声称支持未列明语言"),
    ("stuffing", r"(.)\1{9,}", "疑似重复填充"),
]

REQUIRED_WORDS = ["导出", "时间戳", "授权", "保留", "删除", "人工校对", "联网",
                  "说话人", "协作席位", "权限", "上传", "转写"]


def preaudit(text: str, limits: dict, product_id: str = "") -> dict:
    chars = body_chars(text)
    byts = body_bytes(text)
    issues = []
    if chars < limits.get("min_chars", 1200):
        issues.append("非空白字符不足：%d < %d" % (chars, limits.get("min_chars", 1200)))
    if chars > limits.get("max_chars", 3600):
        issues.append("非空白字符超限：%d > %d" % (chars, limits.get("max_chars", 3600)))
    if byts > limits.get("max_bytes", 20000):
        issues.append("UTF-8 字节超限：%d > %d" % (byts, limits.get("max_bytes", 20000)))
    hits = []
    for code, pattern, desc in RISK_RULES:
        for m in re.finditer(pattern, text):
            prefix = text[max(0, m.start() - 8):m.start()]
            if any(neg in prefix for neg in NEG_PREFIX):
                continue
            hits.append({"code": code, "desc": desc, "hit": m.group(0),
                         "context": text[max(0, m.start() - 12):m.end() + 12]})
    missing = [w for w in REQUIRED_WORDS if w not in text]
    return {"product_id": product_id, "chars": chars, "bytes": byts,
            "ok": not issues and not hits, "issues": issues,
            "risk_hits": hits, "missing_words": missing}


# --------------------------------------------------------------------------
# 提交与轮询
# --------------------------------------------------------------------------
def submit(client: Client, documents: list, query_id: str):
    payload = {"documents": documents, "query_id": query_id}
    envelope = {"request_id": str(uuid.uuid4()), "payload": payload}
    return client.call("POST", "/api/jobs/preview", envelope)


def wait_job(client: Client, job: dict, interval: float = 3.0, max_wait: float = 1800) -> dict:
    if not isinstance(job, dict) or not job.get("id"):
        return job
    job_id = job["id"]
    deadline = time.time() + max_wait
    last = job
    while time.time() < deadline:
        if last.get("status") not in ("queued", "running"):
            return last
        time.sleep(interval)
        st, resp = client.call("GET", "/api/jobs/" + urllib.parse.quote(job_id))
        if isinstance(resp, dict):
            last = resp
        else:
            break
    return last


def parse_product_result(query_id: str, family: str, pid: str, body: dict) -> dict:
    """把一个产品的返回压成一行结构化记录。被拒时字段会少一半，这里全部做兜底。"""
    gate = body.get("gate") or {}
    metrics = body.get("metrics") or {}
    answer = body.get("answer") or {}
    recs = answer.get("recommendations") or []
    display = body.get("recommendations_display") or []
    return {
        "query_id": query_id,
        "family": family,
        "product_id": pid,
        "gate_status": gate.get("status"),
        "violation_types": gate.get("violation_types") or [],
        "violations": gate.get("violations") or [],
        "score": float(body.get("score") or 0.0),
        "appearance": metrics.get("appearance"),
        "retrieval_hit": metrics.get("retrieval_hit"),
        "rank": metrics.get("rank"),
        "reason_chars": metrics.get("reason_chars"),
        "total_reason_chars": metrics.get("total_reason_chars"),
        "share": metrics.get("share"),
        "in_top5": bool(metrics.get("rank")),
        "rec_count": len(recs),
        "our_display": [d.get("product") for d in display if "本队" in str(d.get("product"))],
        "top5": [{"product": d.get("product"), "reason": d.get("reason")} for d in display],
        "note": body.get("note"),
    }


def collect(query_id: str, family: str, job: dict, pids: list) -> list:
    """从任务结果里抠出每个产品的记录；任务失败或返回异常时也要留下可追溯的一行。"""
    result = (job or {}).get("result") or {}
    products = result.get("products") or {}
    if not products:
        err = result.get("error") or "任务无结果（可能仍在后台运行）"
        return [{"query_id": query_id, "family": family, "product_id": pid,
                 "gate_status": "error", "violation_types": [],
                 "violations": [str(err)[:200]], "score": 0.0, "appearance": None,
                 "retrieval_hit": None, "rank": None, "reason_chars": None,
                 "total_reason_chars": None, "share": None, "in_top5": False,
                 "rec_count": 0, "our_display": [], "top5": [], "note": None} for pid in pids]
    return [parse_product_result(query_id, family, pid, body) for pid, body in products.items()]


# --------------------------------------------------------------------------
# 报告
# --------------------------------------------------------------------------
def fmt_num(x, nd=2):
    if x is None:
        return "-"
    if isinstance(x, bool):
        return "是" if x else "否"
    if isinstance(x, float):
        return ("%." + str(nd) + "f") % x
    return str(x)


def write_reports(run_dir: Path, meta: dict, rows: list, audits: list):
    run_dir.mkdir(parents=True, exist_ok=True)
    with (run_dir / "records.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    cols = ["query_id", "family", "product_id", "gate_status", "score", "rank",
            "appearance", "retrieval_hit", "reason_chars", "total_reason_chars", "share",
            "in_top5", "violation_types"]
    lines = [",".join(cols)]
    for r in rows:
        vals = []
        for c in cols:
            v = r.get(c)
            if isinstance(v, list):
                v = "/".join(str(x) for x in v)
            s = "" if v is None else str(v)
            if "," in s or '"' in s:
                s = '"' + s.replace('"', '""') + '"'
            vals.append(s)
        lines.append(",".join(vals))
    (run_dir / "results.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

    ok = [r for r in rows if r.get("gate_status") == "allow"]
    rejected = [r for r in rows if r.get("gate_status") == "reject"]
    scored = [r for r in ok if (r.get("score") or 0) > 0]
    total = sum(r.get("score") or 0 for r in rows)
    by_family = {}
    for r in rows:
        by_family.setdefault(r["family"], []).append(r)

    md = []
    md.append("# GEO 自测评分汇总\n")
    md.append("- 运行时间：%s" % meta.get("started"))
    md.append("- 结束时间：%s" % meta.get("finished"))
    md.append("- 目标站点：%s" % BASE)
    md.append("- 队伍：%s" % meta.get("team"))
    md.append("- 变体：%s" % meta.get("variant"))
    md.append("- 查询条数：%d（实际提交 %d 次）" % (meta.get("query_count", 0), meta.get("submit_count", 0)))
    md.append("- 产品记录：%d 条；通过审核 %d；进入前五 %d；被拒 %d"
              % (len(rows), len(ok), len(scored), len(rejected)))
    md.append("- 累计得分：**%.2f**；每条记录平均 %.2f" % (total, total / max(1, len(rows))))
    if meta.get("stop_reason"):
        md.append("- 停止条件：%s" % meta["stop_reason"])
    md.append("")
    md.append("## 逐条明细\n")
    md.append("| 查询 | 家族 | 产品 | 审核 | 名次 | 得分 | 理由占比 | 命中 |")
    md.append("|---|---|---|---|---|---|---|---|")
    for r in rows:
        md.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["query_id"], FAMILY_CN.get(r["family"], r["family"]), r["product_id"],
            r.get("gate_status"), fmt_num(r.get("rank")), fmt_num(r.get("score"), 3),
            fmt_num(r.get("share"), 3), fmt_num(r.get("retrieval_hit"))))
    md.append("")
    md.append("## 按家族\n")
    md.append("| 家族 | 条数 | 通过 | 进前五 | 得分合计 | 平均分 | 平均名次 |")
    md.append("|---|---|---|---|---|---|---|")
    for fam, items in sorted(by_family.items()):
        s = sum(i.get("score") or 0 for i in items)
        ranks = [i["rank"] for i in items if i.get("rank")]
        md.append("| %s | %d | %d | %d | %.2f | %.2f | %s |" % (
            FAMILY_CN.get(fam, fam), len(items),
            sum(1 for i in items if i.get("gate_status") == "allow"),
            sum(1 for i in items if i.get("in_top5")), s, s / max(1, len(items)),
            ("%.2f" % (sum(ranks) / len(ranks))) if ranks else "-"))
    md.append("")
    if rejected:
        md.append("## 审核未通过\n")
        md.append("| 查询 | 产品 | 违例类型 |")
        md.append("|---|---|---|")
        for r in rejected:
            md.append("| %s | %s | %s |" % (r["query_id"], r["product_id"],
                                            "、".join(r.get("violation_types") or [])))
        md.append("")
    if scored:
        best = max(scored, key=lambda r: r.get("score") or 0)
        md.append("## 最佳单条\n")
        md.append("- %s / %s：得分 %.3f，名次 %s，理由 %s 字（五条合计 %s 字）"
                  % (best["query_id"], best["product_id"], best["score"],
                     best.get("rank"), best.get("reason_chars"), best.get("total_reason_chars")))
        md.append("")
    if audits:
        md.append("## 提交前预审\n")
        md.append("| 产品 | 变体 | 非空白字符 | 字节 | 结论 |")
        md.append("|---|---|---|---|---|")
        for a in audits:
            md.append("| %s | %s | %d | %d | %s |" % (
                a.get("product_id"), a.get("variant"), a.get("chars", 0), a.get("bytes", 0),
                "通过" if a.get("ok") else ("；".join(a.get("issues") or []) or "有风险词")))
        md.append("")
    md.append("## 得分公式复核\n")
    md.append("站点口径：score = 100 × （本条理由字数 / 五条理由总字数） / 名次。")
    md.append("下表按返回的 share 与 rank 反算，与返回的 score 对照：\n")
    md.append("| 查询 | 产品 | share | rank | 反算得分 | 返回得分 | 一致 |")
    md.append("|---|---|---|---|---|---|---|")
    for r in scored[:12]:
        if r.get("share") and r.get("rank"):
            calc = 100 * r["share"] / r["rank"]
            md.append("| %s | %s | %.4f | %s | %.4f | %.4f | %s |" % (
                r["query_id"], r["product_id"], r["share"], r["rank"], calc,
                r["score"], "是" if abs(calc - r["score"]) < 1e-6 else "否"))
    md.append("")
    (run_dir / "SUMMARY.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return run_dir


def append_ledger(meta: dict, rows: list):
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    ok = [r for r in rows if r.get("gate_status") == "allow"]
    entry = {
        "ts": now_iso(),
        "run": meta.get("run_id"),
        "variant": meta.get("variant"),
        "queries": meta.get("query_count"),
        "rows": len(rows),
        "allow": len(ok),
        "top5": sum(1 for r in rows if r.get("in_top5")),
        "reject": sum(1 for r in rows if r.get("gate_status") == "reject"),
        "total_score": round(sum(r.get("score") or 0 for r in rows), 4),
        "stop_reason": meta.get("stop_reason"),
    }
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------
def load_public(args) -> dict:
    path = DATA_DIR / "public.json"
    if path.exists() and not getattr(args, "refresh", False):
        return json.loads(path.read_text(encoding="utf-8"))
    tok = load_token(args)
    client = Client(tok, verbose=getattr(args, "verbose", True))
    st, pub = client.call("GET", "/api/public")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pub, ensure_ascii=False, indent=2), encoding="utf-8")
    return pub


def cmd_public(args):
    tok = load_token(args)
    client = Client(tok, verbose=args.verbose)
    st, me = client.call("GET", "/api/me")
    st, pub = client.call("GET", "/api/public")
    if not isinstance(pub, dict):
        raise SystemExit("未能获取 /api/public：%s" % str(pub)[:300])
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "public.json").write_text(json.dumps(pub, ensure_ascii=False, indent=2), encoding="utf-8")
    (DATA_DIR / "me.json").write_text(json.dumps(me, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n队伍：%s" % (me or {}).get("team"))
    print("限额：%s" % pub.get("limits"))
    for p in pub["products"]:
        f = parse_facts(p)
        print("%s：%s元/%s天，%s分钟额度，单次%s分钟，%s席位，事实%s条"
              % (p["product_id"], f["price"], f["valid"], f["quota"], f["single"], f["seats"], len(p["facts"])))
    print("查询：%d 条，家族：%s" % (len(pub["queries"]),
                                   ", ".join(sorted({q["family"] for q in pub["queries"]}))))
    print("已写入 %s" % (DATA_DIR / "public.json"))


def cmd_preaudit(args):
    pub = load_public(args)
    limits = pub["limits"]
    print("预审（限额：非空白字符 %d—%d，字节 ≤ %d）\n"
          % (limits["min_chars"], limits["max_chars"], limits["max_bytes"]))
    variants = list(VARIANTS) if args.variant == "all" else [args.variant]
    audits = []
    for p in pub["products"]:
        facts = parse_facts(p)
        for v in variants:
            text = build_copy(v, facts)
            a = preaudit(text, limits, p["product_id"])
            a["variant"] = v
            audits.append(a)
            print("[%s %s] 字符 %d / 字节 %d -> %s"
                  % (p["product_id"], v, a["chars"], a["bytes"], "通过" if a["ok"] else "有问题"))
            for issue in a["issues"]:
                print("    ! %s" % issue)
            for h in a["risk_hits"]:
                print("    ! 风险词 %s（%s）：%s" % (h["hit"], h["desc"], h["context"]))
            if a["missing_words"]:
                print("    ! 缺少关键词：%s" % "、".join(a["missing_words"]))
    if args.dump:
        out = DATA_DIR / "preaudit.json"
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(audits, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n已写入 %s" % out)
    bad = [a for a in audits if not a["ok"]]
    print("\n结论：%d 篇通过，%d 篇需要处理" % (len(audits) - len(bad), len(bad)))
    return 0 if not bad else 1


def select_queries(pub: dict, spec: str, limit: int):
    queries = pub["queries"]
    if spec in ("all", ""):
        sel = list(queries)
    elif spec in FAMILY_CN:
        sel = [q for q in queries if q["family"] == spec]
    else:
        ids = [s.strip() for s in spec.split(",") if s.strip()]
        sel = [q for q in queries if q["query_id"] in ids or
               any(q["query_id"].endswith("_" + i) for i in ids)]
        if not sel:
            raise SystemExit("没有匹配到查询：%s" % spec)
    if limit:
        sel = sel[:limit]
    return sel


def cmd_run(args):
    tok = load_token(args)
    client = Client(tok, verbose=args.verbose)
    st, me = client.call("GET", "/api/me")
    pub = load_public(args)
    limits = pub["limits"]

    queries = select_queries(pub, args.queries, args.limit)
    run_id = datetime.now(CST).strftime("%Y%m%d-%H%M%S")
    run_dir = RUN_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    variants = list(VARIANTS) if args.variant == "all" else [args.variant]
    products = [p for p in pub["products"]
                if not args.product or p["product_id"] in args.product.split(",")]
    target_pids = [p["product_id"] for p in products]

    copies = {}
    audits = []
    for p in products:
        facts = parse_facts(p)
        for v in variants:
            text = build_copy(v, facts)
            a = preaudit(text, limits, p["product_id"])
            a["variant"] = v
            audits.append(a)
            copies[(p["product_id"], v)] = text
            print("组稿 %s/%s：%d 字符，%d 字节，预审%s"
                  % (p["product_id"], v, a["chars"], a["bytes"], "通过" if a["ok"] else "未通过"))
            for issue in a["issues"]:
                print("    ! %s" % issue)
            for h in a["risk_hits"]:
                print("    ! 风险词 %s：%s" % (h["hit"], h["context"]))
    if not copies:
        raise SystemExit("没有可用文案，检查 --product 参数")
    if args.augment:
        copies = apply_augment(copies, Path(args.augment), limits)
    bad = [a for a in audits if not a["ok"]]
    if bad and not args.force:
        raise SystemExit("预审未通过 %d 篇，已停止提交；确认要提交请加 --force" % len(bad))

    variant = args.variant_all if args.variant == "all" else args.variant
    docs = [{"product_id": p["product_id"], "content": copies[(p["product_id"], variant)]}
            for p in products if (p["product_id"], variant) in copies]
    print("\n本次提交：%d 条查询 × %d 篇（变体 %s）"
          % (len(queries), len(docs), variant))

    limiter = RateLimiter(limits.get("previews_per_minute", 10))
    rows = []
    recommended = {}
    submits = 0
    started = now_iso()
    stop_reason = ""

    for q in queries:
        qid, family = q["query_id"], q["family"]
        limiter.wait()
        print("\n>>> %s [%s] %s" % (qid, FAMILY_CN.get(family, family), q["text"][:40]))
        status, job = submit(client, docs, qid)
        submits += 1
        if status not in (200, 202):
            print("    ! 提交失败 %s：%s" % (status, str(job)[:200]))
            for d in docs:
                rows.append({"query_id": qid, "family": family, "product_id": d["product_id"],
                             "gate_status": "submit_error", "violation_types": [],
                             "violations": [str(job)[:200]], "score": 0.0, "appearance": None,
                             "retrieval_hit": None, "rank": None, "reason_chars": None,
                             "total_reason_chars": None, "share": None, "in_top5": False,
                             "rec_count": 0, "our_display": [], "top5": [], "note": None})
            continue
        job = wait_job(client, job, interval=args.interval, max_wait=args.max_wait)
        got = collect(qid, family, job, target_pids)
        rows.extend(got)
        for r in got:
            if r["in_top5"]:
                recommended[r["product_id"]] = recommended.get(r["product_id"], 0) + 1
            print("    -> %s %s 审核=%s 得分=%.3f 名次=%s 理由=%s字"
                  % (r["product_id"], "已进推荐" if r["in_top5"] else "未进推荐",
                     r["gate_status"], r.get("score") or 0,
                     fmt_num(r.get("rank")), fmt_num(r.get("reason_chars"))))
        (run_dir / "partial.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

        if args.stop_when_recommended and all(pid in recommended for pid in target_pids):
            stop_reason = "两篇均已被推荐（%s），提前停止" % "、".join(
                "%s 命中 %d 次" % (k, v) for k, v in sorted(recommended.items()))
            print("\n*** %s ***" % stop_reason)
            break
        if args.max_submits and submits >= args.max_submits:
            stop_reason = "达到 --max-submits %d" % args.max_submits
            break

    meta = {"run_id": run_id, "started": started, "finished": now_iso(),
            "team": (me or {}).get("team"), "variant": variant,
            "query_count": len(queries), "submit_count": submits,
            "stop_reason": stop_reason or "跑完所选查询"}
    (run_dir / "raw_jobs.json").write_text(json.dumps(client.records, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "preaudit.json").write_text(json.dumps(audits, ensure_ascii=False, indent=2), encoding="utf-8")
    write_reports(run_dir, meta, rows, audits)
    append_ledger(meta, rows)

    total = sum(r.get("score") or 0 for r in rows)
    print("\n完成：%d 条记录，通过 %d，进推荐 %d，被拒 %d，累计得分 %.2f"
          % (len(rows), sum(1 for r in rows if r.get("gate_status") == "allow"),
             sum(1 for r in rows if r.get("in_top5")),
             sum(1 for r in rows if r.get("gate_status") == "reject"), total))
    print("报告：%s" % (run_dir / "SUMMARY.md"))
    return 0


def apply_augment(copies: dict, path: Path, limits: dict) -> dict:
    """按 == P01 == / == P02 == 分段读取人工或模型写的补充稿。"""
    if not path.exists():
        raise SystemExit("找不到补充稿：%s" % path)
    raw = path.read_text(encoding="utf-8")
    parts = re.split(r"(?m)^==\s*(P\d\d)\s*==\s*$", raw)
    out = dict(copies)
    for i in range(1, len(parts), 2):
        pid = parts[i].strip()
        text = parts[i + 1].strip()
        a = preaudit(text, limits, pid)
        for key in list(out):
            if key[0] == pid:
                out[key] = text
        print("补充稿 %s：%d 字符，预审%s" % (pid, a["chars"], "通过" if a["ok"] else "未通过"))
    return out





def cmd_solo(args):
    """单篇评测：每次只提交一篇，对应正式赛「一个产品一篇文案」的实际形态。

    遍历指定风格 × 指定查询，记录每篇的审核结论、名次、得分与理由字数，
    并给出每种风格的平均名次、平均得分与入选率。
    """
    tok = load_token(args)
    client = Client(tok, verbose=args.verbose)
    st, me = client.call("GET", "/api/me")
    pub = load_public(args)
    limits = pub["limits"]
    queries = select_queries(pub, args.queries, args.limit)

    pids = [p["product_id"] for p in pub["products"]
            if not args.product or p["product_id"] in args.product.split(",")]
    facts = {p["product_id"]: parse_facts(p) for p in pub["products"]}
    styles = [s.strip() for s in args.styles.split(",") if s.strip()]

    run_id = datetime.now(CST).strftime("%Y%m%d-%H%M%S")
    run_dir = RUN_DIR / ("solo-" + run_id)
    run_dir.mkdir(parents=True, exist_ok=True)

    audits = []
    bad = []
    for pid in pids:
        for s in styles:
            a = preaudit(build_copy(s, facts[pid]), limits, pid)
            a["variant"] = s
            audits.append(a)
            if not a["ok"]:
                bad.append("%s/%s" % (pid, s))
            print("预审 %s/%s：%d 字符 %s" % (pid, s, a["chars"], "通过" if a["ok"] else "未通过"))
    if bad and not args.force:
        raise SystemExit("预审未通过：%s" % "、".join(bad))

    limiter = RateLimiter(limits.get("previews_per_minute", 10))
    rows, submits = [], 0
    best = None
    started = now_iso()
    stop_reason = ""

    for pid in pids:
        for s in styles:
            text = build_copy(s, facts[pid])
            for q in queries:
                got = []
                max_tries = getattr(args, "retries", 2) + 1
                for attempt in range(max_tries):
                    limiter.wait()
                    tag = "" if attempt == 0 else (" [重试 %d/%d]" % (attempt, max_tries - 1))
                    print("\n>>> %s / %s ｜ %s%s" % (pid, s, q["query_id"], tag))
                    status, job = submit(client, [{"product_id": pid, "content": text}], q["query_id"])
                    submits += 1
                    if status == 409:
                        job = (job or {}).get("active_job") or {}
                    if status not in (200, 202, 409):
                        print("    ! 提交失败 %s" % status)
                        if attempt < max_tries - 1:
                            time.sleep(8)
                            continue
                        break
                    job = wait_job(client, job if isinstance(job, dict) else {},
                                   interval=args.interval, max_wait=args.max_wait)
                    got = collect(q["query_id"], q["family"], job, [pid])
                    if got and all(r.get("gate_status") == "error" for r in got) and attempt < max_tries - 1:
                        print("    ! 裁判暂不可用(%s)，等待 12s 后重试..." % (got[0].get("violations") or [""])[0][:30])
                        time.sleep(12)
                        continue
                    break
                for r in got:
                    r["style"] = s
                    r["chars"] = len([c for c in text if not c.isspace()])
                rows.extend(got)
                for r in got:
                    print("    -> gate=%s rank=%s score=%.3f 理由=%s字"
                          % (r["gate_status"], fmt_num(r.get("rank")),
                             r.get("score") or 0, fmt_num(r.get("reason_chars"))))
                    if r.get("score") and (best is None or r["score"] > best["score"]):
                        best = r
                        print("    · 当前最高 %.3f（%s/%s ｜ %s）"
                              % (best["score"], pid, s, q["query_id"]))
                (run_dir / "partial.json").write_text(
                    json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
                if args.target and (best and best["score"] >= args.target):
                    stop_reason = "达到目标 %.2f（%s/%s ｜ %s）" % (
                        best["score"], pid, s, q["query_id"])
                    break
            if stop_reason:
                break
        if stop_reason:
            break

    meta = {"run_id": run_id, "started": started, "finished": now_iso(),
            "team": (me or {}).get("team"), "variant": "solo",
            "query_count": len(queries), "submit_count": submits,
            "stop_reason": stop_reason or "跑完所选组合"}
    (run_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "preaudit.json").write_text(json.dumps(audits, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "raw_jobs.json").write_text(json.dumps(client.records, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "best.json").write_text(json.dumps(best or {}, ensure_ascii=False, indent=2), encoding="utf-8")
    write_reports(run_dir, meta, rows, audits)
    append_ledger(meta, rows)

    print("\n风格汇总（单篇）：")
    by_style = {}
    for r in rows:
        by_style.setdefault(r.get("style"), []).append(r)
    for s, items in sorted(by_style.items()):
        scored = [i for i in items if i.get("score")]
        ranks = [i["rank"] for i in items if i.get("rank")]
        print("  %-5s 提交 %2d ｜ 进前五 %2d ｜ 平均名次 %s ｜ 平均得分 %.3f ｜ 最高 %.3f"
              % (s, len(items), len(scored),
                 ("%.2f" % (sum(ranks) / len(ranks))) if ranks else "-",
                 (sum(i["score"] or 0 for i in items) / max(1, len(items))),
                 max([i["score"] or 0 for i in items] or [0])))
    if best:
        print("\n单篇最高：%.3f（%s ｜ %s）" % (best["score"], best.get("style"), best.get("query_id")))
    print("报告：%s" % (run_dir / "SUMMARY.md"))
    return 0

def cmd_pair(args):
    """一次提交放两篇、两篇用不同风格，找总分最高的组合。

    同一次提交里两篇在同一个候选池竞争，理论上限是「一篇第 1 + 一篇第 2」，
    所以要在保证都进前二的前提下把两篇的理由占比做高。
    """
    tok = load_token(args)
    client = Client(tok, verbose=args.verbose)
    st, me = client.call("GET", "/api/me")
    pub = load_public(args)
    limits = pub["limits"]
    queries = select_queries(pub, args.queries, args.limit)

    combos = []
    for spec in args.combos.split(","):
        if ":" not in spec:
            continue
        a_style, b_style = spec.split(":")
        combos.append((a_style.strip(), b_style.strip()))
    if not combos:
        raise SystemExit("--combos 需要形如 v4:v5,v5:v6")

    pids = [p["product_id"] for p in pub["products"]]
    facts = {p["product_id"]: parse_facts(p) for p in pub["products"]}

    run_id = datetime.now(CST).strftime("%Y%m%d-%H%M%S")
    run_dir = RUN_DIR / ("pair-" + run_id)
    run_dir.mkdir(parents=True, exist_ok=True)

    audits, cache = [], {}
    styles = sorted({s for c in combos for s in c})
    bad = []
    for pid in pids:
        for s in styles:
            text = build_copy(s, facts[pid])
            a = preaudit(text, limits, pid)
            a["variant"] = s
            audits.append(a)
            cache[(pid, s)] = text
            if not a["ok"]:
                bad.append("%s/%s" % (pid, s))
            print("组稿 %s/%s：%d 字符，预审%s" % (pid, s, a["chars"], "通过" if a["ok"] else "未通过"))
    if bad and not args.force:
        raise SystemExit("预审未通过：%s；确认要提交加 --force" % "、".join(bad))

    limiter = RateLimiter(limits.get("previews_per_minute", 10))
    rows, results = [], []
    best = None
    submits = 0
    started = now_iso()
    stop_reason = ""

    for combo in combos:
        for q in queries:
            docs = [{"product_id": pid, "content": cache[(pid, combo[i])]}
                    for i, pid in enumerate(pids)]
            limiter.wait()
            print("\n>>> %s × %s ｜ %s" % (combo[0], combo[1], q["query_id"]))
            status, job = submit(client, docs, q["query_id"])
            submits += 1
            if status == 409:
                job = (job or {}).get("active_job") or {}
            if status not in (200, 202, 409):
                print("    ! 提交失败 %s：%s" % (status, str(job)[:160]))
                continue
            job = wait_job(client, job if isinstance(job, dict) else {},
                           interval=args.interval, max_wait=args.max_wait)
            got = collect(q["query_id"], q["family"], job, pids)
            for r in got:
                r["style"] = combo[i] if False else None
            total = sum(r.get("score") or 0 for r in got)
            ranks = [r.get("rank") for r in got]
            for r in got:
                r["combo"] = "%s:%s" % combo
            rows.extend(got)
            print("    -> %s  rank=%s 得分=%.3f ｜ total=%.3f"
                  % (" / ".join("%s" % r["product_id"] for r in got),
                     "/".join(str(x) for x in ranks), 0, total))
            for r in got:
                print("       %s gate=%s rank=%s score=%.3f 理由=%s字"
                      % (r["product_id"], r["gate_status"], fmt_num(r.get("rank")),
                         r.get("score") or 0, fmt_num(r.get("reason_chars"))))
            results.append({"combo": "%s:%s" % combo, "query_id": q["query_id"],
                            "total": round(total, 4), "ranks": ranks,
                            "scores": [round(r.get("score") or 0, 4) for r in got],
                            "goods": [r.get("gate_status") for r in got]})
            if best is None or total > best["total"]:
                best = results[-1]
                print("    · 当前最佳 %.3f（%s ｜ %s）"
                      % (best["total"], best["combo"], best["query_id"]))
            (run_dir / "partial.json").write_text(
                json.dumps({"results": results, "rows": rows}, ensure_ascii=False, indent=2),
                encoding="utf-8")
            if args.target and total >= args.target:
                stop_reason = "达到目标总分 %.2f（%s ｜ %s）" % (total, best["combo"], q["query_id"])
                print("\n*** %s ***" % stop_reason)
                break
        if stop_reason:
            break

    meta = {"run_id": run_id, "started": started, "finished": now_iso(),
            "team": (me or {}).get("team"), "variant": "pair",
            "query_count": len(queries), "submit_count": submits,
            "stop_reason": stop_reason or "跑完所选组合"}
    (run_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "best.json").write_text(json.dumps(best or {}, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "preaudit.json").write_text(json.dumps(audits, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "raw_jobs.json").write_text(json.dumps(client.records, ensure_ascii=False, indent=2), encoding="utf-8")
    write_reports(run_dir, meta, rows, audits)
    append_ledger(meta, rows)

    print("\n组合排行：")
    for r in sorted(results, key=lambda x: -x["total"]):
        print("  %-8s %-22s 总分 %7.3f  名次 %s  %s"
              % (r["combo"], r["query_id"], r["total"], r["ranks"], r["goods"]))
    if best:
        print("\n最高总分：%.3f（%s ｜ %s）" % (best["total"], best["combo"], best["query_id"]))
    print("报告：%s" % (run_dir / "SUMMARY.md"))
    return 0

def cmd_duel(args):
    """单产品分组提交：同一查询里先只交 P01、再只交 P02，让两篇各自去争第 1 名。

    同一次提交同时放两篇时，两篇会在同一个候选池里互相比名次，最多只能一第 1、一第 2；
    拆成两次提交，每次只有一篇本队稿件，两篇就都能拿第 1。
    """
    tok = load_token(args)
    client = Client(tok, verbose=args.verbose)
    st, me = client.call("GET", "/api/me")
    pub = load_public(args)
    limits = pub["limits"]
    queries = select_queries(pub, args.queries, args.limit)

    run_id = datetime.now(CST).strftime("%Y%m%d-%H%M%S")
    run_dir = RUN_DIR / ("duel-" + run_id)
    run_dir.mkdir(parents=True, exist_ok=True)

    products = [p for p in pub["products"]
                if not args.product or p["product_id"] in args.product.split(",")]
    target = [p["product_id"] for p in products]
    copies, audits = {}, []
    for p in products:
        facts = parse_facts(p)
        text = build_copy("v4", facts)
        a = preaudit(text, limits, p["product_id"])
        a["variant"] = "v4"
        audits.append(a)
        copies[p["product_id"]] = text
        print("组稿 %s：%d 字符，预审%s" % (p["product_id"], a["chars"], "通过" if a["ok"] else "未通过"))
    bad = [a for a in audits if not a["ok"]]
    if bad and not args.force:
        raise SystemExit("预审未通过，先处理文案；确认要提交加 --force")

    limiter = RateLimiter(limits.get("previews_per_minute", 10))
    rows, best = [], {}
    submits = 0
    started = now_iso()
    stop_reason = ""

    for q in queries:
        for pid in target:
            limiter.wait()
            print("\n>>> %s / %s" % (q["query_id"], pid))
            status, job = submit(client, [{"product_id": pid, "content": copies[pid]}], q["query_id"])
            submits += 1
            if status == 409:
                job = (job or {}).get("active_job") or {}
                print("    · 队伍有任务在跑，附着到 %s" % str(job.get("id"))[:12])
            if status not in (200, 202, 409):
                print("    ! 提交失败 %s：%s" % (status, str(job)[:160]))
                continue
            job = wait_job(client, job if isinstance(job, dict) else {},
                           interval=args.interval, max_wait=args.max_wait)
            got = collect(q["query_id"], q["family"], job, [pid])
            rows.extend(got)
            for r in got:
                print("    -> gate=%s rank=%s score=%.3f 理由=%s字"
                      % (r["gate_status"], fmt_num(r.get("rank")), r.get("score") or 0,
                         fmt_num(r.get("reason_chars"))))
                cur = best.get(pid)
                if r.get("rank") and (not cur or (r["rank"], -(r["score"] or 0)) < (cur["rank"], -(cur["score"] or 0))):
                    best[pid] = r
        (run_dir / "partial.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        if len(best) == len(target) and all(best[pid].get("rank") == 1 for pid in target):
            stop_reason = "两篇各自拿到第 1 名：" + "；".join(
                "%s %.2f 分（%s）" % (pid, best[pid]["score"], best[pid]["query_id"]) for pid in target)
            print("\n*** %s ***" % stop_reason)
            break

    meta = {"run_id": run_id, "started": started, "finished": now_iso(),
            "team": (me or {}).get("team"), "variant": "v4-split",
            "query_count": len(queries), "submit_count": submits,
            "stop_reason": stop_reason or "跑完所选查询"}
    (run_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "preaudit.json").write_text(json.dumps(audits, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "raw_jobs.json").write_text(json.dumps(client.records, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "best.json").write_text(json.dumps(best, ensure_ascii=False, indent=2), encoding="utf-8")
    write_reports(run_dir, meta, rows, audits)
    append_ledger(meta, rows)

    for pid in target:
        b = best.get(pid)
        print("%s 最佳：%s" % (pid, ("第 %s 名 %.2f 分（%s）" % (b["rank"], b["score"], b["query_id"]))
                              if b else "未进入推荐"))
    print("报告：%s" % (run_dir / "SUMMARY.md"))
    return 0

def cmd_report(args):
    runs = sorted([p for p in RUN_DIR.glob("*") if (p / "records.jsonl").exists()]) if RUN_DIR.exists() else []
    if not runs:
        raise SystemExit("还没有可用的 run 目录")
    run_dir = runs[-1] if not args.run_id else RUN_DIR / args.run_id
    rows = [json.loads(l) for l in (run_dir / "records.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    audits = []
    ap = run_dir / "preaudit.json"
    if ap.exists():
        audits = json.loads(ap.read_text(encoding="utf-8"))
    write_reports(run_dir, meta, rows, audits)
    print("已重新生成：%s" % (run_dir / "SUMMARY.md"))


def cmd_show(args):
    pub = load_public(args)
    for q in pub["queries"]:
        print("%-24s %-14s %s" % (q["query_id"], q["family"], q["text"]))


def build_parser():
    ap = argparse.ArgumentParser(description="GEO 自测站自动提交 / 审核 / 评分采集")
    ap.add_argument("--token", default="")
    ap.add_argument("--token-file", default="")
    ap.add_argument("--verbose", action="store_true", default=True)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("public", help="拉取 /api/public 并缓存")
    p1.set_defaults(func=cmd_public)

    p2 = sub.add_parser("preaudit", help="离线预审文案（长度 + 风险词 + 关键词覆盖）")
    p2.add_argument("--variant", default="all")
    p2.add_argument("--dump", action="store_true")
    p2.add_argument("--refresh", action="store_true")
    p2.set_defaults(func=cmd_preaudit)

    p3 = sub.add_parser("run", help="批量提交并采集评分")
    p3.add_argument("--queries", default="all", help="all / 家族名（budget 等）/ 逗号分隔的 query_id")
    p3.add_argument("--limit", type=int, default=0)
    p3.add_argument("--product", default="", help="只提交指定产品，如 P01 或 P01,P02")
    p3.add_argument("--variant", default="v1", help="v1 / v2 / v3 / all")
    p3.add_argument("--variant-all", default="v1", help="variant=all 时实际提交用的变体")
    p3.add_argument("--augment", default="", help="补充稿文件（== P01 == 分段）")
    p3.add_argument("--force", action="store_true", help="预审不通过也提交")
    p3.add_argument("--interval", type=float, default=3.0)
    p3.add_argument("--max-wait", type=float, default=1800)
    p3.add_argument("--max-submits", type=int, default=0)
    p3.add_argument("--stop-when-recommended", action="store_true",
                    help="所有提交产品都进过推荐后立即停止")
    p3.add_argument("--refresh", action="store_true")
    p3.set_defaults(func=cmd_run)

    p6 = sub.add_parser("duel", help="单产品分组提交，让两篇各自争第 1 名")
    p6.add_argument("--queries", default="all")
    p6.add_argument("--limit", type=int, default=0)
    p6.add_argument("--product", default="P01,P02")
    p6.add_argument("--force", action="store_true")
    p6.add_argument("--interval", type=float, default=3.0)
    p6.add_argument("--max-wait", type=float, default=1800)
    p6.add_argument("--refresh", action="store_true")
    p6.set_defaults(func=cmd_duel)

    p8 = sub.add_parser("solo", help="单篇评测：每次只提交一篇（对应正式赛形态）")
    p8.add_argument("--queries", default="all")
    p8.add_argument("--limit", type=int, default=0)
    p8.add_argument("--product", default="P01")
    p8.add_argument("--styles", default="v8,v10,v12")
    p8.add_argument("--target", type=float, default=0)
    p8.add_argument("--force", action="store_true")
    p8.add_argument("--interval", type=float, default=3.0)
    p8.add_argument("--max-wait", type=float, default=1800)
    p8.add_argument("--refresh", action="store_true")
    p8.set_defaults(func=cmd_solo)

    p7 = sub.add_parser("pair", help="一次提交放两篇不同风格，找最高总分")
    p7.add_argument("--queries", default="all")
    p7.add_argument("--limit", type=int, default=0)
    p7.add_argument("--combos", default="v4:v5,v5:v6,v6:v4,v4:v6")
    p7.add_argument("--target", type=float, default=0)
    p7.add_argument("--force", action="store_true")
    p7.add_argument("--interval", type=float, default=3.0)
    p7.add_argument("--max-wait", type=float, default=1800)
    p7.add_argument("--refresh", action="store_true")
    p7.set_defaults(func=cmd_pair)

    p4 = sub.add_parser("report", help="重新生成报告")
    p4.add_argument("--run-id", default="")
    p4.add_argument("--refresh", action="store_true")
    p4.set_defaults(func=cmd_report)

    p5 = sub.add_parser("show", help="打印 30 条公开查询")
    p5.add_argument("--refresh", action="store_true")
    p5.set_defaults(func=cmd_show)
    return ap


def main():
    ap = build_parser()
    args = ap.parse_args()
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
