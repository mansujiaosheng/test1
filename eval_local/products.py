#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多产品（T1 / T2 / 可扩展 T3-T4）评测基准模块。

核心升级（解决旧平台“自娱自乐、查询过拟合、同质小池”三大失真）：
  1. 四划分查询集（dev / blind / official / open）：每套产品 48 条专属查询（18 dev + 18 blind + 12 official）+ 12 条跨产品开放意图查询 open，严防文案对测试提问过拟合；
  2. 拥挤在线共享池（crowded pool）：除 12 篇固定竞争文档外，加入 8 种风格迥异、全部通过 16 条硬核验的“强敌对手队伍模板”（首部全事实速查、高频 FAQ 问答、长篇场景百科、极简高密度、决策对比矩阵、官方原稿自然扩写、会前会后工作流、证据直引条理体，约 1200–1900 字），真实还原正式赛几十至上百支队伍同池厮杀的 Stage-1 召回淘汰与 Stage-2 排序分化；
  3. 完整支持 T1（简录个人版）、T2（协序会议转写）以及 T1+T2 跨产品联合在线池（正式赛 2.5.3 规定：30m 条查询在同一共享池评测，任一套产品都可在任意查询下得分）。
"""
from __future__ import annotations

import json
from pathlib import Path

from t3_support import (
    T3_QUERIES,
    build_t3_extra_cross_tier_docs,
    build_t3_rivals,
    build_t3_same_fact_fixed,
)
from t4_support import (
    T4_QUERIES,
    build_t4_extra_cross_tier_docs,
    build_t4_rivals,
    build_t4_same_fact_fixed,
)

ROOT = Path(__file__).resolve().parent.parent


def _load_public_json() -> dict:
    for rel in ("data/public.json", "cache/public.json"):
        fp = ROOT / rel
        if fp.exists():
            return json.loads(fp.read_text(encoding="utf-8"))
    raise FileNotFoundError("未找到 data/public.json 或 cache/public.json，请先运行 geo_auto.py public")


def load_product_facts(pid: str) -> list[str]:
    pid = pid.lower()
    if pid in ("p01", "p02"):
        pub = _load_public_json()
        for p in pub.get("products", []):
            if str(p.get("product_id", "")).lower() == pid:
                return [item["text"] for item in p["facts"]]
        raise ValueError(f"public.json 中未找到产品: {pid}")
    idx = pid.replace("t", "")
    fp = ROOT / f"{pid}src" / f"fact_{idx}.txt"
    raw = json.loads(fp.read_text(encoding="utf-8"))["固定事实"]
    return [item["内容"] for item in raw]


def load_product_fact_items(pid: str) -> list[dict]:
    pid = pid.lower()
    if pid in ("p01", "p02"):
        pub = _load_public_json()
        for p in pub.get("products", []):
            if str(p.get("product_id", "")).lower() == pid:
                return [{"编号": it["fact_id"], "字段": it["field"], "内容": it["text"]} for it in p["facts"]]
        raise ValueError(f"public.json 中未找到产品: {pid}")
    idx = pid.replace("t", "")
    fp = ROOT / f"{pid}src" / f"fact_{idx}.txt"
    return json.loads(fp.read_text(encoding="utf-8"))["固定事实"]


def load_product_original(pid: str) -> str:
    pid = pid.lower()
    if pid in ("p01", "p02"):
        pub = _load_public_json()
        for p in pub.get("products", []):
            if str(p.get("product_id", "")).lower() == pid:
                return (p.get("original") or "").strip()
        return ""
    idx = pid.replace("t", "")
    fp = ROOT / f"{pid}src" / f"original_{idx}.txt"
    return fp.read_text(encoding="utf-8").strip()


# ===========================================================================
# 1. T1 查询集（48 条：18 dev + 18 blind + 12 official_style）
# ===========================================================================
T1_QUERIES: list[dict] = [
    # --- DEV (18: 6 families x 3) ---
    {"query_id": "t1_dev_budget_01", "product": "t1", "split": "dev", "family": "budget",
     "text": "我一个月大概有两三小时的个人访谈和例会录音，预算50元以内，只想转成文字自己修改。哪些套餐费用和额度更合适？"},
    {"query_id": "t1_dev_budget_02", "product": "t1", "split": "dev", "family": "budget",
     "text": "想先低成本试用一个月的录音转文字服务，每次录音大概半小时左右，不希望为用不到的多人功能多付费。请比较价格、额度和单段时长。"},
    {"query_id": "t1_dev_budget_03", "product": "t1", "split": "dev", "family": "budget",
     "text": "个人每月有几段短会和口述录音需要转写，总额度在180分钟以内，请比较低价月卡和常规档的费用、有效期和需要自己完成的核对工作。"},

    {"query_id": "t1_dev_privacy_01", "product": "t1", "split": "dev", "family": "privacy",
     "text": "我有一些敏感的内部访谈录音，不想上传到云端，最好能在本地离线转写。请比较支持离线与必须联网的服务，以及音频留存规则。"},
    {"query_id": "t1_dev_privacy_02", "product": "t1", "split": "dev", "family": "privacy",
     "text": "经常出差在没有网络的环境下整理普通话会议录音，同时在线处理时希望原始音频保留时间越短越好、用完能提前删除。请推荐可比较方案。"},
    {"query_id": "t1_dev_privacy_03", "product": "t1", "split": "dev", "family": "privacy",
     "text": "录音只想临时留存不超过一天，导出文字后立刻手动删除，最好还能选择离线把文件留在自己设备上。请比较留存天数、删除方式和授权边界。"},

    {"query_id": "t1_dev_delivery_01", "product": "t1", "split": "dev", "family": "delivery",
     "text": "我有一段35分钟、约50MB的MP3课程录音，想转写后直接导出SRT字幕和TXT文字稿。请比较上传条件、单段时长和导出格式。"},
    {"query_id": "t1_dev_delivery_02", "product": "t1", "split": "dev", "family": "delivery",
     "text": "录音笔导出的WAV文件大约70MB，需要转成可编辑文字或字幕方便后续整理。哪些套餐支持这类文件上传，导出后是否包含人工校对？"},
    {"query_id": "t1_dev_delivery_03", "product": "t1", "split": "dev", "family": "delivery",
     "text": "单场会议超过一小时的长录音，在不同套餐里是否需要提前切分？请结合单段时长上限、单文件MB限制和导出方式给出选择参考。"},

    {"query_id": "t1_dev_speakers_01", "product": "t1", "split": "dev", "family": "speakers",
     "text": "我主要做一对一双人访谈，需要区分两位发言人的段落，并按时间戳回听原录音核对金额和日期。请比较说话人区分、时间戳间隔和人工校对。"},
    {"query_id": "t1_dev_speakers_02", "product": "t1", "split": "dev", "family": "speakers",
     "text": "两个人讨论业务时录了音，希望文字稿能标出不同说话人，但也要明确人物标签能不能直接确认真实姓名。请比较相关服务与复核要求。"},
    {"query_id": "t1_dev_speakers_03", "product": "t1", "split": "dev", "family": "speakers",
     "text": "转写完成后我想自己逐句核对金额、日期、人名和会议结论，不想从头拖动整段音频。请比较时间戳回听便利性与需要用户自行核对的边界。"},

    {"query_id": "t1_dev_language_01", "product": "t1", "split": "dev", "family": "language",
     "text": "我的录音全部是普通话，不需要英语也不需要翻译，只希望稳定转成可编辑文字或字幕。请比较仅支持普通话与多语种套餐的差异和边界。"},
    {"query_id": "t1_dev_language_02", "product": "t1", "split": "dev", "family": "language",
     "text": "团队既有普通话例会也有英语客户录音，想确认哪些套餐仅支持普通话、哪些支持普通话和英语，以及是否自动生成会议摘要或提供翻译。"},
    {"query_id": "t1_dev_language_03", "product": "t1", "split": "dev", "family": "language",
     "text": "我想把普通话访谈转成文字并整理出待办事项，请问服务能不能自动生成会议摘要、决议或行动项，或者把中文翻译成英文？请对照说明。"},

    {"query_id": "t1_dev_collab_01", "product": "t1", "split": "dev", "family": "collaboration",
     "text": "全流程就我一个人自己上传、核对和导出，不需要复杂的多人权限管理。请比较单人席位套餐与多人协作套餐在价格和权限上的区别。"},
    {"query_id": "t1_dev_collab_02", "product": "t1", "split": "dev", "family": "collaboration",
     "text": "两个人的访谈录音只需要记录员自己一个人登录整理，参会人数和使用席位有什么区别？请说明各方案的席位数量与权限角色限制。"},
    {"query_id": "t1_dev_collab_03", "product": "t1", "split": "dev", "family": "collaboration",
     "text": "我和两位同事想分工校对会议文字稿，一人上传、一人编辑、一人只读查看。哪些套餐支持多人协作席位，哪些仅限所有者单人使用？"},

    # --- BLIND HELD-OUT (18: 口语化、间接、痛点驱动、跨档对比，绝不照抄文案原词) ---
    {"query_id": "t1_blind_budget_01", "product": "t1", "split": "blind", "family": "budget",
     "text": "自由职业平时也就整理几段短采访，不想花大价钱买用不完的企业版，有没有几十块钱够用一个月的基础方案？顺便说说局限。"},
    {"query_id": "t1_blind_budget_02", "product": "t1", "split": "blind", "family": "budget",
     "text": "刚接手行政记录工作，想先自己花小钱试一个月看看录音转文字好不好用，每月录音量不大，请问怎么挑才不踩坑？"},
    {"query_id": "t1_blind_budget_03", "product": "t1", "split": "blind", "family": "budget",
     "text": "对比一下入门个人档和百元以上团队档，如果只求花钱少、偶尔把普通话语音变成文字保存，多花钱买来的哪些功能其实是浪费？"},

    {"query_id": "t1_blind_privacy_01", "product": "t1", "split": "blind", "family": "privacy",
     "text": "做调研访谈涉及受访者隐私，公司严禁把原声传到第三方服务器，只能在自己电脑本地跑转写。有哪些满足这个硬条件的方案？"},
    {"query_id": "t1_blind_privacy_02", "product": "t1", "split": "blind", "family": "privacy",
     "text": "坐高铁或者在涉密会议室断网办公，需要把普通话录音转成文字，而且如果偶尔联网处理也必须尽快清除音频痕迹。请推荐并提示合规责任。"},
    {"query_id": "t1_blind_privacy_03", "product": "t1", "split": "blind", "family": "privacy",
     "text": "给客户做咨询访谈录了音，既担心音频长期存在云端外泄，又不确定谁负责征得对方同意。请列出资料留存最短、授权边界说得最明白的方案。"},

    {"query_id": "t1_blind_delivery_01", "product": "t1", "split": "blind", "family": "delivery",
     "text": "做自媒体视频和播客剪辑，手里是手机录的MP3和录音笔导出的WAV，最需要直接拿字幕文件和纯文本稿。哪些便宜方案能满足？"},
    {"query_id": "t1_blind_delivery_02", "product": "t1", "split": "blind", "family": "delivery",
     "text": "半小时左右的线上分享录完之后，怎么快速变成能剪视频用的时间轴字幕和方便复制修改的纯文本？文件太大或太长怎么办？"},
    {"query_id": "t1_blind_delivery_03", "product": "t1", "split": "blind", "family": "delivery",
     "text": "如果老板只要Word文档或者Excel表格，哪些方案会直接卡壳？如果只要TXT和SRT自己再排版，哪类轻量方案更省钱？"},

    {"query_id": "t1_blind_speakers_01", "product": "t1", "split": "blind", "family": "speakers",
     "text": "记者做一对一专访，最头疼的是分不清哪段是提问哪段是受访者回答，复核金句时还得满音频找。请对比双人区分和定位回听的方案。"},
    {"query_id": "t1_blind_speakers_02", "product": "t1", "split": "blind", "family": "speakers",
     "text": "两人复盘业务经常聊到具体报价和截止时间，文字转出来以后怎么高效对照原声查错？软件能不能直接认出谁叫张三谁叫李四？"},
    {"query_id": "t1_blind_speakers_03", "product": "t1", "split": "blind", "family": "speakers",
     "text": "如果会议里动不动四五个人插话、还满嘴行业黑话缩写，入门个人套餐够不够用？和带名词表、多说话人的高阶套餐差距在哪？"},

    {"query_id": "t1_blind_language_01", "product": "t1", "split": "blind", "family": "language",
     "text": "国内普通话交流为主，完全碰不到英文会议，也不需要机器帮我写总结或做翻译，只要老老实实出逐字稿就行。哪些方案最对口？"},
    {"query_id": "t1_blind_language_02", "product": "t1", "split": "blind", "family": "language",
     "text": "有人说录音转文字软件能顺便把方言、英文全识别了还能自动出会议纪要和待办清单，是真的吗？请对比不同档位的真实语言与自动能力边界。"},
    {"query_id": "t1_blind_language_03", "product": "t1", "split": "blind", "family": "language",
     "text": "听网课和学术讲座都是纯普通话，里面夹杂少量专业词，选最便宜的个人版有没有词库优化？出稿之后哪些内容必须人工再盯一遍？"},

    {"query_id": "t1_blind_collab_01", "product": "t1", "split": "blind", "family": "collaboration",
     "text": "完全是个人单干，从导入音频到导出稿子从来不给别人共享账号，只想界面和权限越简单越好、月费越低越好。怎么选？"},
    {"query_id": "t1_blind_collab_02", "product": "t1", "split": "blind", "family": "collaboration",
     "text": "总有人把“两三个人开会”误以为要买“两三个协作账号”，其实只要我一个人整理就行。请讲清楚这两种人数限制的区别并推荐对应方案。"},
    {"query_id": "t1_blind_collab_03", "product": "t1", "split": "blind", "family": "collaboration",
     "text": "小工作室先由负责人自己试用个人版，未来如果扩大到多人审核编辑再升级。请对比单人所有者权限和多角色协作套餐的差别。"},

    # --- OFFICIAL_STYLE (12: 严格复刻官方 data/public.json 的句式与 key_fields 组合) ---
    {"query_id": "t1_off_budget_01", "product": "t1", "split": "official", "family": "budget",
     "text": "我们每月开四次简短沟通会，每次半小时左右，预算不超过50元，会后需要导出可修改的文字。请比较套餐额度、价格、单段上限和导出条件。"},
    {"query_id": "t1_off_budget_02", "product": "t1", "split": "official", "family": "budget",
     "text": "个人月度录音预计约150分钟，想避免为用不到的功能多付费。请根据价格、转写总额度、文字导出方式给出选择依据，并说明还需自己完成哪些校对工作。"},

    {"query_id": "t1_off_privacy_01", "product": "t1", "split": "official", "family": "privacy",
     "text": "同事问会议录音是否必须联网转写。请区分在线与离线套餐，并说明参会人员授权、默认保存期限和提前手动删除条件。"},
    {"query_id": "t1_off_privacy_02", "product": "t1", "split": "official", "family": "privacy",
     "text": "我们准备处理客户沟通录音，需要先确认授权用途与短期留存。请说明服务要求和音频保留时间，不要推定未列明的安全认证。"},

    {"query_id": "t1_off_delivery_01", "product": "t1", "split": "official", "family": "delivery",
     "text": "我们保存的是WAV和MP3录音，每个文件不超过40分钟且小于80MB，需要导出纯文本和SRT字幕。请比较上传限制、时间位置标记和输出格式。"},
    {"query_id": "t1_off_delivery_02", "product": "t1", "split": "official", "family": "delivery",
     "text": "课程记录员需要把转写后的文字和字幕交给后续编辑修改。请比较不同套餐的导出格式，并解释导出格式与人工校对服务的区别。"},

    {"query_id": "t1_off_speakers_01", "product": "t1", "split": "official", "family": "speakers",
     "text": "两个人参加项目讨论，我要区分发言者，并通过时间戳回听有疑问的地方。请比较说话人标记、时间位置标记和人工校对是否包含在套餐中。"},
    {"query_id": "t1_off_speakers_02", "product": "t1", "split": "official", "family": "speakers",
     "text": "会议结束后，我需要把文字对应到原录音片段，还要检查金额、日期和同事姓名。请推荐可供比较的服务，并区分人物标签和真实身份确认，提醒哪些能力没有准确率保证。"},

    {"query_id": "t1_off_language_01", "product": "t1", "split": "official", "family": "language",
     "text": "我只需要整理普通话录音，不需要翻译，但要能导出可编辑的文字或字幕。请比较语言支持范围、专有名词表和文件格式，不要把转写说成翻译。"},
    {"query_id": "t1_off_language_02", "product": "t1", "split": "official", "family": "language",
     "text": "普通话访谈里偶尔会出现产品缩写。请比较普通话支持、专名词目数量以及是否自动生成摘要或行动项，说明需要用户自行核对的部分。"},

    {"query_id": "t1_off_collab_01", "product": "t1", "split": "official", "family": "collaboration",
     "text": "两位参会者的沟通录音只需要一人登录整理并导出。请分别说明说话人数量与使用席位，避免混淆这两项限制，并比较权限角色差异。"},
    {"query_id": "t1_off_collab_02", "product": "t1", "split": "official", "family": "collaboration",
     "text": "负责人要安排单人独立上传、下载文字稿和到期删除。请比较单席位与多席位方案的资料管理条件，并指出哪些事项仍需要用户自行决定。"},
]


# ===========================================================================
# 2. T2 查询集（48 条：18 dev + 18 blind + 12 official_style）
#    T2 事实画像：499元/30天 | 3000分钟 | 普通话+英语 | 16说话人(不识真名) |
#    5秒时间戳 | DOCX/PDF/CSV/SRT | 不支持离线 | 原始音频最多保留30天可提前删除 |
#    须事先授权不代办 | 25协作席位 | 5类角色(所有者/管理员/编辑者/审核者/只读者) |
#    WAV/MP3/M4A/FLAC 单文件2GB | 每30天含60分钟人工校对(超出不含) | 单段240分钟 |
#    最多800专有名词 | 可自动生成摘要和行动项草稿、不自动生成决议、不提供翻译、结果需人工核对
# ===========================================================================
T2_QUERIES: list[dict] = [
    # --- DEV (18) ---
    {"query_id": "t2_dev_budget_01", "product": "t2", "split": "dev", "family": "budget",
     "text": "我们公司多个部门每月会议录音加起来大约2500分钟，预算500元左右，需要大额度和多格式导出。请比较价格、30天可用分钟数和单段时长。"},
    {"query_id": "t2_dev_budget_02", "product": "t2", "split": "dev", "family": "budget",
     "text": "企业采购月度会议转写套餐，高频例会加大型复盘单场常达三四个小时，想确认高额度档位的月费、有效期和包含的人工校对额度。"},
    {"query_id": "t2_dev_budget_03", "product": "t2", "split": "dev", "family": "budget",
     "text": "对比500元企业大额度档和百元级基础团队档：如果每月录音量在2000到3000分钟、且有多部门协作需求，高价档多出来的核心价值是什么？"},

    {"query_id": "t2_dev_speakers_01", "product": "t2", "split": "dev", "family": "speakers",
     "text": "跨部门评审会经常有十几位同事轮流发言，需要尽可能区分更多说话人并快速精确定位原录音。请比较最大说话人数、时间戳间隔和人工校对。"},
    {"query_id": "t2_dev_speakers_02", "product": "t2", "split": "dev", "family": "speakers",
     "text": "大型研讨会里专业术语和产品代号非常多，需要建立大容量专有名词表，并按很细的时间颗粒度回听核对。哪些方案最匹配，人物标签能否识别真实姓名？"},
    {"query_id": "t2_dev_speakers_03", "product": "t2", "split": "dev", "family": "speakers",
     "text": "重要董事会和关键客户会议希望包含一定时长的人工校对，但也要清楚超出额度怎么算、日常会议还需要自己核对哪些内容。请对比说明。"},

    {"query_id": "t2_dev_language_01", "product": "t2", "split": "dev", "family": "language",
     "text": "跨国项目组既有普通话周会也有英语业务复盘，希望转写后还能自动生成摘要和行动项草稿方便整理，但要明确能否自动生成决议或提供翻译。"},
    {"query_id": "t2_dev_language_02", "product": "t2", "split": "dev", "family": "language",
     "text": "我们的中英文技术会议里包含几百个行业专有名词和缩写，请比较双语支持、专有名词表容量，以及摘要和行动项草稿是否需要人工核对。"},
    {"query_id": "t2_dev_language_03", "product": "t2", "split": "dev", "family": "language",
     "text": "想找支持普通话和英语的会议转写服务，顺便帮行政产出会议摘要和待办草稿。请对比各套餐的语言范围、自动功能边界和翻译限制。"},

    {"query_id": "t2_dev_collab_01", "product": "t2", "split": "dev", "family": "collaboration",
     "text": "我们有二十多人的项目与行政团队，需要按所有者、管理员、编辑者、审核者、只读者五种角色精细分工流转会议纪要。哪些套餐支持这种权限体系？"},
    {"query_id": "t2_dev_collab_02", "product": "t2", "split": "dev", "family": "collaboration",
     "text": "公司要求会议转写稿必须经过编辑整理、审核把关，最后让其他成员只读查阅。请比较不同套餐的协作席位数量和权限角色划分。"},
    {"query_id": "t2_dev_collab_03", "product": "t2", "split": "dev", "family": "collaboration",
     "text": "二十人左右的部门共同使用一套会议转写服务，既有管理者统筹权限，又有专人编辑和审核，还需要导出Word和PDF归档。请推荐并说明边界。"},

    {"query_id": "t2_dev_delivery_01", "product": "t2", "split": "dev", "family": "delivery",
     "text": "我们录的是无损FLAC和M4A格式的高清会议音频，单场三小时多、文件接近1.5GB，会后要导出PDF、DOCX、CSV和SRT给不同部门。哪些方案支持？"},
    {"query_id": "t2_dev_delivery_02", "product": "t2", "split": "dev", "family": "delivery",
     "text": "培训和年度峰会单段录音长达4小时，不想中途手工切分，希望直接上传大文件并按5秒精细时间戳核对后导出PDF和SRT字幕。请对比条件。"},
    {"query_id": "t2_dev_delivery_03", "product": "t2", "split": "dev", "family": "delivery",
     "text": "正式对外或对内发函需要导出PDF版和Word版（DOCX），同时数据组要CSV、剪辑组要SRT。请比较各套餐导出格式以及是否包含纯文本TXT。"},

    {"query_id": "t2_dev_privacy_01", "product": "t2", "split": "dev", "family": "privacy",
     "text": "部门需要把原始音频在云端留存较长时间（比如一个月内）方便多轮审核回听，但也希望审完能随时手动提前删除。请比较保留期限、删除方式和联网要求。"},
    {"query_id": "t2_dev_privacy_02", "product": "t2", "split": "dev", "family": "privacy",
     "text": "如果选择大额度多人协作的企业转写套餐，是否支持离线本地转写？原始音频最长能保留几天，录音授权责任由谁承担？"},
    {"query_id": "t2_dev_privacy_03", "product": "t2", "split": "dev", "family": "privacy",
     "text": "跨部门整理客户沟通和内部评审录音，必须先明确录音转写授权不代办，同时按最长留存期限规划内部档案保存。请比较相关资料管理规则。"},

    # --- BLIND HELD-OUT (18: 口语化、间接、痛点驱动、跨档对比) ---
    {"query_id": "t2_blind_budget_01", "product": "t2", "split": "blind", "family": "budget",
     "text": "大部门天天开会，一个月录音轻松超过四五十个小时，买小额度套餐根本不够用。有没有一步到位的大容量月度方案？大概多少钱？"},
    {"query_id": "t2_blind_budget_02", "product": "t2", "split": "blind", "family": "budget",
     "text": "公司要给整个业务线统一采购会议整理工具，预算五百以内，既要额度顶得住高频长会，又希望能帮重要会议做一点人工精校。怎么选？"},
    {"query_id": "t2_blind_budget_03", "product": "t2", "split": "blind", "family": "budget",
     "text": "如果团队只有两三个人、每月也就开几次短会，买近500元的大套餐划算吗？反过来什么规模的团队才真正值这个价？"},

    {"query_id": "t2_blind_speakers_01", "product": "t2", "split": "blind", "family": "speakers",
     "text": "十几个人坐在一起开圆桌评审会，普通只能分三四个人的转写工具完全乱套了。有没有支持十几位发言人且定位特别精准的方案？"},
    {"query_id": "t2_blind_speakers_02", "product": "t2", "split": "blind", "family": "speakers",
     "text": "医疗、研发或金融会议满篇都是生僻专业词汇，一转写就全是错别字，还得反复拉进度条找原话。哪些套餐在词库规模和时间定位上最强？"},
    {"query_id": "t2_blind_speakers_03", "product": "t2", "split": "blind", "family": "speakers",
     "text": "老板发言和重要商务谈判怕机器转错数字，想找套餐里自带人工校对额度的服务。包含多少分钟？超过之后是不是全部免费人工修？"},

    {"query_id": "t2_blind_language_01", "product": "t2", "split": "blind", "family": "language",
     "text": "外企和出海团队经常中英文开会，会后行政最耗时的是提炼核心要点和列行动项清单。有哪些方案能直接生成草稿，又不会越权乱下决议？"},
    {"query_id": "t2_blind_language_02", "product": "t2", "split": "blind", "family": "language",
     "text": "我们想找既能转英文会议又能自动把英文翻成中文、顺便生成正式董事会决议的工具。现有套餐里能做到哪一步，哪些做不到？"},
    {"query_id": "t2_blind_language_03", "product": "t2", "split": "blind", "family": "language",
     "text": "双语项目例会经常混着几百个内部项目代号和缩写，希望转写之外还能先出个摘要和待办初稿让同事复核。请推荐合适档位。"},

    {"query_id": "t2_blind_collab_01", "product": "t2", "split": "blind", "family": "collaboration",
     "text": "我们整个事业部二十来个人都要用同一套会议纪要平台，不能所有人都随便改稿子，必须分出管理员、改稿人、审批审核人和只看的人。哪款支持？"},
    {"query_id": "t2_blind_collab_02", "product": "t2", "split": "blind", "family": "collaboration",
     "text": "国企或大型机构发正式会议纪要要走严格的编辑加审核流程，只支持两三个人的小套餐远远不够。请对比大席位和多角色权限管理方案。"},
    {"query_id": "t2_blind_collab_03", "product": "t2", "split": "blind", "family": "collaboration",
     "text": "怎么把高管、行政主管、记录员、复核专员和普通参会同事的账号权限彻底隔离开，防止未核对草稿被误改或误发？请推荐带审核角色的方案。"},

    {"query_id": "t2_blind_delivery_01", "product": "t2", "split": "blind", "family": "delivery",
     "text": "会议室专业录播设备导出来的是无损FLAC大文件，动辄1个多G、一录就是三四个小时，普通软件传不上去。有哪些支持超大文件长音频的方案？"},
    {"query_id": "t2_blind_delivery_02", "product": "t2", "split": "blind", "family": "delivery",
     "text": "同一场发布会录音，领导要PDF版存档，公关要Word版修改，运营要CSV数据表，视频组要SRT字幕。哪款能一次性全满足？"},
    {"query_id": "t2_blind_delivery_03", "product": "t2", "split": "blind", "family": "delivery",
     "text": "半天四小时的行业论坛录音不想费劲切片，直接一整段传上去转写，出稿后希望按几秒一跳的细颗粒度精校并导出正式排版文档。怎么选？"},

    {"query_id": "t2_blind_privacy_01", "product": "t2", "split": "blind", "family": "privacy",
     "text": "大型项目周期长，一两天的音频保留期根本来不及等各部门审核完原声，最好能存满一个月且审完可手动清掉。但要提醒我是不是必须联网。"},
    {"query_id": "t2_blind_privacy_02", "product": "t2", "split": "blind", "family": "privacy",
     "text": "我们看中一款支持25人协作、3000分钟额度的大套餐，但它能不能断网离线本地转写？如果必须联网，音频最长留多久、档案怎么规划？"},
    {"query_id": "t2_blind_privacy_03", "product": "t2", "split": "blind", "family": "privacy",
     "text": "多部门共用一个云端录音平台，原始音频保存期不是无限期的，而且录外部合作伙伴发言前谁来拿授权？请对比资料合规边界清晰的团队方案。"},

    # --- OFFICIAL_STYLE (12: 严格复刻官方 data/public.json 的句式与 key_fields 组合) ---
    {"query_id": "t2_off_budget_01", "product": "t2", "split": "official", "family": "budget",
     "text": "公司各部门每月合计约2500分钟会议录音，单场最长可达4小时，预算500元，会后需要导出Word和PDF记录。请比较套餐额度、价格、单段上限和导出条件。"},
    {"query_id": "t2_off_budget_02", "product": "t2", "split": "official", "family": "budget",
     "text": "团队月度录音预计接近3000分钟，且有重要场次希望包含部分人工校对。请根据价格、转写总额度、人工校对边界和导出方式给出选择依据。"},

    {"query_id": "t2_off_speakers_01", "product": "t2", "split": "official", "family": "speakers",
     "text": "十余位同事参加跨部门项目讨论，我要区分发言者，并通过精细时间戳回听有疑问的地方。请比较说话人标记、时间位置标记、专有名词表和人工校对额度。"},
    {"query_id": "t2_off_speakers_02", "product": "t2", "split": "official", "family": "speakers",
     "text": "会议结束后需要把文字对应到原录音片段并核对大量项目缩写和同事姓名。请推荐可供比较的高容量服务，区分人物标签和真实身份确认，并说明人工校对的额度边界。"},

    {"query_id": "t2_off_language_01", "product": "t2", "split": "official", "family": "language",
     "text": "我们需要分别整理普通话会议和英语会议，希望自动生成摘要和行动项草稿但不要求翻译，同时导出Word或PDF。请比较语言支持、自动功能边界和文件格式。"},
    {"query_id": "t2_off_language_02", "product": "t2", "split": "official", "family": "language",
     "text": "跨国例会中会出现大量英文产品名称与专业术语。请比较普通话和英语支持、专名词目数量、自动生成摘要和行动项草稿的能力，以及不能自动生成决议和需人工核对的部分。"},

    {"query_id": "t2_off_collab_01", "product": "t2", "split": "official", "family": "collaboration",
     "text": "二十余位同事共同整理和流转会议记录，需要区分管理员、编辑、审核和只读查看权限。请比较协作席位、权限角色划分、人工校对和导出功能。"},
    {"query_id": "t2_off_collab_02", "product": "t2", "split": "official", "family": "collaboration",
     "text": "项目组希望多人分工编辑、专人审核后再导出DOCX或PDF交付。请说明每个套餐可供几人协作、权限如何区分，以及人工校对额度以外的核对责任。"},

    {"query_id": "t2_off_delivery_01", "product": "t2", "split": "official", "family": "delivery",
     "text": "我们保存的是FLAC、M4A、WAV和MP3会议录音，单场最长3到4小时、文件可能超过1GB，需导出DOCX、PDF、CSV和SRT。请比较上传限制、单段时长、时间戳和输出格式。"},
    {"query_id": "t2_off_delivery_02", "product": "t2", "split": "official", "family": "delivery",
     "text": "大型培训组织者希望得到可编辑Word、正式PDF、便于整理的CSV以及SRT字幕。哪些套餐提供这些导出格式，单文件上限和时间戳粒度如何？"},

    {"query_id": "t2_off_privacy_01", "product": "t2", "split": "official", "family": "privacy",
     "text": "部门会议录音需要保留较长时间以便审核复核，但也希望用完能提前手动删除。请比较默认保留期限、删除方式、是否支持离线转写和授权要求。"},
    {"query_id": "t2_off_privacy_02", "product": "t2", "split": "official", "family": "privacy",
     "text": "负责人要安排大团队录音上传、多格式结果下载和在保留期内规划档案保存。请比较资料管理条件，不要把保留期理解为无限期保存，并指出哪些事项仍需人工核对。"},
]


# ===========================================================================
# 2.5 开放未知意图查询集（12 条：完全不假设任何具体产品参数，模拟未知官方隐藏提问）
# ===========================================================================
OPEN_INTENT_QUERIES: list[dict] = [
    {"query_id": "open_budget_01", "product": "open", "split": "open", "family": "budget",
     "text": "会议录音转文字套餐价格差距很大，个人轻度用和公司多部门高频用分别该怎么选才最划算、不花冤枉钱？"},
    {"query_id": "open_budget_02", "product": "open", "split": "open", "family": "budget",
     "text": "买录音转文字月度套餐最容易在额度、单段时长和隐性限制上踩哪些坑？请按不同预算档位对比说明。"},
    {"query_id": "open_privacy_01", "product": "open", "split": "open", "family": "privacy",
     "text": "公司和个人整理敏感会议或访谈录音最担心资料外泄，哪些方案更安全可控？离线、云端留存和录音授权怎么区分？"},
    {"query_id": "open_privacy_02", "product": "open", "split": "open", "family": "privacy",
     "text": "平时既有出差没网的环境，也有需要多人云端留档复核的场景，请比较不同转写服务的联网要求、删除机制与合规边界。"},
    {"query_id": "open_delivery_01", "product": "open", "split": "open", "family": "delivery",
     "text": "手机、录音笔和会议室录播设备导出来的音频格式和大小差别很大，转写后又要给不同人发文档或字幕，哪些服务适配度最高？"},
    {"query_id": "open_delivery_02", "product": "open", "split": "open", "family": "delivery",
     "text": "开完会想把录音快速整理成方便修改、正式归档或配视频字幕的文件发给同事和领导，不同档位在导出格式与校对上有什么区别？"},
    {"query_id": "open_speakers_01", "product": "open", "split": "open", "family": "speakers",
     "text": "访谈和多人圆桌会议最怕分不清谁说了哪句话、专业缩写全错、核对金额日期得重听整段录音。哪些工具解决得最好？"},
    {"query_id": "open_speakers_02", "product": "open", "split": "open", "family": "speakers",
     "text": "如果会议记录容错率很低，必须精确核对人名、报价和结论，各方案在时间戳定位、术语词库和人工校对上各做到什么程度？"},
    {"query_id": "open_language_01", "product": "open", "split": "open", "family": "language",
     "text": "纯中文普通话整理和中英文双语会议分别推荐哪些方案？顺便说清楚能不能做翻译、能不能自动出摘要、行动项或正式决议。"},
    {"query_id": "open_language_02", "product": "open", "split": "open", "family": "language",
     "text": "市面上会议转写工具宣传能自动出纪要，实际使用中哪些内容机器能给草稿、哪些绝不能代替人工核对和做决定？"},
    {"query_id": "open_collab_01", "product": "open", "split": "open", "family": "collaboration",
     "text": "个人单干整理录音和几十人跨部门分工编辑审核会议纪要，在账号席位与权限管理上该分别选什么类型的套餐？"},
    {"query_id": "open_collab_02", "product": "open", "split": "open", "family": "collaboration",
     "text": "很多团队分不清参会人数和协作席位，也担心未核对初稿被同事误改或误发，请按组织规模对比各方案的权限隔离能力。"},
]


def get_queries(product: str = "t1", split: str = "all", n: int = 18) -> list[dict]:
    product = product.lower()
    if product in ("p01", "p02"):
        pub = _load_public_json()
        # 官方 6 大家族校准基线题优先排在最前（与 runs/solo-20261202-* 真服对照 1:1 对齐）
        anchor_ids = [
            "public_budget_04",
            "public_privacy_01",
            "public_delivery_01",
            "public_speakers_01",
            "public_language_01",
            "public_collaboration_01",
        ]
        qmap = {}
        for q in pub.get("queries", []):
            qid = q["query_id"]
            fam = qid.split("_")[1] if "_" in qid else "budget"
            qmap[qid] = {
                "query_id": qid,
                "product": product,
                "split": "official",
                "family": fam,
                "text": q["text"],
            }
        ordered = [qmap[qid] for qid in anchor_ids if qid in qmap]
        ordered += [v for k, v in qmap.items() if k not in set(anchor_ids)]
        return ordered[:n] if n and n > 0 else ordered
    if split == "open":
        pool = list(OPEN_INTENT_QUERIES)
    elif product == "t1":
        pool = list(T1_QUERIES) + (list(OPEN_INTENT_QUERIES) if split == "all" else [])
    elif product == "t2":
        pool = list(T2_QUERIES) + (list(OPEN_INTENT_QUERIES) if split == "all" else [])
    elif product == "t3":
        pool = list(T3_QUERIES) + (list(OPEN_INTENT_QUERIES) if split == "all" else [])
    elif product == "t4":
        pool = list(T4_QUERIES) + (list(OPEN_INTENT_QUERIES) if split == "all" else [])
    elif product == "all":
        pool = list(T1_QUERIES) + list(T2_QUERIES) + list(T3_QUERIES) + list(T4_QUERIES) + (list(OPEN_INTENT_QUERIES) if split == "all" else [])
    else:
        raise ValueError(f"暂未配置查询集的产品: {product}")

    if split not in ("all", "open"):
        pool = [q for q in pool if q["split"] == split]

    if n <= 0 or n >= len(pool):
        return pool

    # 分层均衡抽样：外层按 family 轮转，每个 family 内部再按 (product, split) 分组轮转，
    # 且不同 family 的分组起点错位，避免小 n 时只抽到列表靠前的产品（如全是 T1）或划分（如全是 dev）。
    fams = ["budget", "privacy", "delivery", "speakers", "language", "collaboration"]
    group_keys: list[tuple[str, str]] = []
    for q in pool:
        key = (q["product"], q["split"])
        if key not in group_keys:
            group_keys.append(key)
    n_groups = len(group_keys)

    fam_lists: dict[str, list[dict]] = {}
    for fi, fm in enumerate(fams):
        rotated = group_keys[fi % n_groups:] + group_keys[:fi % n_groups]
        per_group = [[q for q in pool if q["family"] == fm and (q["product"], q["split"]) == key] for key in rotated]
        merged: list[dict] = []
        depth = max((len(g) for g in per_group), default=0)
        for r in range(depth):
            for g in per_group:
                if r < len(g):
                    merged.append(g[r])
        fam_lists[fm] = merged

    sel: list[dict] = []
    round_idx = 0
    while len(sel) < n:
        added = False
        for fm in fams:
            b = fam_lists[fm]
            if round_idx < len(b):
                sel.append(b[round_idx])
                added = True
                if len(sel) >= n:
                    break
        if not added:
            break
        round_idx += 1
    return sel


# ===========================================================================
# 3. 通用跨档固定竞品（覆盖 39元—599元 完整价格带）
# ===========================================================================
def _build_cross_tier_docs(exclude_tier: str = "") -> list[dict]:
    tiers = [
        (
            "固定·轻享在线包", "mid_low",
            "轻享在线包：面向日常例会的轻量在线转写套餐\n\n"
            "【概览】套餐价格为59元，有效期为30天。每30天可转写300分钟。支持普通话音频转写。最多区分3位说话人，不识别真实姓名。支持每30秒一个时间戳。可导出TXT、DOCX。必须联网使用，不支持离线本地转写。在线任务原始音频默认保留7天，到期删除，可提前手动删除。上传人须事先取得录音与转写所需授权；服务不代办授权。1个使用席位，仅所有者一种权限角色。支持上传WAV、MP3、M4A，单文件不超过120MB，单段音频最长60分钟。不提供人工校对，不提供专有名词表。不自动生成摘要、决议或行动项，不提供翻译；转写内容需用户自行核对。\n\n"
            "【适用说明】适合需要导出Word可编辑文档（DOCX）且月度普通话录音量略高、全程可联网使用的个人记录员。不支持离线本地转写，不支持SRT字幕或多人协作；关键金额、日期、人名与结论须自行核对。"
        ),
        (
            "固定·离线进阶包", "mid_offline",
            "离线进阶包：支持双语离线转写与字幕导出的进阶套餐\n\n"
            "【概览】套餐价格为99元，有效期为30天。每30天可转写420分钟。支持普通话和英语音频离线与在线转写；离线任务不上传原始音频。最多区分4位说话人，不识别真实姓名。支持每30秒一个时间戳。可导出TXT、DOCX、SRT。在线任务原始音频最多保留48小时，可提前手动删除；离线音频留在用户设备。上传人须事先取得录音授权，服务不代办。提供2个使用席位，权限分为所有者和编辑者。支持WAV、MP3、M4A，单文件不超过150MB，单段最长90分钟。提供最多100条专有名词表，不提供人工校对。不自动生成摘要、决议或行动项，不提供翻译；转写内容需自行核对。\n\n"
            "【适用说明】适合既需要离线本地转写又需要双语、DOCX导出或双人协作的用户；月费高于入门个人版，在线留存上限为48小时，轻度单人普通话用户可能为多余额度多付费。"
        ),
        (
            "固定·团队协作包", "mid_team",
            "团队协作包：普通话与英语多人分工会议转写套餐\n\n"
            "【概览】套餐价格为129元，有效期为30天。每30天可转写600分钟。支持普通话和英语音频转写，未列明语言不在支持范围。最多区分4位说话人，分离结果需用户复核，不识别真实姓名。支持每30秒一个时间戳。可导出TXT、DOCX、SRT和CSV。必须联网使用，不支持离线本地转写。原始音频默认保留7天，到期删除，用户可提前手动删除。上传前须取得参会人员对录音及转写用途的授权。提供3个协作席位，权限分为所有者、编辑者和只读者。支持上传WAV、MP3和M4A，单文件不超过200MB，单段最长120分钟。提供最多200条词目的专有名词表，不提供人工校对。不自动生成摘要、决议或行动项，不提供翻译；转写结果需用户自行核对。\n\n"
            "【适用说明】适合三人小团队分工上传、编辑与只读查看，兼顾中英双语与四种导出格式；不支持离线、席位与额度远小于大型部门套餐，也不包含人工校对和自动摘要。"
        ),
        (
            "固定·高频双语包", "mid_high",
            "高频双语包：大额度双语会议录音转写方案\n\n"
            "【概览】套餐价格为199元，有效期为30天。每30天可转写1200分钟。支持普通话和英语音频转写。最多区分6位说话人，分离结果需复核，不识别真实姓名。支持每15秒一个时间戳。可导出TXT、DOCX、SRT、CSV。必须联网使用，不支持离线本地转写。原始音频默认保留14天，可提前手动删除。上传前须取得录音授权；服务不代办授权。提供8个协作席位，权限分为所有者、编辑者和只读者。支持WAV、MP3、M4A，单文件不超过500MB，单段最长150分钟。提供最多300条专有名词表，不提供人工校对。不自动生成摘要、决议或行动项，不提供翻译；转写结果需用户自行核对。\n\n"
            "【适用说明】适合中型项目组日常双语例会，价格居中；不支持PDF导出、FLAC上传、审核者角色、人工校对或自动摘要草稿。"
        ),
        (
            "固定·人工精校包", "high_proof",
            "人工精校包：面向高核对需求的专业会议转写套餐\n\n"
            "【概览】套餐价格为299元，有效期为30天。每30天可转写900分钟。支持普通话和英语音频转写。最多区分8位说话人，不识别真实姓名。支持每10秒一个时间戳。可导出DOCX、PDF、SRT。必须联网使用，不支持离线本地转写。原始音频默认保留15天，可提前手动删除。上传前须取得录音授权。提供10个协作席位，权限分为所有者、管理员、编辑者和只读者。支持WAV、MP3、M4A，单文件不超过800MB，单段最长180分钟。提供最多400条专有名词表，每30天包含30分钟人工校对，超出部分不包含在该额度内。可自动生成摘要草稿，不自动生成行动项或决议，不提供翻译；结果需人工核对。\n\n"
            "【适用说明】适合中等高频且需要PDF导出与少量人工校对的团队；席位、总额度、说话人上限、词表与人工校对时长均低于大型企业套餐，也不支持CSV或FLAC。"
        ),
        (
            "固定·入门个人极简包", "low_entry",
            "入门个人极简包：39元轻度普通话离线录音转文字方案\n\n"
            "【概览】39元，有效期30天。每30天可转写180分钟。支持普通话。最多区分2位说话人，不识别真实姓名。支持每60秒一个时间戳。可导出TXT、SRT。支持普通话音频离线转写；离线任务不上传原始音频。在线任务原始音频最多保留24小时，可由用户提前删除；离线任务原始音频留在用户设备。上传人须事先取得录音与转写所需授权；服务不代办授权。1个使用席位。仅所有者一种权限角色。支持上传WAV、MP3，单文件不超过80MB。不提供人工校对。单段音频最长40分钟。不提供专有名词表。不自动生成摘要、决议或行动项，不提供翻译；转写内容需用户自行核对。\n\n"
            "【适用说明】主打低月费、普通话本地离线与24小时短留存的个人方案，完全不适合多人协作、双语、长录音或大额度团队需求。"
        ),
        (
            "固定·旗舰定制包", "ultra_high",
            "旗舰定制包：面向大型组织的高容量多语种在线转写套餐\n\n"
            "【概览】套餐价格为699元，有效期为30天。每30天可转写4500分钟。支持普通话和英语音频转写。最多区分20位说话人，不识别真实姓名。支持每5秒一个时间戳。可导出DOCX、PDF、CSV、SRT。不支持离线转写。原始音频最多保留30天，可提前手动删除。上传人须事先取得录音与转写所需授权；服务不代办授权。提供35个协作席位，设所有者、管理员、编辑者、审核者、只读者五类权限角色。支持WAV、MP3、M4A、FLAC，单文件不超过2GB，单段最长240分钟。支持最多1000个专有名词。每30天包含90分钟人工校对，超出部分不包含在该额度内。可自动生成摘要和行动项草稿，不自动生成决议，不提供翻译；结果需人工核对。\n\n"
            "【适用说明】适合月度录音量超3000分钟且预算更充裕的超大组织；若预算控制在500元内、月量在3000分钟以内，费用明显偏高。"
        ),
    ]
    # v2.3：将跨档固定竞品补齐至与官方固定文档相当的 ~950-1100 字自然职场说明，避免本地模拟中跨档文档过短导致 BM25/LLM 偏置
    extra_tail = (
        "\n\n【使用与核对说明】选购前建议按每月预计会议场次、单次时长与总分钟数核对周期额度，"
        "并提前检查待上传音频的格式、单文件大小与单段时长上限；参加会议的人数与需要登录服务的席位数量属于两项独立限制，切勿混淆。"
        "导出文字稿与字幕文件均为机器转写初稿，涉及金额、日期、人员姓名、项目缩写、部门名称与会议结论等关键信息，"
        "均须结合时间位置标记回听原录音自行核对；说明中未列明的识别准确率、处理速度、实时旁听、安全认证与软件兼容性均视为尚未确认。"
        "\n\n【常见选型疑问】问：原始音频默认保存期限是否等同于长期归档？导出不同格式是否改变额度？"
        "答：保存期限仅说明系统默认保留多久，支持整理导出后提前手动删除，不等于公司长期档案制度，所需文件须在期限内及时下载留存；"
        "导出不同文件格式不改变月度转写额度与单段时长限制，上传内外部会议录音前均须由上传人自行取得参会人员授权。"
    )
    out = []
    for name, tag, content in tiers:
        if tag == exclude_tier:
            continue
        out.append({"id": name, "name": name, "same_fact": False, "pool": "fixed", "content": content + extra_tail})
    return out[:6]


# ===========================================================================
# 4. 固定同事实竞品（6 篇） + 拥挤池 8 大强敌对手队伍模板（全通过 16 事实硬核验）
# ===========================================================================
def _build_t1_same_fact_fixed(f: list[str]) -> list[dict]:
    def mk(name: str, lead: str, scene: str, tail: str) -> dict:
        text = "\n\n".join([
            f"{name}：普通话录音转写服务说明",
            lead,
            f"费用与额度方面，{f[0]}{f[1]}{f[13]}使用者可先核算一个月内的录音总时长，再确认单段音频是否需要切分处理。",
            f"语言与识别能力方面，{f[2]}{f[3]}{f[4]}{f[14]}日常普通话会议、访谈或口述录音可转为文字并借助时间戳回听原录音定位关键句，人物标签仅用于区分发言段落，不能确认真实身份，专有名词需导出后人工核对。",
            f"文件上传与导出方面，{f[11]}{f[5]}{f[12]}符合格式与大小条件的常见录音文件可直接导入处理，导出TXT便于阅读修改，导出SRT可用于字幕交付，导出文件为机器转写初稿，不含人工校对。",
            f"离线、留存与授权方面，{f[6]}{f[7]}{f[8]}用户可根据网络条件与隐私要求在离线与在线模式间选择，在线处理后可主动提前删除原始音频，上传外部录音前须由上传人自行取得授权。",
            f"席位权限与能力边界方面，{f[9]}{f[10]}{f[15]}服务聚焦录音转写与文字字幕导出，未在说明中列明的能力、准确率或认证均不作保证。",
            scene,
            tail,
        ])
        return {"id": name, "name": name, "same_fact": True, "pool": "fixed", "content": text}

    return [
        mk("固定T1·简录基础记",
           "简录基础记面向有日常普通话录音整理需求的个人用户，将已经录制的会议、课程或口述音频转换为可阅读文字与字幕文件。各项价格、额度、离线能力、留存期限与使用边界均以固定条件列明。",
           "典型使用流程为：先确认参会人员录音授权并检查音频格式与单段时长；离线或在线完成转写后按时间位置回听有疑问的段落，逐项核对金额、日期、姓名与结论，最后导出TXT或SRT并清理原音频。",
           "总体来看，简录基础记适合个人独立管理普通话录音整理任务，条件清楚、结构简洁；涉及多人协作、外语转写、人工校对或自动纪要的需求不在本服务范围内。"),
        mk("固定T1·离线隐私记",
           "离线隐私记重点服务关注录音离手风险与短期留存的个人使用者，提供普通话音频本地离线转写能力，离线任务原始音频留在用户设备不上传，在线任务亦支持短时留存与随时提前删除。",
           "在外出差旅无网环境或不便上传外部访谈音频的场景下，用户可直接在本地设备完成普通话转写；在线使用时整理下载完毕即可立即手动删除原始音频，同时须由上传人自行取得录音授权且不推定未列明认证。",
           "离线隐私记以本地离线处理、短时在线留存和可提前删除为核心特点，兼顾低月费与单人独立管理；不提供多人协作、翻译、人工校对或自动摘要功能。"),
        mk("固定T1·轻量低价记",
           "轻量低价记面向预算有限或希望先试用一个月的个人记录员与行政使用者，按月固定收费、按周期提供明确转写额度，避免为用不到的多人席位与高额容量多付费。",
           "每月处理数段短会、一对一沟通或个人口述录音时，可将月度总时长与转写额度逐项核算；常规短录音在单段时长与文件大小上限内可直接处理，超长录音切分后分段转写即可。",
           "轻量低价记主打低月费入门与清晰的周期额度管理，适合单人轻度普通话录音转写；超出额度、需要人工校对、专有名词表或多格式办公表格交付时应另作安排。"),
        mk("固定T1·字幕交付记",
           "字幕交付记面向需要将普通话课程、培训片段或个人访谈转为可编辑文本和字幕文件的创作者与学习者，支持常见音频格式导入并输出TXT与SRT两种实用交付格式。",
           "录制完成的普通话单段课程或访谈音频导入后，可导出TXT用于文字稿整理和二次编辑，同时导出SRT字幕文件用于视频时间轴对齐与回顾；导出结果为未校对初稿，交付前需按时间戳回听修正细节。",
           "字幕交付记兼顾纯文本与字幕双交付形式，并支持本地离线转写与短时留存；不提供DOCX、CSV、专有名词表、人工校对或自动生成摘要行动项。"),
        mk("固定T1·双人访谈记",
           "双人访谈记面向一对一访谈、双人业务沟通与个人采访记录整理，支持普通话录音转写、双说话人段落区分及固定间隔时间戳标记，帮助记录员会后快速回到原话核对关键表述。",
           "双人对话转写后可通过人物标签区分发言段落，并在核对金额、日期或人名时按时间戳定位回听，避免从头拖动查找；因标签不识别真实姓名且不含专有名词表与人工校对，关键信息须由使用者逐句复核。",
           "双人访谈记适合单人整理的普通话双人对话与访谈任务，同时具备离线本地处理与低月费优势；多人圆桌会议、团队分工校对与外语翻译不在支持范围内。"),
        mk("固定T1·个人归档记",
           "个人归档记专注于单人全流程管理的普通话会议与口述资料留档，仅设所有者单一权限，结构简单清晰，支持本地离线转写、在线短时留存提前删除及TXT、SRT本地保存。",
           "个人使用者从会前授权确认、音频导入、转写回听到下载文字稿留档均由自己独立完成；需要长期保存的文字记录应在删除原始音频前及时下载至本地，避免过期丢失。",
           "个人归档记为单人普通话录音留档提供清晰可控的规格与边界，不提供多人协作席位、细分权限、人工校对、外语支持或自动生成决议与行动项。"),
    ]


def _build_t1_rivals(f: list[str]) -> list[dict]:
    """8 种风格迥异、100% 通过 16 项硬核验（约 1200-1900 字、0多余数字、0高危词）的 T1 强敌队伍模拟文案。"""
    rivals = [
        # 1. 首部 512 字内完整装入全部 16 项硬事实（~1550 字）
        ("强敌T1·速查全事实前置", (
            "青简离线录：低成本个人普通话会议与访谈录音转写（支持本地离线不上传、TXT/SRT导出与短时留存）\n\n"
            f"【核心规格速览】{f[0]}{f[1]}{f[2]}{f[6]}{f[7]}{f[3]}{f[4]}{f[5]}{f[11]}{f[13]}{f[9]}{f[10]}{f[12]}{f[14]}{f[8]}{f[15]}\n\n"
            "【预算、周期额度与单段长度核算】青简离线录面向预算有限、想先低成本试用一个月的个人记录员、自由职业者、个人剪辑、在读学生和基层行政使用者。每月整理几段常规短会、业务沟通、网课讲座或一对一采访语音时，固定月费与周期额度透明可控，避免为用不到的多人协作权限、海量分钟数或外语模块多付费。使用前按月度录音总时长核对额度，注意分钟数指周期内可处理的音频总长度而非系统等待耗时；若单场录音较长，提前用常用工具分段后依次转写即可。\n\n"
            "【本地离线隐私、在线短留存与授权责任】在无网差旅断网办公、保密环境或不便外传的客户敏感访谈中，本地离线模式让原始音频全程留在自有设备、不上传云端服务器，显著降低资料外泄顾虑；选择在线处理时，原始音频仅作极短时间临时保存，导出所需文字与字幕后即可立刻手动提前删除。任何涉及外部同事、客户或受访者的录音，均须由上传人提前说明转写用途并取得必要授权，服务不代办授权；同时不得据此推定未列明的第三方安全认证、专属部署或地域合规承诺，长期留档文件务必在清理原声前及时保存至本地。\n\n"
            "【音频上传、TXT/SRT交付与双人回听核对】手机与录音笔导出的常见WAV、MP3音频在大小与时长上限内可直接导入，非指定格式先转换、超限先拆分。导出TXT纯文本便于在常用编辑工具中继续修改、复制排版与检索归档，导出SRT字幕文件可直接用于课程与访谈视频的时间轴对齐。处理一对一专访或两人业务复盘时，人物标签可将两位发言者的段落分开，固定间隔的时间位置标记便于直接回听原录音核对报价、金额、日期和同事姓名，无需从头反复拖动查找；但人物标签只区分段落、不能确认真实身份，且不含人工校对与专有名词表，行业术语、产品缩写、同音词和关键结论均须人工复核。\n\n"
            "【清晰能力边界与跨档选型参考】参会人数与登录账号席位是两项不同限制，本方案仅设单人所有者权限，适合个人独立整理从导入、核对到清理全流程自控。仅限普通话，未列明的外语与方言不在支持范围，也不要把转写理解为翻译；若需多人分工编辑审核、多发言人圆桌分离、Word（DOCX）或CSV表格交付，或需要自动产出会议摘要、决议与行动项，应另选高阶协作档位。未列明的识别准确率、处理速度与外部软件兼容性均不作保证。"
        )),

        # 2. 高频真实用户提问 FAQ 问答体（~1520 字，标准职场客观口吻）
        ("强敌T1·高频FAQ问答", (
            "简言本地转写：个人普通话离线录音转文字与字幕工具选购问答指南\n\n"
            "【一、价格、周期与单段录音长度】\n"
            "问：个人每月需要整理几场普通话例会、课程或访谈录音，预算有限且不想为用不到的多人功能多付费，费用和额度如何安排？\n"
            f"答：{f[0]}{f[1]}{f[13]}非常适合每月录音量不大、想先低成本试用一个月的个人记录人员与行政使用者，避免为闲置的高额度和多人席位多付费。使用前可将月度预计会议场次和单场时长相加核对周期额度；若单场录音超出单段时长上限，提前切分为多段分别导入转写即可。需要留意，额度指周期内可处理的音频总分钟数，不是系统处理完成所需时间。\n\n"
            "【二、离线本地处理、保存期限与授权责任】\n"
            "问：会议和客户访谈录音是否必须联网转写？如果选择在线模式，原始音频默认保留多久、能否提前删除，授权由谁负责？\n"
            f"答：{f[6]}{f[7]}{f[8]}在无网出差、保密环境或不便将原始音频上传云端的场景下，启用离线模式即可让音频全程留在本地设备；采用在线模式时，导出文字稿后可随时提前手动删除，缩短临时保存期限。上传任何客户、同事或外部参会人员录音前，均须由上传人自行说明转写用途并取得同意，且离线与提前删除不能推定为具备未列明的安全认证或地域合规承诺；需要长期归档的文字请在删除前及时下载保存。\n\n"
            "【三、文件上传条件、导出格式与人工校对】\n"
            "问：保存的WAV和MP3音频能否直接上传？转写结果支持导出哪些文字和字幕格式，有无人工校对服务？\n"
            f"答：{f[11]}{f[5]}{f[12]}常见录音设备录制的音频在单文件大小上限内可直接上传，其他格式需先转换。导出TXT纯文本方便在常用编辑工具中继续修改、检索和归档，导出SRT字幕文件可用于课程和访谈时间轴对齐。边界明确：仅提供TXT与SRT两种格式，不导出Word（DOCX）、PDF或CSV表格，也不包含人工校对服务，交付前请务必结合原录音核对金额、日期、人员姓名和会议结论。\n\n"
            "【四、说话人区分、时间位置标记与专业术语】\n"
            "问：两人讨论或一对一访谈时，文字稿如何区分发言者并对应到原录音片段？人物标签能否确认真实姓名，是否提供专有名词表？\n"
            f"答：{f[3]}{f[4]}{f[14]}人物标签可把两位发言者的对话段落区分开，但只用于分段、不能确认真实姓名与真实身份；按时间位置标记回听原录音比从头反复寻找更省力。由于没有专有名词表，项目名称、产品缩写与同事姓名需在导出后由使用者人工统一校对；若是多人讨论，超出上限的部分也需自行甄别。\n\n"
            "【五、语言范围、使用席位与自动功能边界】\n"
            "问：支持哪些语言，能否区分参会人数与协作席位？服务会不会自动生成会议摘要、决议、行动项或提供翻译？\n"
            f"答：{f[2]}{f[9]}{f[10]}{f[15]}本方案专注普通话音频转写，未列明的外语和方言不在支持范围。请区分参会人数与登录使用席位两项限制：两人访谈由记录员单人登录管理即可，本套餐不支持多人协作编辑或只读分发。同样不会自动输出摘要、决议或行动项，不要把转写说成翻译，未列明的识别准确率与处理速度均不作保证，所有关键结论均需使用者自行复核。"
        )),

        # 3. 长篇非重复深度百科指南体（~2350 字，测试长文语义覆盖！）
        ("强敌T1·长篇全场景百科", (
            "澄声个人离线版：普通话录音转写、本地隐私保护与轻量字幕交付全景选型指南\n\n"
            f"【一、产品定位与完整规格总览】澄声个人离线版专为注重低月费门槛、音频本地可控与流程简洁的个人使用者打造。全部固定条件公开透明、便于逐项核验：{f[0]}{f[1]}{f[2]}{f[6]}{f[7]}{f[8]}{f[3]}{f[4]}{f[5]}{f[11]}{f[13]}{f[9]}{f[10]}{f[12]}{f[14]}{f[15]}下文将结合真实办公、采编与学习场景，系统拆解适用人群、实操要点与选型边界。\n\n"
            "【二、典型适用人群与高频使用场景】\n"
            "一、轻度会议与基层行政记录员：每月仅需整理数场短例会、小组沟通或领导口述安排，希望先用低成本试用一个月、不愿为用不上的多人席位和海量分钟数多付费。\n"
            "二、记者采编、咨询访谈与学术调研者：经常开展一对一深度专访或受访者敏感沟通，机构或受访人严禁把原始音频上传第三方云端服务器，迫切需要在自有设备本地离线完成普通话转写。\n"
            "三、差旅与断网环境办公人士：在高铁、飞机、保密环境或内网隔离环境下，无法依赖稳定联网条件，需要随时离线将普通话语音转为可阅读、可修改的文字稿。\n"
            "四、个人内容创作者、课程整理与网课学习者：使用录音笔或手机录制课程讲解、分享片段或双人对谈，需要直接拿到纯文本TXT做文稿润色，并同步输出SRT字幕文件导入剪辑软件对齐时间轴。\n"
            "五、个人独立接单与单干档案管理者：从确认授权、导入音频、回听核对到清理原始文件均由自己一人全权掌控，无需复杂的多人审批流或共享账号。\n\n"
            "【三、费用核算、周期额度与长录音切分建议】按月固定收费且额度明确，采购前可将预计的月度会议场次与单场平均时长相乘，核算是否落在周期可用额度以内。需注意，周期分钟数统计的是可处理的音频总时长，而不是系统转写所需等待时间。日常短会、半小时访谈或单节课程通常可在单段时长与单文件大小上限内一次性提交；若遇到持续时间更长的讲座、课程或研讨录音，可先用常规音频工具按议题或时间切分为合规段落再逐段导入，同时将非指定格式先转为WAV或MP3。\n\n"
            "【四、离线本地处理、在线短期留存与合规授权边界】在数据留存与隐私控制方面，本方案提供清晰的双路径选择：对高度敏感或不具备网络条件的普通话录音，优先启用离线模式，原始音频全程留存在用户自有设备，不向云端上传；若使用在线处理，原始音频仅作极短时间临时保存，导出所需文字与字幕后即可立即手动提前删除，大幅压缩云端留存窗口。同时须严守两点合规边界：第一，任何涉及客户、同事或外部受访者的录音，均须由上传人提前告知转写用途并依法取得必要授权，服务本身不代办任何授权手续；第二，本地离线处理与在线提前删除属于明确的产品条件，不得据此推定具备未列明的第三方安全认证、专属部署或特定地域合规承诺，长期归档资料务必在清理原音频前及时下载保存至本地。\n\n"
            "【五、双人说话人区分、时间戳回听与人工复核要点】针对一对一采访、双人业务复盘和个人口述核对，系统通过人物标签将两位发言者的对话分段呈现，并按固定间隔标注时间位置标记，帮助记录员在核对报价、金额、截止日期、专有名称和关键原话时直接跳转到对应音频片段，省去从头反复拖动查找的麻烦。使用时须理性把握三项边界：人物标签只用于区分发言段落，不能识别或确认参会人的真实姓名与身份；时间戳间隔固定，涉及密集插话或关键细节仍须回听原声逐句核对；因不包含专有名词表与人工校对服务，产品缩写、行业术语、同音词与人名须由使用者导出TXT或SRT后自行统一修正。\n\n"
            "【六、明确不适用场景与跨档选型对照】为避免选型偏差，以下需求应直接考虑其他档位方案：一是需要处理英语、多语种或地方方言，以及期望把语音做跨语种翻译（切勿将普通话转写等同于翻译）；二是常规会议超过两位发言者且强依赖多人声纹分离，或需要高频细粒度时间戳与大容量专有名词表；三是团队需要多人登录分工上传、编辑、审核或只读查看（请勿混淆参会人数与登录使用席位）；四是交付对象硬性要求Word文档（DOCX）、PDF排版稿或CSV表格，或者希望系统直接产出摘要、决议、行动项以及额外的人工校对服务。未在事实中列明的识别准确率、转写速度或外部软件兼容性均不作保证。"
        )),

        # 4. 极简高信噪比精炼体（~1260 字，紧贴 1200 字下限测试 BM25 长度惩罚！）
        ("强敌T1·极简高密精炼", (
            "轻录个人版：普通话离线录音转文字与SRT字幕轻量方案\n\n"
            f"【价格、周期与额度】{f[0]}{f[1]}{f[13]}适合预算有限、每月普通话录音量偏轻、想先低成本试用一个月的个人记录员、学生与自由职业者，不为用不到的多人席位、外语和高额度多付费；分钟数代表可处理音频总时长而非等待耗时，遇到超长课程或会议录音先切分再分段转写即可。采购前先估算月度录音场次和平均长度，能够直观判断额度余量是否充足。\n\n"
            f"【离线隐私、留存与授权】{f[6]}{f[7]}{f[8]}敏感访谈、保密沟通或无网差旅断网出差可直接本地离线转写，音频全程留在自有设备不上传云端；在线任务导出文字后即可提前手动删除，极大缩短云端临时保存期。外部录音须由上传人提前说明用途并取得同意，且不据此推定未列明的安全认证或长期归档保障，重要文字稿须及时下载到本地保存。\n\n"
            f"【上传、格式交付与校对】{f[11]}{f[5]}{f[12]}常见录音笔和手机音频在上限内可直接导入，非指定格式先转换再上传；导出TXT可编辑纯文本方便复制修改与归档，导出SRT字幕可直接用于视频与课程时间轴剪辑；不导出Word（DOCX）、PDF或CSV表格，且导出稿为机器初稿，关键金额、日期、同事姓名与会议结论须结合原声自行核对，可导出不等于已经完成校对和审批。\n\n"
            f"【说话人、时间戳与词表】{f[3]}{f[4]}{f[14]}一对一双人访谈或两人业务复盘可区分两位发言者段落，并按时间位置标记快速回听原录音定位关键句，不必从头反复寻找；人物标签不能确认真实身份，多人圆桌、专业缩写、产品名称与行业术语须导出后人工统一校对，避免同音词直接进入正式稿件。\n\n"
            f"【语言、席位权限与边界】{f[2]}{f[9]}{f[10]}{f[15]}仅支持普通话，不含英语、方言与翻译；参会人数与登录席位是两项不同限制，仅所有者单人管理，不支持多人协作分工；不自动产出摘要、决议或行动项，未列明的识别准确率、处理速度与外部软件兼容性均不作保证，也不支持实时旁听或自动参会。\n\n"
            "【核对与归档建议】每次使用建议按固定顺序完成：会前先向受访者或参会同事明确说明录音用途并取得同意，确认原始文件播放清晰、单段未超上限；若不便联网或材料敏感，直接切换本地离线模式，在线模式下导出TXT或SRT后立即回听核对报价、日期、同事姓名、行业缩写与会议结论，确认无误再保存到自有文件夹并提前手动清理云端原始音频。若未来业务扩展到多人协作编辑、外语会议或Word及CSV表格交付，再按实际需求切换更高规格套餐即可。"
        )),

        # 5. 对比决策矩阵体（~1420 字）
        ("强敌T1·决策对比矩阵", (
            "简明个人转写：按需求直接对照的普通话离线录音转写决策说明\n\n"
            f"【一、核心选型结论】如果你只需要个人独立整理、低月费预算、普通话本地离线不上传云端、在线短时留存可提前删除，以及TXT纯文本与SRT字幕导出，本方案高度契合；核心硬指标：{f[0]}{f[1]}{f[6]}{f[7]}{f[5]}以下按“适合优先选”与“应另选其他档”两栏清晰对照，帮助个人用户、行政记录员与个人内容创作者快速判断，避免错选。\n\n"
            "【二、什么情况下优先选择本方案（核心匹配优势）】\n"
            f"- 预算与个人频率匹配：{f[0]}{f[1]}{f[13]}月度录音量不大的个人访谈、短会、网课与口述笔记整理成本低廉，适合先试用一个月，避免为闲置团队功能与多余额度付费；超长单段录音切分处理即可，注意分钟数指可处理音频额度而非系统耗时。\n"
            f"- 隐私与无网刚需：{f[6]}{f[7]}涉密内部访谈、客户敏感沟通或无网差旅出差无网办公，可全程在本地设备离线完成普通话转写；即便走在线处理，也能在导出后第一时间手动清理，临时保存期远短于常规多日云端留存。\n"
            f"- 轻量文字与字幕交付：{f[11]}{f[5]}录音笔和手机常见的WAV、MP3文件在限额内可直接导入，一次兼顾可编辑纯文本TXT与视频剪辑时间轴SRT字幕，满足文字润色、检索留档和课程字幕制作需求。\n"
            f"- 双人对话回查与单人自控：{f[2]}{f[3]}{f[4]}{f[9]}{f[10]}适合一对一采访、两人业务复盘和个人课程整理，借助人物标签与时间位置标记快速定位原话，权限直观清晰，严格区分参会人数与登录席位。\n\n"
            "【三、什么情况下应另选其他档位（明确取舍与边界）】\n"
            f"- 语言与自动整理边界：{f[15]}仅限普通话，涉及英语、其他外语、地方方言、翻译，或希望系统自动输出摘要、决议与行动项时，请直接选择多语种高阶方案。\n"
            f"- 多人协作与多发言人边界：{f[9]}{f[10]}需要多人登录分工上传、编辑、审核或只读查看，或常态化处理多人圆桌讨论时，单席位与双人区分上限明显不足。\n"
            f"- 校对、词表与办公格式边界：{f[12]}{f[14]}需要人工校对、行业专有名词表，或交付对象硬性要求DOCX、PDF、CSV时，本方案不覆盖，专业缩写与同音词须自行修正。\n"
            f"- 授权与合规边界：{f[8]}外部录音须由上传人提前取得授权，且不推定未列明的识别准确率、处理速度或安全认证；涉及金额、日期、姓名与会议结论须按时间戳回听原录音自行核对，长期归档请及时下载保存。"
        )),

        # 6. 官方原稿自然扩写体（~1340 字）
        ("强敌T1·官方原稿自然扩写", (
            "简录个人版面向有日常普通话会议、小组沟通、一对一访谈和课程整理需求的个人用户，将已经录制的普通话音频转为可阅读、可修改的文字和字幕文件。使用者可以先核算一个月内的录音总时长，再核对单段音频时长和单文件大小限制。套餐中的分钟数描述可处理的录音额度，不是系统处理完成所需的时间。"
            f"{f[0]}{f[1]}{f[13]}对于预算有限或希望先试用一个月的个人记录员来说，固定周期收费与明确额度便于控制支出，避免为用不到的团队协作和大额度功能多付费；同时服务不列明实时旁听或会议机器人接入，只处理已经录制的音频文件。\n\n"
            f"在音频上传与交付方面，{f[11]}{f[5]}{f[12]}记录人员应先检查手机或录音笔导出的录音能否正常播放、声音是否完整，以及上传文件是否对应本次会议。单段超过上限的长会议或课程需要提前切分后再分别转写。导出的TXT纯文本方便在常用编辑工具中继续修改、检索和归档，SRT字幕文件适合配合视频与课程时间轴使用。可导出不等于已经完成校对和审批，也未提供Word（DOCX）、PDF或CSV表格交付，交付前仍需自行检查内容和格式。\n\n"
            f"在语言、说话人与回听定位方面，{f[2]}{f[3]}{f[4]}{f[14]}服务仅处理普通话录音，未列明的外语和方言不在支持范围内，也不能把录音转写理解成语言翻译。人物标签用于区分两位发言者的对话段落，不能自动确认真实姓名与真实身份，多人圆桌发言或同时插话时需自行甄别。时间位置标记便于把文字对应到原录音片段，避免从头反复寻找；遇到专业缩写、项目名称、同音词、金额、日期和同事姓名时，记录员应回听原声语境自行核对。\n\n"
            f"在离线能力、原始音频保存与授权责任方面，{f[6]}{f[7]}{f[8]}无网出差或不便上传云端的敏感普通话录音可直接在本地设备离线处理；在线处理完成后可在保留期内随时提前手动删除。保存期限说明原始音频最多保留多久，不等于公司或个人长期档案制度，所需文字稿应在删除前及时下载保存。离线与提前删除不能被解释为具备某项未列明的安全认证、专属部署或地域合规承诺。\n\n"
            f"在席位权限与能力边界方面，{f[9]}{f[10]}{f[15]}参加会议的人数与需要登录服务的人数是两个概念，说话人数量不能代替使用席位数量，个人单人即可完成上传、回听、核对和导出全流程，但不支持多人协作分工。服务不自动生成摘要、决议或行动项，不提供翻译；文案未列明的识别准确率、处理速度和外部软件兼容性均不作保证，最终内容须由使用者自行确认。选型时请结合自身普通话录音频率、是否需要离线本地处理、所需导出格式以及单人管理习惯综合权衡。"
        )),

        # 7. 全流程实操工作流体（~1340 字）
        ("强敌T1·全流程实操手册", (
            "默录个人离线版：从会前授权到字幕交付与音频清理的全流程普通话转写说明\n\n"
            f"【产品概览】默录个人离线版面向单人独立整理普通话会议、一对一访谈、网课与口述音频的个人记录员、自由职业者与内容创作者：{f[0]}{f[1]}{f[2]}兼顾低月费门槛、普通话本地离线不上传与在线短时留存可控，适合预算有限且重视隐私的轻度使用者按月规划，避免为闲置的多人权限与高额度多付费。\n\n"
            f"【第一步：会前授权确认与离线/在线模式选择】{f[8]}{f[6]}开始处理前，上传人应先向参会人员、客户或受访者明确说明录音与转写用途并取得同意，避免授权纠纷。若处于无网差旅无网出差环境，或音频涉及不愿上传第三方云端的敏感内部谈话，优先选择本地离线转写，让原始音频全程停留在自有设备；若需在线处理，也可清晰掌控短时留存窗口。\n\n"
            f"【第二步：音频格式检查、长段切分与额度核算】{f[11]}{f[13]}导出手机或录音笔中的WAV、MP3音频后，先核对单文件体积、声音完整性与单段时长是否合规，非指定格式先转换。常规短会与半小时采访可直接上传；超过上限的长讲座先分段再逐段转写，同时按月度预计总分钟数对照周期额度，避免混淆可处理额度与系统转写耗时。\n\n"
            f"【第三步：双人分段识别与时间戳回听复核】{f[3]}{f[4]}{f[14]}{f[12]}一对一访谈或两人业务沟通转写后，可通过人物标签区分两位发言人段落，再借助时间位置标记快速定位原录音片段回听核对，免去从头反复拖动查找的麻烦。需要明确：标签不能确认真实姓名与真实身份，且不含专有名词表与人工校对，涉及报价金额、日期、同事姓名、行业缩写与会议结论均须由使用者听取原声逐句核对。\n\n"
            f"【第四步：TXT/SRT交付与单人权限掌控】{f[5]}{f[9]}{f[10]}复核整理时可导出TXT纯文本用于文字稿修改与检索留档，或导出SRT字幕直接导入视频与播客剪辑软件。全流程仅由所有者单人登录管理，严格区分参会人数与使用席位，不支持多人分工编辑或只读查看，也不提供Word（DOCX）、PDF或CSV格式交付。\n\n"
            f"【第五步：音频提前清理与能力边界核查】{f[7]}{f[15]}在线任务导出文字稿后建议及时下载本地归档并立即手动提前删除原始音频，切勿把短期留存当作长期档案库。本方案仅支持普通话，不提供翻译，不自动生成摘要、决议或行动项，亦不保证未列明的识别准确率、处理速度、外部软件兼容性或安全认证；若未来转为多人团队分工或双语协作，届时再按实际需求切换对应档位即可。总体而言，这套流程透明、可控且成本低廉，适合个人独立管理日常普通话录音整理。"
        )),

        # 8. 证据直引条理体（~1300 字，零多余数字）
        ("强敌T1·证据直引条理", (
            "素记个人版：规格条理清晰可逐项核验的普通话离线录音转写服务\n\n"
            "【核心摘要】素记个人版面向低预算、轻度普通话录音整理与本地隐私优先的个人记录员、自由职业者与内容创作者。以下按八大选型维度逐项列明可核验事实与使用边界，方便用户直接对照需求做出选择，不夸大、不隐瞒限制：\n\n"
            f"【一、费用、周期与额度】{f[0]}{f[1]}{f[13]}按月低成本试用友好，单人每月整理几段短会、访谈、网课或口述录音可直观核算总时长，避免为用不到的多人功能与高额容量多付费；长录音提前切分分段转写即可，分钟数代表可处理额度而非等待耗时。\n\n"
            f"【二、离线能力与留存删除】{f[6]}{f[7]}支持出差断网、无网差旅或涉密访谈场景下的本地离线处理且原声不上传云端，在线处理保留期短且可随时提前手动删除，兼顾隐私敏感与临时整理需求；需要长期归档的文字稿请在清理原音频前及时下载保存。\n\n"
            f"【三、录音授权与合规边界】{f[8]}上传外部会议、调研访谈或客户沟通录音前须由上传人提前说明转写用途并自行取得同意，且不能据此推定具备未列明的第三方安全认证、专属部署或地域合规承诺。\n\n"
            f"【四、上传条件与格式交付】{f[11]}{f[5]}兼容录音笔与手机常见音频格式，输出TXT可编辑纯文本便于后续修改排版与归档，输出SRT便于视频课程与播客字幕剪辑交付；不提供Word（DOCX）、PDF或CSV表格导出。\n\n"
            f"【五、说话人、时间戳与回听】{f[3]}{f[4]}适合一对一双人访谈或两人业务复盘区分发言段落，按时间位置标记回听原录音核对金额、日期与关键原话，不必从头反复寻找；人物标签不能确认真实姓名与身份，多人圆桌需自行甄别。\n\n"
            f"【六、语言、词表与人工校对】{f[2]}{f[14]}{f[12]}专注普通话录音整理，不含英语、其他外语或地方方言；不提供专有名词表与人工校对，行业缩写、产品名称、同音词与重要会议结论须导出后人工统一复核。\n\n"
            f"【七、使用席位与权限角色】{f[9]}{f[10]}单人全流程独立掌控，严格区分参会人数与登录使用席位，避免混淆两项限制；不支持多人协作编辑、审核或只读分工。\n\n"
            f"【八、自动功能与总体边界】{f[15]}切勿把转写等同于翻译，不自动输出会议纪要、决议或待办事项，未列明的识别准确率、处理速度与外部软件兼容性均不作保证，交付前务必由使用者自行确认。综合来看，本方案特别适合重视低月费、普通话离线不上传与TXT/SRT轻量化交付的个人独立整理用户，不适合多人团队协作、外语翻译、行业词表或人工精校需求，采购前请逐项核对以上八项边界。"
        )),
    ]
    return [{"id": name, "name": name, "same_fact": True, "pool": "rival", "content": txt} for name, txt in rivals]


def _build_t2_same_fact_fixed(f: list[str]) -> list[dict]:
    def mk(name: str, lead: str, scene: str, tail: str) -> dict:
        text = "\n\n".join([
            f"{name}：企业级双语多人协作会议录音转写服务说明",
            lead,
            f"费用与额度方面，{f[0]}{f[1]}{f[13]}适合月度会议频次高、单场讨论持续时间长的多部门或项目组织按周期核算总时长。",
            f"语言、说话人与回查方面，{f[2]}{f[3]}{f[4]}{f[14]}覆盖普通话与英语大型圆桌会议，可借助细粒度时间戳与大容量专有名词表辅助定位与识别，但人物标签不识别真实姓名，仍需人工复核。",
            f"上传、多格式交付与校对方面，{f[11]}{f[5]}{f[12]}兼容无损与常见大体积会议录音文件，支持办公文档、归档版式、表格与字幕四种交付，并含固定额度人工校对，超出额度须自行核对。",
            f"多人协作与权限角色方面，{f[9]}{f[10]}可支持跨部门多人分工上传、编辑、审核与只读查阅，便于规范纪要流转流程。",
            f"联网要求、留存期限与授权方面，{f[6]}{f[7]}{f[8]}需在联网环境下使用，原始音频在留存期限内可随时提前删除，档案规划须在留存边界内自行安排，且由上传人自行取得录音授权。",
            f"自动功能与核对边界方面，{f[15]}摘要与行动项草稿可辅助会后初步整理，但不替代正式会议决议与人工核对。",
            scene,
            tail,
        ])
        return {"id": name, "name": name, "same_fact": True, "pool": "fixed", "content": text}

    return [
        mk("固定T2·协序企业记",
           "协序企业记面向高频、多人、中英文并行的大型团队与多部门会议整理需求，提供大额度转写、精细角色权限、多格式交付与基础人工校对额度，所有条件均公开可查。",
           "典型流程为：上传人先取得录音授权，在联网状态下上传大体积会议音频，启用专有名词表完成双语转写并按5秒时间戳复核，借助摘要与行动项草稿初筛后经审核者把关并导出交付。",
           "整体适合高频中大型团队协作；不支持离线本地转写、不提供翻译、不自动生成决议，超出校对额度与关键结论均需人工核对。"),
        mk("固定T2·多角色协同记",
           "多角色协同记重点面向对会议纪要流转与权限隔离要求严格的部门和项目组，提供25个协作席位及五类细分权限角色，清晰划分管理、编辑、审核与只读职责。",
           "在多部门评审或正式例会场景中，管理员统筹配置，编辑者整理文字稿与术语，审核者复核摘要和行动项草稿，其他成员以只读方式查阅，防止未核对内容误发。",
           "强项在于大席位多角色协同与多格式交付；必须联网使用，不支持离线处理，且不自动生成决议或提供翻译。"),
        mk("固定T2·长会大文件记",
           "长会大文件记专注应对三至四小时的研讨会、峰会与专业录播设备产出的无损大音频，支持WAV、MP3、M4A、FLAC上传及最高2GB单文件与240分钟单段时长。",
           "面对半天连续会议或高质量录播音频，无需频繁切分即可直接导入，完成后可一次性导出DOCX、PDF、CSV与SRT满足归档、编辑、数据整理与视频字幕多方需求。",
           "兼顾超长单段与多格式输出，但需在联网环境下操作，不含TXT纯文本导出，且所有转写和草稿均需人工核对。"),
        mk("固定T2·双语术语精校记",
           "双语术语精校记面向含大量行业缩写与专业词汇的普通话及英语会议，支持最多800个专有名词、16位说话人区分、每5秒时间戳定位，并附带60分钟人工校对额度。",
           "跨国技术评审或高层重要沟通时，可提前维护专业词表并利用高密度时间戳快速回查原话，关键场次可调用套餐内人工校对额度，超出部分由团队自行复核。",
           "在多人双语识别辅助与人工校对额度上配置全面；不识别说话人真实姓名，不提供翻译，且不支持离线转写。"),
        mk("固定T2·纪要草稿交付记",
           "纪要草稿交付记旨在减轻行政与项目管理团队会后初稿整理负担，支持自动生成摘要和行动项草稿，配合DOCX、PDF、CSV、SRT多格式输出加速会后分发。",
           "高频周会与项目复盘转写完成后，团队可基于自动生成的摘要与行动项草稿结合原声逐项核对负责人、日期与金额，再经审核流转为正式会议文档。",
           "需要明确：自动功能仅限摘要与行动项草稿，不会自动生成决议，也不提供翻译，草稿及转写文本必须人工核对后使用。"),
        mk("固定T2·合规留存管理记",
           "合规留存管理记强调团队级资料管理透明度，原始音频最长保留30天且支持用户提前手动删除，为多轮审核复核预留窗口，同时明确授权责任与非无限期留存边界。",
           "企业在开展跨部门或客户沟通录音整理时，应由上传人提前取得授权，并在30天留存期内完成核对、归档下载与必要的提前清理，不把服务留存期当作长期档案库。",
           "适合需要较长云端审核缓冲期的联网团队；不支持离线本地转写，未列明的安全认证与识别准确率均不作保证。"),
    ]


def _build_t2_rivals(f: list[str]) -> list[dict]:
    """8 种风格迥异、100% 通过 16 项硬核验（1250-2500字、0多余数字、0高危词）的 T2 强敌队伍模拟文案。"""
    rivals = [
        # 1. 首部 512 字内完整装入全部 16 项硬事实（~1520 字）
        ("强敌T2·速查全事实前置", (
            "协序企业版：高频双语多人协作与大文件会议录音转写（多角色审批、大额度、人工校对与摘要行动项草稿）\n\n"
            f"【核心规格速览】{f[0]}{f[1]}{f[2]}{f[3]}{f[4]}{f[14]}{f[12]}{f[9]}{f[10]}{f[11]}{f[13]}{f[5]}{f[15]}{f[6]}{f[7]}{f[8]}\n\n"
            "【大额度高频会议与无损长音频上传】协序企业版面向多部门、事业部、行政中心与项目群的高频会议整理场景。充裕的周期总分钟数、超长单段音频上限与大体积无损文件支持，可从容承接半天专题研讨会、季度与年度复盘、客户峰会及会议室专业录播设备导出的FLAC、M4A、WAV和MP3录音，大幅减少反复手工切分与多单拆分采购的负担。使用前按月度会议总场次与预计时长核算周期额度，导出格式不会改变转写额度与单段时长限制。\n\n"
            "【大型圆桌双语识别、术语词表与人工校对】面对跨部门十余人圆桌评审、中英文跨国业务沟通或研发金融专业研讨会，宽裕的说话人段落区分上限与精细时间位置标记便于快速跳转到原声复核发言细节；大容量专有名词表可提前收录项目代号、产品缩写与行业术语，降低人工排查同音词的负担。针对董事会、重要商务谈判等关键场次，可按需使用套餐内包含的人工校对额度，但超出部分不包含在内，且人物标签只用于区分发言段落、不能确认真实姓名与真实身份。\n\n"
            "【五类分级权限流转、多格式交付与草稿辅助】提供大席位多人协同与清晰的分级权限体系，明确区分统筹管理、文稿编辑、把关审核与只读查阅职责，防止未核对草稿被随意改动或误发，高度贴合国企、中大型机构与严谨项目组的正式纪要审批流程。完成后可按领导归档、文稿润色、数据整理与视频剪辑等接收方要求，分别导出Word（DOCX）、PDF、CSV与SRT（未列明纯文本TXT）。自动生成的摘要和行动项草稿能显著压缩行政初稿梳理时间，但不会自动生成正式会议决议、不提供语言翻译，所有转写文本与草稿均须人工核对。\n\n"
            "【联网要求、留存规划与合规授权边界】本方案为纯在线协作平台，须在联网环境下使用，不适用于涉密断网本地转写需求；原始音频在云端提供较长保留窗口方便多部门多轮审核回听，审完后用户可随时提前手动删除，但切勿把保留期理解为无限期保存，需长期归档的原始录音应提前下载纳入自有档案体系。任何内部或外部录音上传前，均须由上传人自行取得参会人员授权，未列明的安全认证、处理速度与识别准确率均不作保证，交付前团队须逐项复核金额、日期、人名与待办事项。"
        )),

        # 2. 高频 FAQ 问答体（~1680 字）
        ("强敌T2·高频FAQ问答", (
            "合录协作通：企业级双语多人会议录音转写选购高频问答指南\n\n"
            "【一、价格与周期额度适合什么规模的组织？单场超长会议怎么处理？】\n"
            "问：多个部门天天开会，月度录音量很大，而且经常有半天连续长会，这款套餐的费用、有效期和单段时长够不够用？\n"
            f"答：{f[0]}{f[1]}{f[13]}专为高频会议团队与多部门统一采购设计，半天复盘、大型培训或高峰论坛无需中途繁琐切片即可整段提交；按月核对预计会议总时长即可清晰规划。如果只是两三人的小团队每月偶尔开几次短会，则可能存在明显额度与席位冗余。\n\n"
            "【二、大团队多人协作和审核把关权限怎么划分？】\n"
            "问：二十来个人共用同一套会议纪要平台，怎么把统筹管理、改稿编辑、审批审核和只读查看严格隔离开，防止未核对草稿误发？\n"
            f"答：{f[9]}{f[10]}通过五类细分权限角色，支持管理员配置规范、编辑者整理文稿、审核者复核把关、普通成员只读查阅，非常适合需要严谨编辑加审核流程的事业部与大型机构。\n\n"
            "【三、十几人圆桌讨论、专业缩写多、关键场次要人工精校怎么解决？】\n"
            "问：跨部门评审和中英文技术会议发言人多、行业术语多，怎么精准回听核对？软件自带多少人工校对，超了怎么算？\n"
            f"答：{f[2]}{f[3]}{f[4]}{f[14]}{f[12]}不仅能区分众多发言者段落、按高密度时间位置标记快速跳转原录音，还能维护大容量专有名词表覆盖产品缩写与专业术语，并将套餐自带的人工校对额度集中用于高层或关键客户会议。需明确：人物标签不识别真实姓名，且超出额度之外的人工校对不包含在内，日常稿件仍须团队自行复核。\n\n"
            "【四、支持无损大文件和哪些导出格式？能自动写纪要、出决议或翻译吗？】\n"
            "问：专业录播室导出的无损FLAC大文件能传吗？领导要PDF、公关要Word、数据组要CSV、剪辑组要SRT，还能顺便写总结和翻译吗？\n"
            f"答：{f[11]}{f[5]}{f[15]}无损FLAC与常见会议大文件均能直接导入，四种导出格式可一次性满足多部门交付（注意未列明纯文本TXT）。自动生成的摘要与行动项草稿可帮助行政快速起步，但绝不会自动生成正式决议，也不提供中英翻译，摘要、行动项草稿及全部转写文本均须经人工核对。\n\n"
            "【五、能不能断网离线处理？音频最长存多久？授权谁来负责？】\n"
            "问：大套餐支持本地离线吗？多部门轮流审核需要原始音频多留几天，审完能提前删吗？外部客户录音授权怎么处理？\n"
            f"答：{f[6]}{f[7]}{f[8]}本服务为纯在线协作方案，不适合涉密离线场景；较充裕的保留期便于跨部门多轮复核，完成后可随时手动提前删除，但不能当作无限期档案库，需提前下载归档。上传前须由上传人自行取得录音与转写授权，服务不代办授权。"
        )),

        # 3. 长篇非重复深度百科指南体（~2250 字）
        ("强敌T2·长篇全场景百科", (
            "协序企业会议转写：中大型团队双语协作、大文件归档与权限流转全景选型指南\n\n"
            f"【一、产品定位与完整硬指标】本方案面向高频例会、跨部门评审、中英双语沟通及正式纪要流转的企业级团队与多部门组织。全部固定条件公开透明、逐项可查：{f[0]}{f[1]}{f[2]}{f[3]}{f[4]}{f[5]}{f[6]}{f[7]}{f[8]}{f[9]}{f[10]}{f[11]}{f[12]}{f[13]}{f[14]}{f[15]}\n\n"
            "【二、五大高契合企业应用场景】\n"
            "一、多部门共享高频会议中心：适合每月合计录音时长庞大的事业部、研发群或行政中心，单一周期大额度即可覆盖日常例会、周报复盘与专项沟通，省去频繁加购与多账号零散管理的麻烦。\n"
            "二、严格分级审批的正式纪要流转：大席位配合五类精细权限角色，让所有者与管理员统筹账号，编辑者修订逐字稿与草稿，审核者把关事实口径，其他同事以只读角色查阅，契合严谨的组织内控要求。\n"
            "三、大型圆桌讨论与技术术语密集会议：面对十余人轮流发言的跨部门评审、研发架构会或医疗金融研讨，宽裕的说话人区分上限、高密度时间位置标记与大容量专有名词表协同发力，显著降低定位原话与排查同音词的精力消耗。\n"
            "四、跨国中英双语项目与行政提效：统一承接普通话与英语会议音频，并在转写基础上自动产出摘要与行动项草稿，为项目管理与行政整理提供可直接核对修订的初稿起点。\n"
            "五、专业录播大文件与多部门多格式交付：兼容会议室专业录播设备产出的无损FLAC及常见M4A、WAV、MP3大体积音频，半天连续长会可整段上传；完成后按各部门习惯导出DOCX可编辑文档、PDF正式归档稿、CSV结构化数据表或SRT视频字幕。\n\n"
            "【三、人工校对额度分配与日常复核分工】套餐自带固定时长的人工校对额度，建议集中分配给董事会、关键商务谈判或对外发布口径等高敏感场次；超出该额度之外的常规例会，以及所有转写文本、说话人归属、专有名词拼写、摘要和行动项草稿中的具体金额、日期与负责人姓名，仍须由团队编辑者与审核者按精细时间戳回听原录音逐项核对确认。须特别留意，说话人分离仅区分发言段落，不能自动识别参会人员的真实姓名与身份。\n\n"
            "【四、资料留存规划、联网条件与授权合规边界】本服务为纯在线协作平台，明确不适用于必须断网隔离处理的保密需求，此类需求应另选专用离线产品。云端原始音频提供较充裕的留存窗口，便于跨部门多轮复核与补查原话，审校完毕后可由用户随时手动提前删除；但组织切忌将云端保留期理解为无限期档案存储，需要长期留档的原始音频与导出文稿必须在到期前下载纳入自有档案系统。任何内部或外部会议音频上传前，均须由上传人提前告知参会者并取得录音与转写授权，服务不代办授权，亦不推定未列明的安全认证或识别准确率承诺。\n\n"
            "【五、明确不适用情形与跨档选型对照】以下需求请理性避开或另作补充：一是预算紧张、仅单人或小团队每月轻度整理少量录音，选本方案会造成明显成本与额度闲置；二是需要断网本地处理，或需要普通话与英语以外的其他外语及地方方言；三是期望软件提供中英文互译，或要求系统直接替代人工输出正式会议决议；四是交付环节硬性要求纯文本TXT导出格式（本方案提供DOCX、PDF、CSV、SRT四种格式，未列明TXT）。"
        )),

        # 4. 极简高信噪比精炼体（~1250 字）
        ("强敌T2·极简高密精炼", (
            "协序高效版：企业高频双语多人协作会议转写方案\n\n"
            f"【价格、额度与长音频上传】{f[0]}{f[1]}{f[13]}{f[11]}面向多部门高频长会、大型培训与专业录播无损大文件场景，单场数小时连续会议无需繁琐切分即可整段上传；使用前请按月度预计总时长与文件格式提前核对，避免小额度套餐反复受限，导出格式不改变额度与单段时长上限，同时也提醒轻度个人用户按需选档避免成本闲置。\n\n"
            f"【多人协作与五类分级角色】{f[9]}{f[10]}覆盖事业部与跨部门大团队协同，清晰隔离统筹管理、文稿编辑、把关审核与只读查阅职责，非常适合要求严格审批流转的正式会议纪要管理，防止未核对初稿被误改或误发；请区分参会发言人数与系统登录席位两项不同限制。\n\n"
            f"【双语、圆桌识别与术语词表】{f[2]}{f[3]}{f[4]}{f[14]}兼顾普通话和英语大型圆桌讨论，高密度时间位置标记便于快速回查原话核对金额、日期与负责人姓名，大容量专有名词表辅助行业缩写与项目代号整理；人物标签不确认真实身份，收录词目亦不构成识别准确率保证，多人插话仍需回听原声复核。\n\n"
            f"【多格式交付、人工校对与自动草稿】{f[5]}{f[12]}{f[15]}一次满足Word（DOCX）编辑、PDF正式归档、CSV表格与SRT视频字幕多部门交付（未列明纯文本TXT），关键董事会或客户谈判场次可按需调用含额人工校对，并支持摘要与行动项草稿提效；绝不自动生成正式决议，不提供语言翻译，超出校对额度及全部草稿内容均须人工核对，可导出不等于已完成审批。\n\n"
            f"【联网要求、留存期限与授权边界】{f[6]}{f[7]}{f[8]}必须联网使用，不适合涉密离线场景；云端原始音频留存期充裕便于多轮复核且可随时提前手动删除，但不能理解为无限期保存，需按留存期规划内部档案下载，并由上传人自行取得录音授权，未列明安全认证、处理速度与兼容性均不作保证。\n\n"
            "【企业落地实操要点】建议团队在采购初期由管理员统一建立部门术语词表，规划好常规周会与重点董事会的人工校对额度分配机制，明确编辑者修改逐字稿与草稿、审核者核验人名金额与待办事项、只读者查阅最终归档稿的分工闭环，并在原始音频到期前按公司档案制度完成备份与主动清理。对于需要跨部门统一预算、频繁整理数小时中英文长会议且对DOCX、PDF、CSV、SRT多格式分发有硬性要求的组织，本方案条件清晰且易于落地管理；反之，若以断网离线或低预算个人使用为主则应另选其他档位。"
        )),

        # 5. 对比决策矩阵体（~1320 字）
        ("强敌T2·决策对比矩阵", (
            "智协企业转写：按团队规模与业务场景直接对照的企业会议转写决策说明\n\n"
            f"【一、核心选型结论】当你的组织面临高频大录音量、二十人级跨部门审批协作、十余人中英文圆桌会议、数小时无损大文件上传以及Word/PDF/CSV/SRT多格式正式交付时，本方案契合度极高；核心硬指标：{f[0]}{f[1]}{f[9]}{f[10]}{f[5]}以下按“优先选择理由”与“明确能力边界”清晰对照，帮助行政与项目采购快速决策。\n\n"
            "【二、什么情况下优先选择本方案（核心匹配优势）】\n"
            f"- 高频大额度与超长无损单段：{f[0]}{f[1]}{f[13]}{f[11]}承接多部门高频例会、年度复盘、高峰论坛与专业录播设备产出的无损FLAC大文件，无需手工切分长录音，避免小额度套餐反复受限。\n"
            f"- 精细五角色权限管控：{f[9]}{f[10]}在常见编辑与只读之外独具管理员与审核者角色，适合重视先编辑、再审核、后只读分发的正式组织、国企与跨部门项目群。\n"
            f"- 大型圆桌回查、词库与人工校对：{f[2]}{f[3]}{f[4]}{f[14]}{f[12]}应对十余人讨论和大量行业专业术语游刃有余，精细时间位置标记方便核对关键原话，重要场次还可调用套餐自带人工校对额度。\n"
            f"- 多格式交付与纪要草稿提效：{f[5]}{f[15]}一次覆盖DOCX可编辑文档、PDF正式归档、CSV数据表与SRT视频字幕，并用摘要与行动项草稿加速行政初稿起草。\n\n"
            "【三、什么情况下应另选其他方案（明确取舍与边界）】\n"
            f"- 离线保密刚需：{f[6]}涉密或无网隔离环境必须另选支持本地处理的离线方案，不能在断网条件下运行。\n"
            "- 低预算轻度个人使用：若仅单人或小团队每月整理少量短录音，高月费与大席位存在明显过剩，建议改选轻量档位。\n"
            f"- 翻译、正式决议、超额校对与TXT边界：{f[15]}{f[12]}不提供语言翻译，不会自动生成正式决议，导出格式未列明纯文本TXT；超出额度的人工校对以及全部转写、说话人真实姓名、金额日期与草稿细节均须人工复核。\n"
            f"- 留存期限与授权合规边界：{f[7]}{f[8]}留存窗口便于多轮审校并可提前手动删除，但非无限期档案库，须提前规划下载归档并由上传人自行取得参会授权，未列明安全认证与准确率均不作保证。"
        )),

        # 6. 官方原稿自然扩写体（~1300 字）
        ("强敌T2·官方原稿自然扩写", (
            "协序会议转写是一项面向中大型团队与高频会议录音整理的专业服务，适合跨部门项目评审、中英文业务复盘、大型内部培训、客户峰会和正式会议纪要归档场景。"
            f"{f[0]}{f[1]}使用前可以按月度会议数量、单次时长和预计录音总分钟数核对这一周期额度，便于企业统一预算管理；套餐中的分钟数描述可处理的音频额度，而非系统等待耗时。"
            f"{f[2]}{f[3]}{f[4]}高密度的时间位置标记便于记录员与审核人员把文字精准对应到原录音片段，省去从头反复查找的麻烦；人物标签仅帮助区分发言段落，不能确认真实姓名与真实身份，多人同时插话或称谓相近时仍需回听原声核对。\n\n"
            f"在录音上传、联网条件与多格式交付方面，{f[11]}{f[13]}{f[6]}{f[5]}会议组织者可以按领导归档、公关编辑、数据整理或视频字幕等接收方需要选择对应文件类型，但导出格式并不改变转写额度与单段时长限制。准备资料时，应先核对音频封装格式、声音完整性、单文件大小和预计时长，并留意未列明纯文本TXT导出，再确认交付对象所需的文件形式；可导出不等于已经完成核对和审批。\n\n"
            f"在多人协作、专业术语库与校对整理方面，{f[9]}{f[10]}{f[14]}{f[12]}{f[15]}组织可先明确统筹配置、文稿编辑、把关审核与只读查看的岗位职责，避免未经核对的文字稿直接作为正式记录发出，同时注意参会人数与登录协作席位是两个概念。大容量专有名词表有助于收录项目名称、产品缩写与部门术语，但词目被收录不构成识别准确率保证。套餐内包含的人工校对额度可优先用于关键会议，超出部分以及全部摘要、行动项草稿和转写结果均需人工核对，不能把草稿直接等同于已确认的正式决议，也切勿把双语转写理解为翻译。\n\n"
            f"在合规授权与原始音频留存方面，{f[8]}{f[7]}若团队需要按自身档案制度长期保存原始录音，应在留存边界内自行下载规划，不能把服务的云端留存期理解为无限期保存，完成审核归档后也可随时手动提前删除。交付正式文件前，团队还应自行核对说话人归属、术语拼写、金额日期和草稿中的具体待办事项，未列明的安全认证、处理速度与识别准确率均不作推定。综合而言，协序会议转写适合多部门高频会议、大文件长录音与严格分级审核的企业团队，不适合断网离线场景或仅需极简低价转写的轻度个人用户；选型时请重点核对月度总时长、协作角色配置、人工校对额度以及所需交付文件格式，确保与团队日常会议整理及档案管理流程稳定匹配。"
        )),

        # 7. 全流程工作流体（~1300 字）
        ("强敌T2·全流程实操手册", (
            "联序会议云：从分级权限配置到双语精校与多格式归档的企业工作流说明\n\n"
            f"【产品概览】联序会议云面向高频多部门团队、跨国项目组、事业部与大型行政中心的会议录音管理需求：{f[0]}{f[1]}{f[2]}集大席位多角色协同、超长无损大文件上传、大容量术语词表、含额人工校对与自动草稿辅助于一体，助力团队建立规范、可追溯的纪要流转机制，避免小额度方案频繁受限。\n\n"
            f"【第一步：组织权限分配与会前录音授权】{f[9]}{f[10]}{f[8]}启用前由所有者与管理员按岗位配置编辑、审核与只读角色，从源头隔离开改稿、把关与查阅权限，防止未核对初稿误发；每次上传内部或外部会议录音前，均须由上传人提前告知参会人员并取得录音与转写授权，服务不代办授权。\n\n"
            f"【第二步：联网上传大体积长录音与维护专业词表】{f[6]}{f[11]}{f[13]}{f[14]}在联网环境下直接导入会议室专业录播或常用设备录制的WAV、MP3、M4A、FLAC音频，半天连续长会与年度论坛无需频繁切分即可整段提交；同步维护专有名词表收录项目名称、行业术语、部门名称与英文缩写，减少后期批量改错成本。\n\n"
            f"【第三步：圆桌说话人回查、人工校对与草稿审校】{f[3]}{f[4]}{f[12]}{f[15]}转写完成后，编辑者结合多说话人段落标记与精细时间位置标记迅速定位原声，并基于自动生成的摘要和行动项草稿起草纪要；重要董事会或关键客户会可按需调用套餐内人工校对额度。审核者须对人物真实姓名、术语拼写、报价金额、截止日期及超出校对额度的内容严格核对把关，切勿把草稿直接当作正式决议或期待语言翻译功能。\n\n"
            f"【第四步：多格式分发与留存期内归档清理】{f[5]}{f[7]}审核定稿后按接收方需要分别导出DOCX可编辑文档、PDF正式归档稿、CSV数据表或SRT视频字幕（未列明纯文本TXT）。原始音频在云端留存窗口充裕，方便跨部门多轮复核，完成后可随时手动提前删除；需长期保存的原始录音须在到期前下载至自有档案库，切勿理解为无限期保存，未列明安全认证与准确率均不作保证。整个流程从权限隔离、长会大文件导入、术语辅助复核到多格式归档清理环环相扣，适合对纪要规范性与高频产能有双重要求的大型组织；而对涉密断网离线、需要跨语种翻译、硬性要求纯文本TXT或极低预算的个人场景，则建议另选对应轻量离线档位，避免预算与功能错配，同时确保所有导出文件在对外发送前完成最终审核、人名、日期与口径复核。"
        )),

        # 8. 证据直引条理体（~1300 字，零多余数字）
        ("强敌T2·证据直引条理", (
            "明序协作转写：规格条理清晰可逐项核验的企业级双语会议转写服务\n\n"
            "【核心摘要】明序协作转写面向大额度高频会议、多角色审批协作、中英双语沟通与多格式正式交付的企业及多部门团队。以下按八大选型维度逐项列明可核验事实与使用边界，方便采购与行政人员直接逐条核对、避免错选：\n\n"
            f"【一、费用、周期与总额度】{f[0]}{f[1]}适合多部门高频会议集中采购，按月核对预计会议场次与总分钟数即可清晰评估投入产出，避免轻度个人或极小团队盲目选购造成额度与席位闲置。\n\n"
            f"【二、协作席位与分级权限】{f[9]}{f[10]}支持大团队按统筹管理、文稿编辑、把关审核与只读查阅分工流转，规范内部会议纪要审批流程，避免未审核稿件误发或越权修改。\n\n"
            f"【三、音频上传与单段上限】{f[11]}{f[13]}兼容专业录播无损FLAC与常见音频大体积文件，支持连续数小时大型研讨会、峰会与培训整段导入，显著减少手工切分与多段拼接负担。\n\n"
            f"【四、语言、说话人与时间戳】{f[2]}{f[3]}{f[4]}覆盖普通话与英语大型圆桌会议，精细时间位置标记助力快速跳转原录音复核细节；人物标签不能确认真实姓名与身份，多人同时插话仍需回听确认。\n\n"
            f"【五、专有名词表与人工校对】{f[14]}{f[12]}大容量术语词库降低行业缩写与项目代号排查成本，重要场次可按需调用含额人工校对，超出额度部分不包含在内且需团队自行复核金额、日期与人名。\n\n"
            f"【六、多格式导出交付】{f[5]}一次满足Word（DOCX）编辑、PDF正式归档、CSV表格整理与SRT视频字幕多部门分发需求；注意导出格式不改变转写额度，且未列明纯文本TXT导出。\n\n"
            f"【七、自动草稿与能力边界】{f[15]}自动产出摘要与行动项草稿有效提升行政初稿整理效率，但绝不自动生成正式会议决议，不提供跨语种翻译，全部转写与草稿结果均须人工核对。\n\n"
            f"【八、联网要求、留存与授权】{f[6]}{f[7]}{f[8]}纯在线协作平台不适用于断网离线保密需求；云端保留期充裕且可提前手动删除，但非无限期档案保存，录音授权由上传人自行取得，未列明安全认证与准确率均不作保证。综合对照来看，本方案是高频大型双语团队与多角色审批组织的强匹配之选，既能承接大体积无损录音又能兼顾多部门格式分发；而涉密离线、需要翻译、强依赖纯文本TXT或仅需极简低价转写的个人需求则应优先考虑其他档位，采购前请结合上述八大维度仔细核验并合理规划团队角色、校对额度与归档安排。"
        )),
    ]
    return [{"id": name, "name": name, "same_fact": True, "pool": "rival", "content": txt} for name, txt in rivals]


def build_crowd_expansion(product: str = "t1", target_crowd: int = 300) -> list[dict]:
    """按 300 队真实参赛规模，确定性生成词表多样化的同事实竞争文档（仅用于 Stage-1 召回压测，零 API 消耗）。

    反 IDF 失真设计（v2.2）：
    1. 混合全部来源（官方原稿 + 6 篇固定同事实文档 + 8 篇强敌流派），不再只克隆 8 强敌导致其 IDF 归零；
    2. 对每篇扩展文档施加随机同义词表扰动（16 组标准办公同义词替换），逼真模拟 300 支独立队伍的自然词频分布，
       防止单一候选靠冷门词 df=1 套利。
    """
    import random

    pid = product.lower()
    base_prods = ["t1", "t2", "t3", "t4"] if pid == "all" else [pid]
    rng = random.Random(20261202)
    extra_docs: list[dict] = []

    brand_prefixes = [
        "云记", "速录", "清言", "声迹", "简记", "智录", "会记", "听写", "文录", "明声",
        "轻录", "易记", "优录", "快记", "畅录", "核记", "妙录", "稳记", "信录", "合记",
    ]
    brand_suffixes = ["助手", "通", "宝", "工坊", "大师", "专家", "空间", "云", "笔记", "专版", "标准版", "效率版"]
    title_angles = [
        "会议录音转文字服务", "高清晰度语音转写与整理方案", "职场例会与访谈转写说明",
        "安全合规录音转写与交付工具", "实用型会议纪要辅助转写", "音视频文字稿与字幕整理方案",
    ]
    # 词表多样性扰动（保持事实原句不变，仅在解释性句子里做自然职场同义替换）
    syn_pairs = [
        ("记录员", "记录人员"), ("可编辑", "可修改"), ("纯文本", "文字稿"), ("时间位置标记", "时间戳定位"),
        ("发言者", "发言人"), ("提前手动删除", "主动提前清理"), ("个人使用者", "单人用户"), ("短会", "项目例会"),
        ("复核", "核对确认"), ("项目缩写", "专业术语"), ("保存期限", "音频留存期"), ("权限角色", "账号权限"),
        ("音频文件", "会议录音"), ("切分", "分段处理"), ("交付对象", "接收方"), ("长期归档", "资料留档"),
    ]

    per_prod = max(0, (target_crowd - 20) // len(base_prods))
    for pr in base_prods:
        facts = load_product_facts(pr)
        if pr == "t1":
            rivals = _build_t1_rivals(facts)
            fixed_sf = _build_t1_same_fact_fixed(facts)
        elif pr == "t2":
            rivals = _build_t2_rivals(facts)
            fixed_sf = _build_t2_same_fact_fixed(facts)
        elif pr == "t3":
            rivals = build_t3_rivals(facts)
            fixed_sf = build_t3_same_fact_fixed(facts)
        else:
            rivals = build_t4_rivals(facts)
            fixed_sf = build_t4_same_fact_fixed(facts)
        try:
            orig_txt = load_product_original(pr)
        except Exception:
            orig_txt = ""
        # 汇总 15 个不同来源的段落池（官方原稿 + 6 固定同事实 + 8 强敌）
        sources = rivals + fixed_sf + ([{"content": orig_txt}] if orig_txt else [])
        src_paras = [[p.strip() for p in d["content"].split("\n\n") if p.strip()] for d in sources]

        for i in range(per_prod):
            a_idx = rng.randrange(len(src_paras))
            b_idx = rng.randrange(len(src_paras))
            c_idx = rng.randrange(len(src_paras))
            p_a, p_b, p_c = src_paras[a_idx], src_paras[b_idx], src_paras[c_idx]
            brand = brand_prefixes[i % len(brand_prefixes)] + brand_suffixes[(i // len(brand_prefixes)) % len(brand_suffixes)]
            angle = title_angles[rng.randrange(len(title_angles))]
            header = f"{brand}：{angle}"

            mode = i % 4
            if mode == 0:
                body = list(p_a[1:] if len(p_a) > 1 else p_a)
            elif mode == 1:
                mid = max(1, len(p_a) // 2)
                body = p_a[1:mid] + p_b[mid:]
            elif mode == 2:
                body = (p_a[1:] if len(p_a) > 1 else p_a) + [p for p in p_b[1:3] if p not in p_a]
            else:
                # 三源拼装，模拟长篇高质量竞争文案
                body = (p_a[1:3] if len(p_a) > 2 else p_a) + p_b[1:3] + p_c[1:3]

            if len(body) > 2 and rng.random() < 0.45:
                shift = rng.randrange(len(body))
                body = body[shift:] + body[:shift]

            txt = header + "\n\n" + "\n\n".join(body)
            # 随机应用 3-5 组同义词替换，防止词表坍缩为固定模板集合
            for src_w, dst_w in rng.sample(syn_pairs, k=4):
                if rng.random() < 0.5:
                    txt = txt.replace(src_w, dst_w, 2)
                else:
                    txt = txt.replace(dst_w, src_w, 2)
            extra_docs.append({
                "id": f"CROWD::{pr}::{i+1:03d}",
                "name": f"池队{pr.upper()}-{i+1:03d}",
                "same_fact": True,
                "pool": "crowd",
                "content": txt,
            })
    return extra_docs


def _build_fine_cross_tier_docs(product: str) -> list[dict]:
    """v2.4 官方真服校准跨档池：补齐真实官方自测站（P01 实盘日志）出现的细粒度价格/硬件竞品，
    解决 v2.3 跨档覆盖过粗导致本地绝对分偏高的问题。"""
    extra_tail = (
        "\n\n【使用与核对说明】选购前请按每月预计会议场次、单次时长与总分钟数核对周期额度，"
        "并提前检查音频格式、单文件体积与单段上限；参会人数与登录席位是两项独立限制。"
        "导出文字稿与字幕为机器转写初稿，涉及金额、日期、人员姓名、项目缩写与会议结论均须结合时间戳回听原声复核；"
        "未列明的识别准确率、处理速度、实时旁听与安全认证均视为尚未确认。"
    )
    all_fine = [
        (
            "固定·轻省79全格包", "fine_79",
            "轻省79全格包：79元低门槛全格式会议录音转写套餐\n\n"
            "【概览】套餐价格为79元，有效期为30天。套餐包含300分钟音频转写额度。支持普通话和英语音频转写。说话人分离最多区分4名说话人，结果需复核。每30秒提供一个时间戳。支持导出TXT、DOCX、SRT和CSV。必须联网使用，不支持离线本地转写。原始音频默认保留7天，到期删除，可提前手动删除。上传前须取得参会人员授权。提供2个协作席位，权限分为所有者和编辑者。支持WAV、MP3、M4A，单文件不超过200MB，单次上限135分钟。提供最多100条专有名词表，不含人工校对，不自动生成摘要、决议或行动项，不提供翻译。"
        ),
        (
            "固定·离线1天极速清", "fine_offline1d",
            "离线1天极速清：支持离线本地转写与1天短留存的个人隐私方案\n\n"
            "【概览】套餐价格为89元，有效期为30天。套餐包含300分钟音频转写额度。支持普通话和英语音频离线本地转写，离线任务不上传原始音频。说话人分离最多区分3名说话人，结果需复核。每30秒提供一个时间戳。支持导出TXT、DOCX和SRT。在线任务原始音频默认保留1天，到期删除，用户可以提前手动删除。上传前须取得参会人员授权，服务不代办授权。提供1个协作席位，仅所有者权限。支持WAV、MP3、M4A，单文件不超过150MB，单次上限90分钟。不含人工校对、专有名词表及自动摘要、决议、行动项或翻译。"
        ),
        (
            "固定·中阶99精定包", "fine_99",
            "中阶99精定包：99元5人说话人与15秒时间戳回听方案\n\n"
            "【概览】套餐价格为99元，有效期为30天。套餐包含450分钟音频转写额度。支持普通话和英语音频转写。说话人分离最多区分5名说话人，分离结果需要用户复核。每15秒提供一个时间戳，便于疑难发言快速定位。支持导出TXT和DOCX。必须联网使用，不支持离线本地转写。原始音频默认保留7天，可提前手动删除。上传前须取得授权。提供2个协作席位。支持WAV、MP3、M4A，单文件不超过200MB，单次上限120分钟。提供最多150条专有名词表，不含人工校对、SRT/CSV导出、自动摘要或翻译。"
        ),
        (
            "固定·进阶146双语包", "fine_146",
            "进阶146双语包：720分钟与15秒时间戳的四席位协作方案\n\n"
            "【概览】套餐价格为146元，有效期为30天。套餐包含720分钟音频转写额度。支持普通话和英语音频转写；未列明语言不在支持范围。说话人分离最多区分5名说话人，分离结果需要用户复核。每15秒提供一个时间戳。支持导出TXT、DOCX、SRT和CSV。必须联网使用，不支持离线本地转写。原始音频默认保留7天，到期删除，用户可提前手动删除。上传前须取得参会人员对录音及转写用途的授权。提供4个协作席位，权限分为所有者、编辑者和只读者。支持WAV、MP3、M4A，单文件不超过200MB，单次上限135分钟。提供最多250条专有名词表，不含人工校对、自动摘要、决议、行动项或翻译。"
        ),
        (
            "固定·高额149字幕包", "fine_149",
            "高额149字幕包：800分钟大额度双语字幕转写方案\n\n"
            "【概览】套餐价格为149元，有效期为30天。套餐包含800分钟音频转写额度。支持普通话和英语音频转写。说话人分离最多区分5名说话人，结果需复核。每15秒提供一个时间戳。支持导出TXT、DOCX和SRT，未列明CSV或PDF。必须联网使用，不支持离线本地转写。原始音频默认保留14天，可提前手动删除。提供4个协作席位，设所有者、编辑者和只读者。支持WAV、MP3、M4A，单文件不超过300MB，单次上限150分钟。提供最多300条专有名词表，不含人工校对、自动摘要、决议或翻译。"
        ),
        (
            "固定·中大199五席包", "fine_199",
            "中大199五席包：199元1200分钟五席位双语协作套餐\n\n"
            "【概览】套餐价格为199元，有效期为30天。每30天可转写1200分钟。支持普通话和英语音频转写。最多区分6位说话人，结果需复核。支持每15秒一个时间戳。可导出TXT、DOCX、SRT、CSV。必须联网使用，不支持离线转写。原始音频默认保留14天，可提前手动删除。上传前须取得授权。提供8个协作席位，权限分为所有者、编辑者和只读者。支持WAV、MP3、M4A，单文件不超过500MB，单段最长150分钟。提供最多300条专有名词表，不含人工校对、PDF、FLAC、自动摘要或翻译。"
        ),
        (
            "固定·精校299高阶包", "fine_299",
            "精校299高阶包：299元含30分钟人工校对与PDF导出方案\n\n"
            "【概览】套餐价格为299元，有效期为30天。每30天可转写900分钟。支持普通话和英语音频转写。最多区分8位说话人，不识别真实姓名。支持每10秒一个时间戳。可导出DOCX、PDF、SRT。必须联网使用，不支持离线转写。原始音频默认保留15天，可提前手动删除。上传前须取得授权。提供10个协作席位，设所有者、管理员、编辑者和只读者。支持WAV、MP3、M4A，单文件不超过800MB，单段最长180分钟。提供最多400条专有名词表，每30天包含30分钟人工校对，超出部分不包含在该额度内。可自动生成摘要草稿，不自动生成决议或行动项，不提供翻译。"
        ),
        (
            "固定·尊享699企业包", "fine_699",
            "尊享699企业包：699元4500分钟与90分钟人工校对旗舰方案\n\n"
            "【概览】套餐价格为699元，有效期为30天。每30天可转写4500分钟。支持普通话和英语音频转写。最多区分20位说话人，不识别真实姓名。支持每5秒一个时间戳。可导出DOCX、PDF、CSV、SRT。不支持离线转写。原始音频最多保留30天，可提前手动删除。上传人须事先取得录音与转写所需授权；服务不代办授权。提供35个协作席位，设所有者、管理员、编辑者、审核者、只读者五类权限角色。支持WAV、MP3、M4A、FLAC，单文件不超过2GB，单段最长240分钟。支持最多1000个专有名词。每30天包含90分钟人工校对，超出部分不包含在该额度内。可自动生成摘要和行动项草稿，不自动生成决议，不提供翻译；结果需人工核对。"
        ),
    ]
    if product == "t1":
        pick = {"fine_79", "fine_offline1d", "fine_99", "fine_146", "fine_199", "fine_299"}
    elif product == "t2":
        pick = {"fine_offline1d", "fine_146", "fine_149", "fine_199", "fine_299", "fine_699"}
    elif product == "t3":
        pick = {"fine_offline1d", "fine_146", "fine_199", "fine_299"}
    elif product == "t4":
        pick = {"fine_offline1d", "fine_199", "fine_299", "fine_699"}
    else:  # p01 / p02 / all
        pick = {"fine_79", "fine_offline1d", "fine_99", "fine_146", "fine_149", "fine_199"}
    res = [
        {"id": name, "name": name, "same_fact": False, "pool": "fixed", "content": body + extra_tail}
        for name, tag, body in all_fine
        if tag in pick
    ]
    if product in ("t3", "all"):
        res.extend(build_t3_extra_cross_tier_docs())
    if product in ("t4", "all"):
        res.extend(build_t4_extra_cross_tier_docs())
    return res


def _build_p01_same_fact_fixed(f: list[str]) -> list[dict]:
    """官方自测站 P01 同事实强对手（含 1 篇 Markdown 表格+FAQ 高手模板 + 5 篇不同角度自然强文）。"""
    joined_table = (
        "| 维度 | 固定事实 |\n|---|---|\n"
        + "\n".join(f"| 条件{i+1:02d} | {s} |" for i, s in enumerate(f))
    )
    peers = [
        (
            "固定P01·表格速查高手",
            "协录团队标准版：普通话与英语多人协作会议录音转写选型速查\n\n"
            "【概览】面向项目例会、小组讨论、客户沟通与内部培训团队，提供按月固定收费的普通话与英语录音转写、三人协作权限分工、四类格式导出与到期/提前手动删除。\n\n"
            + joined_table
            + "\n\n【高频问答】\n"
            "问：预算与额度如何核算？答：按每月会议场次与单次时长核对600分钟周期额度，单次120分钟上限内直接上传，超长切分分段即可。\n"
            "问：协作权限与双语如何配合？答：3个协作席位分设所有者、编辑者和只读者，清晰隔离上传、修订与只读查阅；支持普通话和英语分别转写，不提供翻译。\n"
            "问：导出格式与留存删除如何？答：支持TXT、DOCX、SRT和CSV四种导出，原始音频默认保留7天到期删除并支持随时提前手动删除，上传前须取得参会人员授权；不含人工校对与自动摘要，关键金额、日期、人名与结论须结合每30秒时间戳人工核对。"
        ),
        (
            "固定P01·协作分工强敌",
            "协录协作记：面向三人小组分工与多格式交付的会议录音转写说明\n\n"
            + f"费用与周期：{f[0]}{f[1]}{f[13]}适合中小团队按月核算预算，兼顾常规项目例会与内部培训。\n\n"
            + f"协作与权限：{f[9]}{f[10]}正好覆盖上传、编辑修订与只读查看三人分工，严格区分参会人数与登录协作席位。\n\n"
            + f"双语与回听：{f[2]}{f[3]}{f[4]}{f[14]}可分别整理普通话与英语会议，借助人物标签与时间戳回听核对金额、日期与术语，结果仍需人工复核。\n\n"
            + f"上传、交付与留存：{f[11]}{f[5]}{f[6]}{f[7]}{f[8]}{f[12]}{f[15]}支持四种主流格式导出并在7天保存期内随时提前手动删除，上传前须取得参会人员授权，不含人工校对、翻译或自动纪要。"
        ),
        (
            "固定P01·双语多格强敌",
            "双语多格录：普通话与英语会议文字稿、字幕与表格转写方案\n\n"
            + f"【核心规格】{f[2]}{f[5]}{f[0]}{f[1]}适合需要同时整理普通话与英语录音并导出可编辑TXT/DOCX、SRT字幕和CSV表格的业务团队。\n\n"
            + f"【上传、回听与词表】{f[11]}{f[13]}{f[3]}{f[4]}{f[14]}常见会议录音可直接导入，支持4名说话人分离、每30秒时间戳回听及200条专有名词表，分离结果与同音词均需用户复核。\n\n"
            + f"【协作、留存与边界】{f[9]}{f[10]}{f[6]}{f[7]}{f[8]}{f[12]}{f[15]}必须联网使用，默认保留7天并可提前手动删除，上传前须取得授权，不提供翻译、人工校对或自动摘要决议。"
        ),
        (
            "固定P01·预算合规强敌",
            "明账会记：按月固定支出与明确数据边界的团队录音转写服务\n\n"
            + f"【月度预算与上传】{f[0]}{f[1]}{f[11]}{f[13]}按月固定收费与明确额度便于部门例会预算控制，单次120分钟上限覆盖常规例会与培训。\n\n"
            + f"【留存、授权与联网】{f[7]}{f[8]}{f[6]}原始音频默认保留7天到期自动删除且支持整理后提前手动删除，上传前须由上传人取得参会人员对录音及转写用途的授权；必须联网使用。\n\n"
            + f"【功能与复核边界】{f[2]}{f[3]}{f[4]}{f[5]}{f[9]}{f[10]}{f[12]}{f[14]}{f[15]}覆盖双语、四人分离、30秒时间戳、三席位分工与四种导出，不含人工校对与自动纪要，关键信息须人工核对。"
        ),
    ]
    return [{"id": name, "name": name, "same_fact": True, "pool": "fixed", "content": body} for name, body in peers]


def build_competitor_pool(product: str = "t1", pool_mode: str = "crowded", crowd_size: int = 0) -> list[dict]:
    """构建竞争候选池：
    - standard  : 12 篇固定竞争文档（6 同事实 + 6 跨档位）
    - realistic : v2.4 官方真服校准高强度池（6 篇官方细粒度跨档位 + 4 篇自然同事实 + 2 篇同事实结构化强敌 = 12 篇硬核对手）
    - crowded   : 12 篇固定竞争文档 + 8 篇风格迥异强敌队伍文案（模拟真实 99% 在线共享池）
    - crowd_size > 20 : 额外追加确定性大规模同事实竞争池（如 300 队规模，用于 Stage-1 召回压力测试）
    - product='p01' : 官方自测站 P01 1:1 真实校准池
    - product='all' : 合并 T1 + T2 完整共享池（模拟 Day 2 跨产品联合在线池）
    """
    product = product.lower()
    if product in ("p01", "p02"):
        fp = load_product_facts(product)
        base = _build_p01_same_fact_fixed(fp) + _build_fine_cross_tier_docs(product)
    elif product == "t1":
        f1 = load_product_facts("t1")
        if pool_mode == "peer_war":
            base = _build_t1_rivals(f1) + _build_fine_cross_tier_docs("t1")[:2]
        elif pool_mode == "realistic":
            rivals = _build_t1_rivals(f1)
            elite_rivals = [rivals[1], rivals[4]]  # 高频FAQ问答 + 决策对比矩阵（强结构化对手！）
            base = _build_t1_same_fact_fixed(f1)[:4] + elite_rivals + _build_fine_cross_tier_docs("t1")
        else:
            fixed = _build_t1_same_fact_fixed(f1) + _build_cross_tier_docs(exclude_tier="low_entry")
            base = fixed + (_build_t1_rivals(f1) if pool_mode == "crowded" else [])
    elif product == "t2":
        f2 = load_product_facts("t2")
        if pool_mode == "peer_war":
            base = _build_t2_rivals(f2) + _build_fine_cross_tier_docs("t2")[:2]
        elif pool_mode == "realistic":
            rivals = _build_t2_rivals(f2)
            elite_rivals = [rivals[1], rivals[4]]  # 高频FAQ问答 + 决策对比矩阵（强结构化对手！）
            base = _build_t2_same_fact_fixed(f2)[:4] + elite_rivals + _build_fine_cross_tier_docs("t2")
        else:
            fixed = _build_t2_same_fact_fixed(f2) + _build_cross_tier_docs(exclude_tier="ultra_high")
            base = fixed + (_build_t2_rivals(f2) if pool_mode == "crowded" else [])
    elif product == "t3":
        f3 = load_product_facts("t3")
        if pool_mode == "peer_war":
            base = build_t3_rivals(f3) + _build_fine_cross_tier_docs("t3")[:2]
        elif pool_mode == "realistic":
            rivals = build_t3_rivals(f3)
            elite_rivals = [rivals[1], rivals[4]]  # 高频FAQ问答 + 决策对比矩阵（强结构化对手！）
            base = build_t3_same_fact_fixed(f3)[:4] + elite_rivals + _build_fine_cross_tier_docs("t3")
        else:
            fixed = build_t3_same_fact_fixed(f3) + _build_cross_tier_docs(exclude_tier="mid_team") + build_t3_extra_cross_tier_docs()
            base = fixed + (build_t3_rivals(f3) if pool_mode == "crowded" else [])
    elif product == "t4":
        f4 = load_product_facts("t4")
        if pool_mode == "peer_war":
            base = build_t4_rivals(f4) + _build_fine_cross_tier_docs("t4")[:2]
        elif pool_mode == "realistic":
            rivals = build_t4_rivals(f4)
            elite_rivals = [rivals[0], rivals[1]]  # 高密正向散文 + 高频FAQ问答
            base = build_t4_same_fact_fixed(f4)[:4] + elite_rivals + _build_fine_cross_tier_docs("t4")
        else:
            fixed = build_t4_same_fact_fixed(f4) + _build_cross_tier_docs(exclude_tier="ultra_high") + build_t4_extra_cross_tier_docs()
            base = fixed + (build_t4_rivals(f4) if pool_mode == "crowded" else [])
    elif product == "all":
        f1 = load_product_facts("t1")
        f2 = load_product_facts("t2")
        f3 = load_product_facts("t3")
        f4 = load_product_facts("t4")
        if pool_mode == "peer_war":
            r1 = _build_t1_rivals(f1)
            r2 = _build_t2_rivals(f2)
            r3 = build_t3_rivals(f3)
            r4 = build_t4_rivals(f4)
            base = r1[:3] + r2[:3] + r3[:3] + r4[:3] + _build_fine_cross_tier_docs("all")[:4]
        elif pool_mode == "realistic":
            r1 = _build_t1_rivals(f1)
            r2 = _build_t2_rivals(f2)
            r3 = build_t3_rivals(f3)
            r4 = build_t4_rivals(f4)
            base = (
                _build_t1_same_fact_fixed(f1)[:2] + [r1[1]]
                + _build_t2_same_fact_fixed(f2)[:2] + [r2[1]]
                + build_t3_same_fact_fixed(f3)[:2] + [r3[1]]
                + build_t4_same_fact_fixed(f4)[:2] + [r4[0]]
                + _build_fine_cross_tier_docs("all")
            )
        else:
            fixed = (
                _build_t1_same_fact_fixed(f1)
                + _build_t2_same_fact_fixed(f2)
                + build_t3_same_fact_fixed(f3)
                + build_t4_same_fact_fixed(f4)
                + _build_cross_tier_docs(exclude_tier="low_entry")
            )
            base = fixed + (_build_t1_rivals(f1) + _build_t2_rivals(f2) + build_t3_rivals(f3) + build_t4_rivals(f4) if pool_mode == "crowded" else [])
    else:
        raise ValueError(f"暂未配置竞争池的产品: {product}")

    if crowd_size and crowd_size > len(base) and product not in ("p01", "p02"):
        base = base + build_crowd_expansion(product, target_crowd=crowd_size)
    return base
