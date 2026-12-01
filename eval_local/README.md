# GEO 本地高精度评测与 AutoGEO 优化平台（`eval_local`）

零消耗官方自测次数，基于任意 OpenAI 兼容大模型（DeepSeek 官方或中转站）在本地复刻正式赛链路：
- **本地硬核验 + 国产大模型两轮独立审核**（完全复刻官方规则 2.4 / 2.4.1，6 类基础违规，1 次放行即通过、2 次拒绝才拦截）
- **混合检索召回 + 去位置偏置列表重排**（正/逆双排列置换消除 *Bito et al., 2026* 位置偏置）
- **在线共享池多版本擂台（99% 正式赛权重模拟）** 与 **离线赛模拟（N=13）**
- **AutoGEO 偏好规则挖掘**（从历史日志提炼评委排序与长理由偏好规则）

---

## 1. 队友快速配置（填写自己的 Key）

本仓库**不包含任何 API Key**。拉取代码后，在仓库根目录将模板文件复制为 `.eval_env.json`（已被 `.gitignore` 忽略，不会被误提交）：

```bash
cp .eval_env.example.json .eval_env.json
```

编辑 `.eval_env.json`，填入你自己的 Key、Base URL 和模型名：

```json
{
  "api_key": "sk-你的APIKey",
  "base_url": "https://api.deepseek.com",
  "model": "deepseek-chat"
}
```

> 也支持直接通过环境变量配置：`DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`。
> 如果使用推理模型（如 `deepseek-v4.1-flash`、`deepseek-reasoner`），客户端已内置大 `max_tokens` 与 `reasoning_content` 兼容，开箱即用。

同时，运行 T1 评测前请将官方发放的 T1 资料包解压到 `t1src/` 目录（需包含 `t1src/fact_1.txt`）。

---

## 2. 常用命令

### ① 合规双轮审核（本地硬核验 + 6 类违规两轮 LLM 审核）
```bash
python eval_local/platform.py gate --file <你的文案.txt>
# 仅跑本地硬核验（字数/字节/16条原句/零多余数字/风险词/否定词密度），不消耗 API：
python eval_local/platform.py gate --file <你的文案.txt> --local-only
```

### ② 在线共享池多版本擂台（推荐！直接对比哪版文案更稳、更高分、理由更长）
把多个待测文案与 12 篇固定竞品放入同一共享池，按正序 + 逆序双排列去偏评测，输出正式赛口径曝光分（`100 × N × share / Rank`）、均名次、均理由字数、share 与顺序波动方差：
```bash
python eval_local/platform.py arena \
  --files 候选A.txt 候选B.txt 候选C.txt \
  --queries 12 --perms 2 --retrieve-k 12 --workers 4
```
- `--queries`：取 6 的倍数（`6 / 12 / 18 / 30`，覆盖六类查询）
- `--perms`：每题候选顺序置换次数（默认 `2`：正序 + 逆序）
- 评测明细自动保存在 `eval_local/reports/`（已 gitignore）

### ③ 离线赛模拟（N=13：单篇文案 + 12 篇固定竞品）
```bash
python eval_local/platform.py offline --file <你的文案.txt> --queries 6 --perms 2 --workers 4
```

### ④ AutoGEO 偏好规则挖掘（如有本地 `runs/solo-*/records.jsonl` 官方日志）
```bash
python eval_local/platform.py autogeo-mine
```

### ⑤ 查看逐题诊断明细
```bash
python eval_local/inspect_arena.py
```

---

## 3. 文件结构

- `eval_local/llm_client.py`：OpenAI 兼容客户端（纯 Python 标准库，零第三方依赖，支持重试与并发）
- `eval_local/gate.py`：本地硬规则审计 + 6 类违规两轮独立 LLM 审核
- `eval_local/retriever.py`：中文混合检索模拟（BM25 字符 2/3-gram + 首部加权）
- `eval_local/t1_suite.py`：T1 评测套件（30 条六类模拟隐藏查询 + 12 篇固定竞品）
- `eval_local/platform.py`：统一命令行入口（`gate` / `arena` / `offline` / `autogeo-mine`）
- `eval_local/inspect_arena.py`：擂台报告逐题对比诊断脚本
- `eval_local/autogeo_rules.md`：已从官方日志提炼的评委偏好规则摘要
