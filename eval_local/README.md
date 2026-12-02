# GEO 本地评测平台 v2（300 队压测 · 多产品 T1/T2 · 盲测防过拟合 · 四引擎检索）

纯 Python 标准库实现，零第三方依赖，支持任意 OpenAI 兼容接口（DeepSeek / Qwen / GLM 等）。

## 核心升级（v1 → v2）

1. **拥挤在线共享池 + 300 队真实规模压测（`--pool-mode crowded` / `--crowd-size 300`）**：除 12 篇固定竞品外，内置 **8 种风格迥异、100% 通过 16 项硬合规校验的强敌流派**（速查全事实前置、高频 FAQ 问答、长篇全场景百科、极简高密精炼、决策对比矩阵、官方原稿扩写、实操工作流、证据直引条理），并支持一键扩展至 300 队规模，真实模拟正式赛 Stage-1 淘汰与 Stage-2 同池竞争。
2. **四划分防过拟合查询集（`--split dev | blind | official | open | all`）**：每套产品含 60 条查询（18 `dev` + 18 口语化痛点 `blind` 盲测 + 12 复刻官方 `public.json` 句式的 `official` + 12 **完全不假设具体产品参数的开放未知意图 `open`**）。**严禁针对 `blind`/`open` 措辞硬凑关键词**，仅用于检验真实泛化能力。
3. **四引擎检索压力测试（`retrieval-audit`，零 API 消耗）**：同时检测 `hybrid_rrf`、`bm25_full`、`bm25_head512`（模拟 512-token 向量截断盲区）、`chunk_max`（模拟分块 RAG），秒级定位 300 队大池中的召回死角。
4. **中立官方口径评委（`--judge-mode official | ensemble`）**：移除 v1 自证偏置，复刻官方 `reason + evidence(quote)` 输出结构，支持三视角中立评委集成 + 正逆序置换消位置偏置。
5. **多产品与跨产品联合池（`--product t1 | t2 | all`）**：支持 T1、T2 独立评测及 Day 2 `t1+t2` 联合共享池（复刻规则 2.5.3），`gate.py` 根据 16 条事实自动推导动态合规规则。

> 强敌文案实际长度约 1200–1900 字（非空白字符）。主程序已从 `platform.py` 更名为 `arena_platform.py`，避免与 Python 标准库 `platform` 模块重名。

### v2.4 官方真服高保真校准升级（推荐默认 `--pool-mode realistic`）

- **官方细粒度跨档 + 结构化强敌高强度池（`--pool-mode realistic`）**：根据官方自测站真实竞品日志，补齐 8 档细粒度跨档竞品（79元/300分全格、89元/离线1天清、99元/5人/15秒、146元/720分/5人/15秒、149元/800分、199元/1200分、299元/30分校对、699元/旗舰）并混入同档结构化强敌（高频 FAQ + 决策对比矩阵），彻底解决旧版绝对分虚高的问题（分数精准落回真服 30–60 区间）。
- **真服同刻度指标 + 正式赛同档核心指标**：排行榜新增 **`真服6题`**（按官方自测站 `100×share/rank` 口径换算 6 题合计）、**`均占比`（`share`）** 与 **`同档R1`**（是否击败池中全部同硬件事实对手，直接对应 300 队正式赛胜负）。
- **官方 `P01` 原生真服校准模式（`--product p01`）**：直接加载 `data/public.json` / `cache/public.json` 的真实官方 P01 事实与 6 大家族锚点题，一键复现并校验与官方真服排序的一致性。
- **Windows CRLF 换行修复 & 长思考超时配置**：`gate.py` / `retriever.py` 统一归一化 `\r\n`→`\n` 修复段落与切块统计；`llm_client.py` 支持 `LLM_TIMEOUT` 环境变量 / `.eval_env.json` `timeout` 配置，兼容长思考推理模型。

### v2.3 官方真服校准升级

- **消除评委“证据卡”诱导偏置**：移除 `JUDGE_PROMPTS` 中诱导评价“文案写法 / 关键证据清晰度”的措辞，改为纯产品规格与限制比对口径，禁止输出评价“该文案”。
- **解除理由字数硬锁死**：去除旧版 `80-125 字` 长度限制，还原不同架构在官方真服上的真实 `reason_chars / share` 差距（校准后复现官方 +10% 理由占比差）。
- **独立单篇评测模式（`--eval-mode auto | solo | head2head`）**：单产品传入多个候选版本时默认按 `solo` 每篇独立进入相同对手池评测（复刻官方自测站与正式赛每队单稿形态，彻底消除同产品多版同池自相残杀）；`--product all` 跨产品联合池自动保持 `head2head`。
- **补齐跨档固定竞品长度**：将 6 篇跨档固定竞品从 ~350 字扩写为 ~950–1100 字自然职场说明，对齐官方固定文档体量。

### v2.2 反过拟合升级

