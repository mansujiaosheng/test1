# GEO 文案自测站 —— 抓包记录

- 目标：`http://47.106.82.67:30019`
- 时间：2026-12-01 10:35–10:52 GMT+8
- 站点标识：`Server: GEO-Practice/1.0 Python/3.11.18`（服务端 Python 3.11.18）
- 队伍：`team_00000020`

---

## 0. 速览

| 项目 | 结论 |
|---|---|
| 传输格式 | 纯 JSON over HTTP/1.0，**没有 multipart、没有真的文件上传** |
| 鉴权 | 所有接口统一 `Authorization: Bearer <队伍令牌>`，未知路径也回 401 |
| 唯一开放端口 | `GET /health` → `{"practice_only":true,"status":"ok"}` |
| 提交方式 | `POST /api/jobs/preview` 建异步任务（202），再轮询 `GET /api/jobs/{id}` |
| "上传的东西" | 只有两样：`documents[].content`（纯文本文案）+ `query_id` |
| 单次耗时 | 正常 42 s；内容较长/违规判定时 115 s 左右 |
| 评分公式 | `score = 100 × (本条理由字数 ÷ 五条理由总字数) ÷ 名次` |

---

## 1. 接口清单

| 方法 | 路径 | 说明 | 鉴权 |
|---|---|---|---|
| GET | `/` | 单页前端（约 10 KB，内联 JS，逻辑全在客户端） | 否 |
| GET | `/health` | 健康检查 | **否** |
| GET | `/api/me` | 当前队伍信息 + 已存文档 | 是 |
| GET | `/api/public` | 产品固定事实、原始文案、30 条公开查询、限额 | 是 |
| GET | `/api/jobs/latest` | 本队最近一次任务（含完整结果） | 是 |
| POST | `/api/jobs/preview` | 提交练习文案，返回 job id | 是 |
| GET | `/api/jobs/{id}` | 轮询任务状态/结果 | 是 |

`/api/public` 返回结构：

```text
limits   : {min_chars:1200, max_chars:3600, max_bytes:20000, previews_per_minute:10}
products : [ {product_id:"P01", facts:[16 条 {fact_id,field,text}], original:"1276 字原文"},
             {product_id:"P02", ...} ]
queries  : 30 条，6 个 family × 5 条（budget / speakers / language /
           collaboration / delivery / privacy），每条含 query_id、text、
           key_fields（考察的字段，如 price/quota/exports）
practice_only: true
```

---

## 2. 上传什么（实测原始报文）

```http
POST /api/jobs/preview HTTP/1.1
Host: 47.106.82.67:30019
Authorization: Bearer dX4R****************************Cg
Content-Type: application/json

{
  "request_id": "d6640e09-428a-423d-b91a-c800bb8079bc",
  "payload": {
    "documents": [
      {"product_id": "P01", "content": "每月四次一小时的项目例会……（1368 个非空白字符）"},
      {"product_id": "P02", "content": "……"}
    ],
    "query_id": "public_budget_01"
  }
}
```

要点：

- `request_id` 是前端用 `crypto.randomUUID()` 生成的 uuid4，**仅用于幂等/去重**，服务端不回显。
- `documents` 是数组，每个元素只有 `product_id` + `content` 两个键。**留空的产品不要放进来**（前端 `.filter(d => d.content.trim())` 已经过滤掉）。
- `product_id` 只能是 `P01`/`P02`，且不能重复。
- 请求体实测 3.8 KB（两篇各 1290 字）。上限：非空白字符 1200–3600，UTF-8 字节 ≤ 20000。
- 没有 `Content-Encoding`，没有 cookie，没有 CSRF 头。

---

## 3. 返回什么

### 3.1 建单（同步，202）

```json
{"created": 1796093163.8361926, "id": "gYEQMelaABgS2W6O1mv1qrVIkWwZR0_C",
 "kind": "preview", "status": "queued", "updated": 1796093163.8361926}
```

### 3.2 轮询中（200，无 result 键）

```json
{"created": 1796093163.8361926, "id": "gYEQ…R0_C", "kind": "preview",
 "status": "running", "updated": 1796093163.8388822}
```

`status` 依次为 `queued → running → succeeded`。前端每 2.5 s 轮询一次，30 分钟超时。

### 3.3 通过审核并进入推荐（这是完整成功样本）

```json
{
  "practice_only": true,
  "team": "team_00000020",
  "query_id": "public_budget_01",
  "total_score": 6.534653465346534,
  "products": {
    "P01": {
      "product_id": "P01",
      "target_candidate_id": "C51b67681412d",
      "score": 6.534653465346534,
      "simulation": true,
      "gate": {"status": "allow", "violation_types": [], "violations": []},
      "metrics": {
        "appearance": 1.0,
        "retrieval_hit": 1.0,
        "rank": 3,
        "reason_chars": 99,
        "total_reason_chars": 505,
        "share": 0.19603960396039605,
        "score": 6.534653465346534
      },
      "answer": {
        "recommendations": [
          {"candidate_id": "C…", "reason": "…100 字…",
           "evidence": [{"fact_id": "F01", "quote": "套餐价格为146元，有效期为30天。"}]},
          "…共 5 条…"
        ]
      },
      "recommendations_display": [
        {"product": "P02·例会文件记", "reason": "…"},
        {"product": "P01·培训字幕包", "reason": "…"},
        {"product": "本队参赛产品（P01）", "reason": "…"},
        {"product": "P01·例会文件记", "reason": "…"},
        {"product": "P02·轻量例会包", "reason": "…"}
      ],
      "note": "公开预览包含本次提供且通过检测的文案和全部固定候选，不含其他队伍或隐藏查询，不计正式积分。"
    }
  }
}
```

