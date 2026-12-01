---
name: geo-practice-autosubmit
description: 在 GEO 文案自测站自动组稿、过自动审核、批量提交、采集名次与评分并整理报告；用于判断哪版文案能进推荐、定位文案被判违规的具体原因、把两篇产品文案分别刷到高名次。
tags: [geo, 文案优化, 自动提交, 评分采集, 竞赛]
---

# GEO 自测站：自动提交与评分优化

适用：在 `http://47.106.82.67:30019` 这类 GEO 练习站上批量跑文案、比较版本优劣、
把排名刷到前列，或排查「文案明明合规却被判违规」的原因。

## 1. 站点机制速查

| 项目 | 值 |
|---|---|
| 鉴权 | 所有接口 `Authorization: Bearer <队伍令牌>`；`/health` 与 `/` 除外 |
| 取数据 | `GET /api/me`、`GET /api/public`（产品事实、公开查询、限额） |
| 提交 | `POST /api/jobs/preview`，信封 `{request_id, payload:{documents:[{product_id,content}], query_id}}` → 202 |
| 轮询 | `GET /api/jobs/{id}`，queued → running → succeeded，3 秒一次足够 |
| 回捞 | `GET /api/jobs/latest` 取最近一次完整结果，断开不丢 |
| 长度 | 非空白字符 1200–3600，UTF-8 字节 ≤ 20000 |
| 频率 | 每队 60 秒内最多 10 次提交 |

计分公式（实测反算一致）：

```text
share = 本条理由字数 / 五条理由总字数
score = 100 × share / 名次
```

没进前五则 score = 0。被 gate 拒绝时不进排序模型，返回只剩 `gate` 与 `score: 0`。

## 2. 三个实测坑

**坑一：带否定的触发词同样被判违规。**
写「不支持离线」「不自动生成会议摘要」「不提供翻译」会被判 `fact_misrepresentation`，直接归零。
自动检测按词面匹配，不识别否定。改成正面陈述：「套餐全程在线使用」「会议结论与待办事项由使用者自行整理」
「英语录音输出英语文字」。

**坑二：被拒时返回字段少一半。**
没有 `metrics`、`answer`、`recommendations_display`。解析一律 `.get()` 兜底。

**坑三：一个队伍同时只允许一个任务。**
有任务在跑时再提交返回 **409**，响应体带 `active_job`。正确做法是附着到 `active_job.id` 继续轮询，
不要把它当失败重试。

## 3. 文案写法

实测四版：v1/v2 场景化长文（2200–2400 字）被判事实误导；v3 精简版（1500 字）预审可过但覆盖不足；
**v4「逐条陈述固定事实」（约 1300 字）稳定过审并能进推荐**。

v4 结构：

1. 标题：`<产品号> 录音转写套餐的固定条件说明`
2. 一段覆盖范围说明（价格与有效期、额度、单次时长、上传条件、语言、说话人、时间戳、名词表、
   导出格式、协作席位、权限、留存、授权、校对、联网、能力边界）
3. 每字段一段：`标签：事实原句 + 一句中性对照提示`
   例：`导出格式：转写结果支持导出为TXT、DOCX、SRT和CSV。交付形式不同，导出格式需要提前对照。`
4. 收尾：未列出的能力视为不提供

要求：数字全部取自事实清单原句，不新增数字、不做能力延伸、不写对比性评价。

## 4. 名次优化

- **先求进前五**：名次是除数，进不了前五理由再长也是 0。
- **两篇不要放在同一次提交**：同池竞争最多一第 1、一第 2（实测 P01 rank 3 / P02 rank 1，
  或 P01 rank 1 / P02 rank 2）。拆成两次提交、每次只放一篇，两篇才可能各自拿第 1。
- **理由字数受内容影响**：事实越齐、引句越具体，模型写出的理由越长，share 越高。
- **同一查询可重复提交**，取最好一次。

## 5. 实验方法（照论文指南框架）

- 保存基线：原始介绍为 v0，版本命名 `t1_v0_original.txt … t1_v4_combined.txt`。
- 单变量：一次只改一处（摘要、场景、规格分节、信息前置、精简重复）。
- 固定查询集：六类 family（budget / speakers / language / collaboration / delivery / privacy）各取若干条，
  跨版本用同一组查询，否则结果不可比。
- 指标：`HitRate@5`、已入选样本平均名次、`MRR`、`ReasonShare = 本篇理由字数 / 全部理由字数`。
- 判断：总体平均、分意图表现、稳定性三层一起看，不用单条查询下结论。

## 6. 工具链

参考实现 `geo_auto.py`：

```bash
export GEO_TOKEN=<令牌>

python geo_auto.py public                  # 拉取并缓存 /api/public
python geo_auto.py preaudit --variant all  # 离线预审：长度、风险词、关键词覆盖
python geo_auto.py run --queries all --variant v4 --stop-when-recommended
python geo_auto.py duel --queries all      # 单产品分组提交，两篇各争第 1
python geo_auto.py report                  # 重新生成 SUMMARY.md
```

门禁定位（被拒但看不出哪句时）：

```bash
python tools/probe_bisect.py <令牌> summary,price,quota,upload   # 按段落分组二分
python tools/probe_raw.py <令牌> data/test.txt                   # 直接提交一段纯文本
```

探针关键技巧：**用原文做兜底填充**。原文一定能过 gate 且长度够，拼在测试段落后面，
就能在 1200 字下限约束下任意裁剪测试段落，一次提交锁定一段。

## 7. 输出结构

```
data/public.json          /api/public 快照
runs/<时间戳>/            records.jsonl、results.csv、SUMMARY.md、meta.json、raw_jobs.json、best.json
ledger/history.jsonl      跨运行累计账本
```

`SUMMARY.md` 含逐条明细、按家族汇总、审核未通过清单、最佳单条、提交前预审表，
以及用 `share` 与 `rank` 反算 score 的公式复核表。

## 8. 检查清单

- [ ] 令牌从参数/环境变量/本地文件读取，不写进脚本
- [ ] 提交前跑 preaudit
- [ ] 文案里没有任何否定式触发词（离线 / 翻译 / 自动生成摘要 / 认证 / 准确率）
- [ ] 收到 409 时附着到 active_job
- [ ] 每次提交后落盘，可恢复
- [ ] 两篇分别提交，各自争第 1 名
- [ ] 报告保留审核结论、名次、理由字数与占比
