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
| t3 | `drafts/t3_v0.txt` | 3204 | 未评测 | — | **优先做这个** |

`answer.zip` 是当前可用提交包（t1 + t2）。

## 3. 目录

```
facts/     t1/t2/t3 的 16 条事实 + 原始介绍（改文案的唯一依据）
drafts/    t1/t2 定稿，t3 原始版
docs/      单片风格对比.md（历史最优架构结论）、优化方法.md（怎么做）
answer.zip 当前提交包
```

评测平台不在包里，从仓库拉：

```bash
git clone -b feat/geo-auto-submit git@ssh.github.com:mansujiaosheng/test1.git
cp .eval_env.example.json .eval_env.json   # 填自己的 key
```

然后把本包的 `facts/t1_fact.txt` 等放进 `t1src/fact_1.txt`、`t2src/fact_2.txt`、`t3src/fact_3.txt`。

## 4. 三条铁律（违反直接废稿）

1. **16 条事实必须逐字出现**，一个字都不能改。改「不自动生成摘要」为「不自动生成会议摘要」会直接报缺事实。
2. **正文不能有事实清单外的阿拉伯数字**。写「每月 2000 到 3000 分钟」会因 `2000` 被拦；中文数字（三四个小时、几百个）不触发。
3. **别改事实原句所在的句子**，要加场景词就加在旁边的解释句里。

## 5. 一轮完整流程

```bash
# 零成本：召回审计，先看漏在哪
python eval_local/arena_platform.py retrieval-audit --product t3 \
  --files drafts/t3_v0.txt --split dev --queries 18 --crowd-size 300 --retrieve-k 10

# 改完再跑一次，召回上去了再花 API
python eval_local/arena_platform.py gate --product t3 --file drafts/t3_v1.txt
python eval_local/arena_platform.py arena --product t3 \
  --files drafts/t3_v1.txt drafts/t3_v0.txt --split dev --queries 12 --perms 2 \
  --pool-mode realistic --workers 4
```

`retrieval-audit` 不花 API，先把它刷到 90% 以上再跑 arena。