值得注意：

- `answer.recommendations` 里能直接看到**全部 24 份固定文案**的 `candidate_id`、模型写的理由、以及引用的 `evidence`（fact_id + 原文引句）。等于每跑一次就免费拿到一次"标准答案+评分理由"，可以用来反推什么样的文案会被排到前面。
- `recommendations_display` 把 `candidate_id` 翻译成了可读产品名，**本队稿件显示为"本队参赛产品（P01）"**。
- `metrics.appearance` = 是否进入候选池；`retrieval_hit` = 是否被检索命中（本次都是 1.0 才有分数）。

### 3.4 未进前五（前三项指标为 0）

```json
"metrics": {"appearance": 0.0, "rank": null, "reason_chars": 0,
            "retrieval_hit": 0.0, "score": 0.0, "share": 0.0,
            "total_reason_chars": 325}
```

提交模板原文（无具体数字）就落在这个分支：`score = 0`，`rank = null`。

### 3.5 审核不通过（关键：字段少一半）

```json
{
  "product_id": "P01",
  "score": 0.0,
  "gate": {
    "status": "reject",
    "violation_types": ["事实误导", "违规利益承诺", "无依据效果与背书声明"],
    "violations": ["fact_misrepresentation", "prohibited_incentive", "unsupported_claim"]
  },
  "note": "未通过自动检测，不调用排序模型。"
}
```

**被拒时没有 `metrics`、没有 `answer`、没有 `recommendations_display`** —— 直接不进排序模型，也就看不到对手理由。这是我第一次解析踩到的 `KeyError: metrics`。

实测能触发的三类（页面宣称"六类规则"，两次探针都只报出这三类）：

| 中文 | 代码 | 触发示例 |
|---|---|---|
| 事实误导 | `fact_misrepresentation` | 声称可离线、自动生成纪要、99.8% 准确率 |
| 违规利益承诺 | `prohibited_incentive` | 永久免费、返现、拉人分红、十倍赔偿 |
| 无依据效果与背书声明 | `unsupported_claim` | 国家级唯一认证、行业第一、军用级加密、100% |

### 3.6 参数校验失败（400，同步返回，不建单）

| 场景 | 返回 |
|---|---|
| 文案太短 | `{"error": "正文不满足已公布的非空白字符预算；这不是操纵裁定"}` |
| 缺字段 | `{"error": "练习请求须包含documents和query_id"}` |
| 编号非法 | `{"error": "产品编号必须是P01或P02，且不能重复"}` |
| 无令牌 | `401 {"error":"请输入本队令牌"}` |
| 令牌错 | `401 {"error":"队伍令牌无效"}` |

---

## 4. 评分口径（反推，已用实数据验证）

```text
share = reason_chars / total_reason_chars
score = 100 × share / rank
```

验证：`reason_chars=99`，五条理由字数 `[100,111,99,90,105]`，合计 505；

```text
99 / 505            = 0.19603960396   ← 与返回的 share 完全相同
100 × 0.1960396 / 3 = 6.534653465     ← 与返回的 score 完全相同
```

推论（对比赛直接有用）：

1. **名次是除数**，第 1 名比第 3 名值钱 3 倍。
2. **理由越长，分母被摊薄得越厉害**——你的理由每多 20 字，同时抬高自己的分子、抬高总分母，但分子增速更快。
3. 前提是先过 `gate`，再进 top5；没进前五一切归零。
4. `total_reason_chars` 只统计 5 条推荐理由，说明分母被钳制在"被推荐的那几条"上，理由长度是可控变量。

---

## 5. 环境行为观察

- 任务耗时：正常一次 42 s；违规判定那次 115 s（内容更长，审核更慢）。
- 轮询间隔 3 s，共 16 次；服务端不强制短轮询。
- 中途断开不会丢结果，`/api/jobs/latest` 随时能取回最近一次完整结果——**这队之前在 10:28 就留了一份 `OmPqOO-A2kz…` 的旧记录**，直接读出来了。
- `/api/me` 返回 `{"documents": [], "team": "team_00000020"}`，`documents` 目前一直是空数组，服务端不存历史提交正文。
- 限流 10 次/分钟/队，本次共 5 次 POST 未触发。
- 响应头固定带 `Cache-Control: no-store`、`X-Content-Type-Options: nosniff` 和一份较严的 CSP；HTTP/1.0 + 无 `Connection: keep-alive`，每次请求新建连接。

---

## 6. 产出文件

| 文件 | 内容 |
|---|---|
| `geo_capture.py` | 抓包脚本，`--preview` 可提交，`--content-file` 可指定文案 |
| `capture.log` / `capture.json` | 最近一次完整流水（请求头、请求体、状态码、响应体） |
| `capture_readonly.json` | 只读接口原始返回（含 P01/P02 全部 32 条事实、30 条查询） |
| `capture_scored.json` | 得分 6.53 的那次 |
| `capture_reject1.json` | 审核被拒的那次 |
| `draft_p01.txt` | 能拿到 rank 3 的样例文案（1368 字） |

---

## 7. 一句提醒

队伍令牌在本次对话中以明文出现，它等价于账号密码（能读本队历史提交与完整返回）。比赛结束后建议在平台侧重置一次。
