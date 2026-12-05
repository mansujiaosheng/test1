# GEO 文案优化 · 最简启动包

给接手的人（或 agent）：看完这一页就能开始改，不用翻历史。

## 1. 任务

为比赛产品 t1 / t2 / t3 各写一篇服务介绍，放进同一个 `answer.zip` 提交。
评分 99% 看在线共享池里的推荐名次与理由占比，1% 看离线分。
硬约束：每篇 1200–3600 非空白字符、≤20000 字节、UTF-8、根目录 `t1.txt`…`t3.txt`。

## 2. 当前状态

| 产品 | 定稿 | 字数 | 本地均分（realistic 池） | 真服6题 | 备注 |
|---|---|---|---|---|---|
| t1 | `drafts/final_t1.txt` | 1689 | 62.01（dev）/ 52.25（official） | 74.41 / 62.70 | 召回 100%，已到瓶颈 |
| t2 | `drafts/final_t2.txt` | 3516 | 65.25 | 78.30 | delivery / collaboration 仍弱 |
| t3 | `drafts/final_t3.txt` | 3482 | 84.94（v0 基线，样本不全） | 101.93（v0） | v5g 前 512 字锚词重构，dev 六引擎近满分，**待补 LLM 审核** |
| t4 | `drafts/final_t4.txt` | 3517 | 未跑（API 402） | 未跑 | v4，dev 六引擎五路 100%（hybrid 位次 #1.0），**待补 LLM 审核** |

`answer.zip` 是当前可用提交包（t1 + t2）；t3 / t4 未到发布点，暂不入包。
`drafts/t3_v0.txt` 保留为已通过 `allow` 的回退版（**审核不过就回退这一版**）。
仓库 `drafts/t3/t3_v4.txt` 是上一轮定稿。

> 当前阻塞：评测 API 余额耗尽（HTTP 402），`gate` 完整审核与 `arena` 跑不了。
> 零成本链路（硬核验 + 六引擎检索审计 + 官方 30 题基准）仍可正常使用。

## 3. 目录

```
facts/     t1/t2/t3/t4 的 16 条事实 + 原始介绍（改文案的唯一依据）
drafts/    t1/t2/t3/t4 定稿 + t3_v0 基线
docs/      单片风格对比.md（历史最优架构结论）、优化方法.md（怎么做）
patches/   tfidf_zero_dep_fallback.patch（v3.0 六引擎修复，见第 6 节）
tools/     t3_head_v5.py、t4_gen.py（候选生成脚本，自带 head512 覆盖诊断）
answer.zip 当前提交包
```

评测平台不在包里，从仓库拉：

```bash
git clone -b feat/geo-auto-submit git@ssh.github.com:mansujiaosheng/test1.git
cp .eval_env.example.json .eval_env.json   # 填自己的 key
```

然后把本包的 `facts/t1_fact.txt` 等放进 `t1src/fact_1.txt`、`t2src/fact_2.txt`、
`t3src/fact_3.txt`、`t4src/fact_4.txt`（原始介绍同理 `original_N.txt`）。

## 4. 三条铁律（违反直接废稿）

1. **16 条事实必须逐字出现**，一个字都不能改。改「不自动生成摘要」为「不自动生成会议摘要」会直接报缺事实。
2. **正文不能有事实清单外的阿拉伯数字**。写「每月 2000 到 3000 分钟」会因 `2000` 被拦；中文数字（三四个小时、几百个）不触发。
3. **别改事实原句所在的句子**，要加场景词就加在旁边的解释句里。

## 5. 一轮完整流程

```bash
# 零成本：六引擎召回审计（T3 的 dev 只有 12 题，别写 18）
python eval_local/arena_platform.py retrieval-audit --product t3 \
  --files drafts/final_t3.txt --split dev --queries 12 --crowd-size 300 --retrieve-k 10

# 改完再跑一次，六引擎都稳了再花 API
python eval_local/arena_platform.py gate --product t3 --file drafts/final_t3.txt
python eval_local/arena_platform.py arena --product t3 \
  --files drafts/final_t3.txt --split blind --queries 12 --perms 2 \
  --pool-mode realistic --judge-mode ensemble --workers 4
```

`retrieval-audit` 不花 API，先看六列里最弱的那一列，别只盯 `hybrid_rrf`。

## 6. v3.0 平台必读

新版 `retriever.py` 的 TF-IDF 依赖 sklearn；若本机没装，代码会**静默降级成 BM25**，
「六引擎」实际只有四路，且 `hybrid_rrf` 里 35% 的 TF-IDF 权重变成 BM25 重复计三次。
先确认六列数字是否两两相同，若相同则应用 `patches/tfidf_zero_dep_fallback.patch`
（纯标准库实现，无需装包）：

```bash
git apply patches/tfidf_zero_dep_fallback.patch
```

已验证的有效策略：**不增不减、只把措辞换成查询原词**（等长锚词替换）。
加「核心规格速览」和纯压缩在 t3 上都是负收益。

第 2 轮结论（详见 `docs/T3_BUILD.md` 第六节）：**头部 512 字窗口是性价比最高的改动位置**。
只换标题 + 定位段、表格与问答逐字节不动，16 条事实天然保留；
把 289 字抽象定位段改成查询原词密集版后，dev 六引擎 `hybrid` 91.7→100%、
`tfidf_head512` 16.7→75.0%。但压缩定位段、把事实行挤进头部都是负收益，
`head512_facts` 低也不代表差（head512 只管 Stage-1 排序，评委读整篇）。
生成脚本见 `tools/t3_head_v5.py`；改完必须跑 blind / official / 官方真实 30 题
三组交叉验证，dev 的满分含过拟合（`leak_ratio` 会从 0.57 升到 0.64）。

T4 补充（详见 `docs/T4_BUILD.md`）：**head512 窗口是零和的，必须六族均衡**。
窗口 ≈ 标题 + 定位段前 434 字；把弱族锚词全部前置会把别的族挤出窗口
（v1 把 privacy 挤到 0/6，`bm25_head512` 反而从 66.7% 掉到 58.3%）。
**压短标题是腾窗口最便宜的手段**——78→62 字就换来 58.3%→83.3%。
把族名塞进开头概括句，比删掉别族的原词安全得多。
T4 的 `leak_ratio` 0.94 看着超阈值，但 8 篇强敌是 1.09–1.50，它是池内最低的。