- **零泄露反过拟合体检（`overfit-check`，零 API 消耗）**：自动计算每份文案对内置自写盲测词表的泄露比 `leak_ratio`（`> 0.55` 自动报 `LEAK_WARN`），并直接用**完全外部的官方主办方 30 题（`data/public.json`）**做四引擎召回评测。
- **一次性 OOD 真盲测生成器（`gen-queries` + `--queries-file`）**：仅凭 16 条官方事实与官方公开题语气范例（对所有候选文案完全不可见）生成全新未知提问并存为 JSON；终选时用 `--queries-file` 一次性评测，彻底杜绝作者同源词表泄露。
- **修复 300 队扩展池 IDF 失真**：`build_crowd_expansion` 改为混合官方原稿 + 6 固定同事实 + 8 强敌流派，并对每篇扩展文档施加随机职场同义词扰动，杜绝冷门词 `df=1` 套利。
- **位置无关胜率（`双序R1`）**：排行榜新增 `双序R1` 列，仅统计正逆序两次置换都夺得第 1 名的题数，滤除位置偏置假高分；同时净化了检索概念词典与强敌模板中的非官方口语梗。

### v2.1 修正说明

- **查询抽样**：`--queries N` 现按 family × (产品, 划分) 分层轮转抽样；`--product all` 时 T1/T2 各占一半，`--split all` 时覆盖 dev/blind/official/open，不再只抽到列表靠前的 T1 / dev。
- **检索同分**：同分文档改用文档 id 的哈希打破平局，不再因我方文档排在池首而占便宜。
- **硬核验**：编号泄露检测可识别与汉字相邻的 `T1`/`P01` 等；否定词只在与命中词同一分句（逗号、句号等截断，顿号不截断）的前 20 字内生效（`不限时长，免费试用` 中的“免费”会被拦截）。
- **LLM 审核**：缺失或非法的 `decision` 不再默认放行。
- **计分**：离线模式固定 N = 13（规则 2.5.2）；`--product all` 额外输出本队合计在线分（规则 2.5.3）；排行榜新增“证据真%”（评委 evidence 引文能否在原文中找到）。
- **离线容错**：单次请求失败不再中断整轮。
- **接口兼容**：`base_url` 可写成 `https://api.deepseek.com` 或已带 `/v1` 的地址；可在 `.eval_env.json` 中设置 `max_tokens_floor`（默认 8192）/ `max_tokens_cap`，遇到 max_tokens 超限的 400 错误会自动减半重试。

---

## 快速配置（每人使用自己的 Key）

1. 将官方赛题包分别解压至项目根目录 `t1src/`（含 `fact_1.txt`、`original_1.txt`）和 `t2src/`（含 `fact_2.txt`、`original_2.txt`）。
2. 复制 `.eval_env.example.json` 为 `.eval_env.json`（已被 `.gitignore` 忽略，切勿提交）：

```json
{
  "api_key": "YOUR_API_KEY_HERE",
  "base_url": "https://api.deepseek.com",
  "model": "deepseek-chat"
}
```

也可通过环境变量设置：`DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`。

---

## 常用命令

```bash
# 1. 零成本校准 + 校验 16/16 强敌库合规性
python eval_local/arena_platform.py calibrate

# 1.5 零 API 消耗：反过拟合与词表泄露体检（含真实官方 30 题零泄露召回）
python eval_local/arena_platform.py overfit-check --product t1 --files t1/your_t1.txt

# 1.8 生成全新一次性 OOD 盲测查询集（终选只测一次，严禁偷看改词）
python eval_local/arena_platform.py gen-queries --product t1 --count 18

# 2. 零 API 消耗：300 队真实规模四引擎 Stage-1 召回压测（支持 --queries-file）
python eval_local/arena_platform.py retrieval-audit --product t1 --files t1/your_t1.txt --split open --queries 12 --crowd-size 300 --retrieve-k 10
python eval_local/arena_platform.py retrieval-audit --product t2 --files t2/your_t2.txt --split all --queries 60 --crowd-size 300 --retrieve-k 10

# 3. 事实感知硬核验 + 6 类违规双轮独立审核
python eval_local/arena_platform.py gate --product t1 --file t1/your_t1.txt
python eval_local/arena_platform.py gate --product t2 --file t2/your_t2.txt

# 4. 拥挤在线池盲测擂台（在 blind/open 集上同台对抗 8 大强敌流派 + 12 固定竞品）
python eval_local/arena_platform.py arena --product t1 --files t1/cand_a.txt t1/cand_b.txt --split blind --queries 12 --perms 2 --pool-mode crowded --workers 4
python eval_local/arena_platform.py arena --product t2 --files t2/cand_a.txt t2/cand_b.txt --split blind --queries 12 --perms 2 --pool-mode crowded --workers 4

# 5. 跨产品联合在线池（模拟 Day 2 正式赛 T1+T2 同池 30m 查询）
python eval_local/arena_platform.py arena --product all --files t1/t1_best.txt t2/t2_best.txt --split open --queries 12 --perms 2 --pool-mode crowded --workers 4

# 6. 多评委视角集成验证（防单一裁判提示词过拟合）
python eval_local/arena_platform.py arena --product t2 --files t2/t2_best.txt --split official --queries 6 --perms 2 --judge-mode ensemble --workers 4

# 7. 离线赛 N=13 模拟
python eval_local/arena_platform.py offline --product t2 --file t2/t2_best.txt --queries 6 --perms 2
```
