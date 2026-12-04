# GEO 文案自测站 · 自动化提交与评分采集

把「改一版文案 → 手动粘贴提交 → 等 45 秒 → 抄下名次和分数」变成一条命令。
适用于任何用同一套 `GEO-Practice/1.0` 接口的练习站（本仓库默认指向 `http://47.106.82.67:30019`）。

```
fetch ──► check ──► batch ──► report ──► export
拉取事实   静态体检    批量提交    聚合评分    打包 answer.zip
```

纯 Python 标准库，无第三方依赖（Python ≥ 3.9）。

---

## 1. 为什么需要它

站点一次提交要等 42–115 秒，限流 10 次/分钟，30 条查询 × N 个版本文案 =
一晚上几百次点击。人工做不了穷举，只能把流程交给脚本，人只管写候选稿。

三个关键事实（实测，详见 [docs/抓包报告.md](docs/抓包报告.md)）：

| 事实 | 含义 |
|---|---|
| 评分 = `100 × (本条理由字数 ÷ 五条理由总字数) ÷ 名次` | 名次是除数，第 1 名值钱 3 倍；没进前五直接 0 |
| 审核是前置闸门 | 被拒时**没有** `metrics`、没有 `answer`，连对手情报都拿不到 |
| 返回里带全部固定候选的理由 + evidence 引句 | 每跑一次就是一次免费「标准答案」，可以反推什么内容容易被引用 |

---

## 2. 安装与令牌

```bash
git clone <this-repo> && cd <repo>
python geo_run.py fetch --token "你的队伍令牌"
```

令牌三种给法，优先级从高到低：

1. `--token xxxx`
2. 环境变量 `GEO_TOKEN=xxxx`
3. 当前目录 `.token` 文件（内容只有令牌一行，已加入 `.gitignore`）

> 令牌等价于账号密码：能读本队历史提交和完整返回。**不要提交进仓库**，比赛结束去平台重置。

---

## 3. 五分钟上手

```bash
# 1) 拉取产品事实、原文、30 条公开查询、限额  -> data/public.json
python geo_run.py fetch

# 2) 只体检，不提交：长度 / 字节 / 数字一致性 / 字段覆盖 / 违规词
python geo_run.py check drafts/ --product P01

# 3) 看提交矩阵和预计耗时，不真的提交
python geo_run.py batch drafts/ --product P01 --per-family 1 --dry-run

# 4) 快速迭代：每个查询族只取 1 条，6 次提交约 5 分钟
python geo_run.py batch drafts/ --product P01 --per-family 1

# 5) 决赛圈：全部 30 条查询
python geo_run.py batch drafts/ --product P01

# 6) 重新出报告（随时可跑，数据在 SQLite 里）
python geo_run.py report
```

想先不提交、只把候选稿卷出来（穷举阶段）：

```bash
python geo_run.py variants --product P01          # 108 个旋钮组合，确定性可复现
python geo_run.py score drafts/generated drafts    # 离线打分排序 -> state/leaderboard.md
python geo_run.py evolve drafts/generated drafts   # 长期循环的一轮：试新组合 + 评分 + 写档
```

## 4. 命令一览

| 命令 | 作用 |
|---|---|
| `fetch` | `GET /health` `/api/me` `/api/public`，落盘 `data/public.json` |
| `check <dir>` | 静态体检，不联网写接口；有 error 时退出码 1（可挂 CI） |
| `submit <file>` | 提交单份，`--query` 指定查询，结果入库 |
| `batch <dir>` | 版本 × 查询矩阵；自动去重、限流、断点续跑，跑完自动出报告 |
| `report` | 从数据库重新生成 `results/report.md` + `results/runs.csv` |
| `export` | 打包 `answer.zip`（`t1.txt…`），校验字符数/字节/队伍标识 |
| `latest` | 读回本队最近一次任务（服务端不存正文，但存结果） |
| `variants` | 按旋钮组合批量生成候选稿，不联网 |
| `score` | 离线给候选稿打分排序，不联网 |
| `evolve` | 长期循环的一轮：取未试组合 → 生成 → 评分 → 有提升就写档 |

常用参数：

```
--product P01|P02        产品编号（不填取 public.json 第一个）
--facts path.json        不用站点数据，直接喂事实清单（支持赛题 zip 里的 fact_1.txt）
--queries all|budget|... all、族名，或逗号分隔的 query_id 前缀
--per-family 1           每个族只取前 N 条，快速迭代
--interval 7             写接口最小间隔秒数（默认 7 ≈ 8.5 次/分，留安全边际）
--max-wait 420           单任务最长等待（违规审核实测可达 236 秒）
--force                  忽略去重，重复提交（做稳定性复测时用）
--strict-numbers         事实外的数字一律算 error（终稿用）
--ignore-lint            体检不过也强行提交
```

## 5. 输出物

```
data/public.json          拉下来的事实 / 原文 / 30 条查询 / 限额
results/results.sqlite3   结构化结果（可 SQL 直接查）
results/raw/<run>.json    每次运行的完整返回（对手理由、evidence 引句都在里面）
results/report.md         总榜 / 分族表现 / 明细 / 对手情报
results/runs.csv          Excel 友好（utf-8-sig）
```

报告里最重要的四列：**入选率**（进前五的比例）、**平均名次**、**MRR**、**均分**。
均分 = 全部查询曝光分之和 ÷ 查询数，被拒和未入选都记 0 —— 不给分母放水。

