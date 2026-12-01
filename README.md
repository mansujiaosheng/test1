# GEO 自测站 · 自动提交 / 自动审核 / 自动采集评分

针对练习站点 http://47.106.82.67:30019 的自动化工具：按固定事实生成产品文案，提交前本地预审，
逐条查询提交并轮询任务，最后把审核结论、名次、得分与推荐理由整理成报告。

## 交付物

| 文件 | 说明 |
|---|---|
| geo_auto.py | 主脚本：组稿、预审、提交、轮询、解析、汇总 |
| geo_capture.py | 原抓包脚本（保留，作为接口与信封格式的参考实现） |
| tools/probe_bisect.py | 门禁定位探针：按段落分组提交，二分出触发审核的段落 |
| tools/probe_raw.py | 给定纯文本直接提交，看 gate 结论 |
| tools/poll_job.py | 单独轮询某个任务 id |
| docs/ | 抓包报告、关键词库、写作指南 |
| data/public.json | /api/public 快照（产品事实、30 条公开查询、限额） |
| runs/ | 每次运行的结构化记录与 SUMMARY.md |

## 关键机制（来自抓包与分析文档）

- 鉴权：所有接口 `Authorization: Bearer <队伍令牌>`，`/health` 与 `/` 除外。
- 提交：`POST /api/jobs/preview`，信封 `{request_id, payload:{documents:[{product_id,content}], query_id}}`，返回 202 与 job id。
- 轮询：`GET /api/jobs/{id}`，状态 queued → running → succeeded。
- 并发：同一队伍同时只允许一个任务，占用时提交返回 **409**，响应体里带 `active_job`；脚本会附着到该任务继续轮询。
- 限额：每次提交 1200–3600 个非空白字符、≤ 20000 字节；每队 60 秒内最多 10 次提交。
- 审核：`gate.status` 为 allow / reject；reject 时只有 `gate` 与 `score=0`，没有 `metrics` 与 `answer`。
- 计分：`score = 100 × (本条理由字数 ÷ 五条理由总字数) ÷ 名次`，先过 gate 再进前五，否则为 0。

## 用法

```bash
export GEO_TOKEN=<队伍令牌>          # 或 --token / --token-file / 当前目录 .geotoken

python geo_auto.py public                    # 拉取并缓存 /api/public
python geo_auto.py preaudit --variant all    # 离线预审：长度、风险词、关键词覆盖
python geo_auto.py run --queries all --variant v4 --stop-when-recommended
python geo_auto.py run --queries budget --limit 2 --product P01,P02
python geo_auto.py report                    # 由最近一次 run 重新生成报告
```

## 版本（文案策略）

| 变体 | 形态 | 字符数 | 实测 |
|---|---|---|---|
| v1 | 摘要 + 16 字段 + 4 个场景 | ~2300 | gate 误判为事实误导 |
| v2 | 导出优先重排 | ~2140 | gate 误判为事实误导 |
| v3 | 精简速览版 | ~1500 | 预审通过，未提交对比 |
| v4 | 逐条陈述固定事实 | ~1300 | gate 通过，P02 拿到第 1 名 |

v4 的写法：每段是「标签 + 事实原句 + 一句中性对照提示」，不引入新数字、不做能力延伸。
这条路线是当前唯一稳定通过自动审核的形态。

## 审核误判的经验

站点的自动检测对**带否定的触发词**同样判为违规：写“不支持离线”“不自动生成摘要”“不提供翻译”
会被判成事实误导。文案里彻底不出现这些词（改为正面描述，如“全程在线使用”“会议结论由使用者自行整理”），
才能通过。定位方法见 tools/probe_bisect.py：用原文做兜底填充，按段落二分，一次提交锁定一段。


## 实测结果（2026-12-01）

| 提交方式 | P01 | P02 | 合计 |
|---|---|---|---|
| 两篇同池一次提交 | 第 3 名 6.93 | 第 1 名 20.37 | 27.29 |
| 拆成两次、每次一篇（duel） | **第 1 名 21.19** | **第 1 名 21.25** | **42.44** |

结论：同一次提交里两篇会互相挤占名次，最多一第 1、一第 2；拆成单产品提交后两篇都能拿第 1。
`duel` 子命令在 10 次提交内让两篇各自登顶，随后按 `--stop-when-recommended` 自动停止。

## 技能

同一套方法已写成 skill：`skills/geo-practice-autosubmit/SKILL.md`
（OpenViking 副本：`viking://agent/skills/geo-practice-autosubmit/SKILL.md`）。

## 目录

```
geo_auto.py            主脚本
geo_capture.py         原抓包脚本
tools/                 门禁探针
docs/                  抓包报告 / 关键词库 / 写作指南
data/                  /api/public 快照
runs/<时间戳>/         records.jsonl、results.csv、SUMMARY.md、meta.json、raw_jobs.json
ledger/history.jsonl   跨运行累计账本
```