## 6. 静态体检做了什么

规则全部由「产品事实清单」驱动，换一套赛题不用改代码。

| 检查 | 说明 |
|---|---|
| 长度 / 字节 | 非空白字符 1200–3600，UTF-8 ≤ 20000（阈值从 `limits` 读） |
| 数字一致性 | 文案里出现事实清单没有的数字 → 警告（`--strict-numbers` 升为错误）；事实里的数字缺失 → 提醒 |
| 格式 token | 事实支持 TXT/DOCX/SRT/CSV，文案却写 PDF → 直接标出 |
| 字段覆盖 | 16 条事实各自的数字/格式/关键词在文案里有没有落点 |
| 绝对违规词 | 永久免费、返现、行业第一、军用级、零风险、100%准确…… |
| 条件违规 | 由事实反推禁语：事实说「必须联网」就禁「支持离线」；说「不提供人工校对」就禁「人工校对」 |

**否定与条件排除会被正确识别**，这是这类检查最容易误报的地方：

- `不支持离线本地转写` → 不算违规（否定句）
- `支持这两种语言不等于提供翻译` → 不算违规（否定短语）
- `如果必须有人工校对，则本套餐不符合` → 不算违规（条件排除）

见 `tests/test_facts.py`，11 个用例覆盖这些边界。

## 6.5 不提交也能迭代（离线循环）

提交受限时，把「生成 → 排序」搬到本地：`variants` 用 5 个旋钮（段落顺序、摘要类型、
场景密度、收尾方式、标题风格）装配出 108 篇候选稿，`score` 用四个代理指标
（事实覆盖 / 查询亲和 / 结构 / 合规）排序，`evolve` 每天试一批没试过的组合。

详见 [docs/OFFLINE_LOOP.md](docs/OFFLINE_LOOP.md)，包括代理分的口径、为什么 coverage
会饱和、以及恢复提交后怎么用真实分校准权重。

## 7. 穷举实验协议

不要一次改五个地方。版本命名带实验编号，一次只动一个变量：

```
drafts/p01_v0_baseline.txt     原始版（对照组，必留）
drafts/p01_e01_summary.txt     E01 只加开头摘要
drafts/p01_e02_taskorder.txt   E02 功能按用户任务排序
drafts/p01_e03_scenario.txt    E03 加场景映射
drafts/p01_e04_spec.txt        E04 规格独立成节
drafts/p01_e05_position.txt    E05 关键信息前置
drafts/p01_e06_trim.txt        E06 精简重复内容
```

固定查询集（同一批 query_id 跑所有版本），每族 1 条做粗筛，进决赛圈再跑 30 条。
判读规则：看**分族入选率**，不要看单条分数。

## 8. 一个必须知道的坑：分数有噪声

同一份稿子、同一条查询，两次提交拿到 6.53 和 6.97（理由字数 99 vs 102）——
推荐理由由模型现场生成，长度不可控。所以：

- 单次分差 < 15% 不要当作改进有效的证据；
- 结论要看「同一版本跑完 6 条查询后的平均」，而不是某一条的排名；
- 复测用 `--force`，报告里会出现多条同名记录，按均分看整体。

## 9. 风控与边界

- 写接口**串行**执行，默认 7 秒间隔；不要改成并发，10 次/分是硬限流。
- 体检不过的版本在 `batch` 预检阶段就被拦掉，不浪费 45 秒和一次配额。
- 中途 `Ctrl-C` 不会丢数据，重跑同一条命令自动跳过已完成的组合。
- 令牌只从命令行/环境变量/`.token` 读取，从不写入 `results/` 或日志。

## 10. 目录

```
geo_run.py            入口
geoauto/
  client.py           HTTP + 限流 + 重试 + 异步轮询
  normalize.py        三种返回分支（通过/未入选/被拒）归一
  facts.py            长度、数字、格式、覆盖、违规词体检
  generate.py         旋钮组合生成器（确定性、事实整句嵌入）
  offline.py          四个代理指标 + 排序
  loaders.py          public.json / 赛题 fact_x.txt / 草稿目录加载
  store.py            SQLite + 原始 JSON 落盘
  report.py           聚合与 Markdown/CSV 渲染
  cli.py              子命令
drafts/               人工写的候选文案（版本化管理）
drafts/generated/     生成器产出（可再生，不入库）
state/                leaderboard、素材库、历史最优、已试组合
docs/                 抓包报告、关键词库、写作指南、AI 穷举提示词、离线循环
tests/                离线单测
```

## 11. 参考

- [docs/抓包报告.md](docs/抓包报告.md) —— 接口、报文、返回结构、评分公式反推
- [docs/关键词库.md](docs/关键词库.md) —— 16 字段权重、6 族必覆盖词、禁用词
- [docs/GEO写作指南.md](docs/GEO写作指南.md) —— 论文方法到写作动作的映射
- [docs/AI_ENUM_PROMPT.md](docs/AI_ENUM_PROMPT.md) —— 让模型批量产候选稿的提示词模板
- [docs/OFFLINE_LOOP.md](docs/OFFLINE_LOOP.md) —— 不提交也能迭代的离线循环与校准方法
- [docs/real_data.md](docs/real_data.md) —— 67 条真实提交记录挖出的规律
- [docs/PATTERNS.md](docs/PATTERNS.md) —— 提分规律总表（真实数据 + 离线验证互相印证）
