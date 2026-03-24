# ⑤ 叙事视角（05-narrative-perspective）— 实现规格

> 版本: 0.2 | 状态: Oracle 审核修复完成，待用户确认 | 作者: Jimi

---

## 一、模块概要

| 项 | 说明 |
|----|------|
| 模块名 | `05-narrative-perspective` |
| 类型 | Prompt Module（LLM 推理 + Python 规则校验） |
| 阶段 | P2 |
| 职责 | 基于电影元数据/大纲/场景索引，生成叙事约束文档（narrative constraints）+ 文本控制档案（text_control_profile） |
| 入口 | `modules/05-narrative-perspective/run.py` |
| 版本定位 | **v0.1（最小可用版）**：用户指定模板 + 单次 LLM 生成 + 规则校验 + 确定性派生 |

### v0.1 vs v1.0

| 能力 | v0.1（当前） | v1.0（完整版） |
|------|-------------|---------------|
| 模板选择 | 用户通过 manifest 指定 `template_id` | LLM 半自动推荐 + 用户确认 |
| 生成策略 | 单次 LLM 生成 + 规则校验 | Best-of-N 多候选 + 独立 Critic + 最小修复重写 |
| 门控 | 规则校验（字段完整/枚举/范围/一致性） | 两层门控（规则 + 异源 LLM 验证器） |
| beat_markers | 绑定 ③ sequence_id（核心契约） | + 语义可映射性检查 |
| text_control_profile | 确定性 Python 规则映射 | 同 v0.1（已足够） |
| claim 质量 | 无语义检查 | LLM 可执行性检查 |
| 一致性检查 | 规则型（人称-代词、模板-字段） | + NLI 模型蕴含/矛盾判断 |

---

## 二、CLI 参数定义

严格遵循架构统一接口，**不添加模块专有 CLI 参数**：

```bash
python modules/05-narrative-perspective/run.py \
  --input-manifest <path/to/input-manifest.json> \
  --output-dir <path/to/output/> \
  --run-id <run-id> \
  [--resume]    # 跳过已完成产物
  [--force]     # 忽略已有产物强制重跑
```

### input-manifest 特有字段

```json
{
  "schema_version": "1.0",
  "module_name": "05-narrative-perspective",
  "module_version": "0.1.0",
  "run_id": "run_20260225_001",
  "attempt": 1,
  "params": {
    "template_id": "cost_ledger",
    "language": "en",
    "temperature": 0.7,
    "max_tokens": 4000,
    "humor_density_cap": 3,
    "spoiler_strategy": "hint_only",
    "model_id": null,
    "max_retries": 2
  },
  "inputs": [
    {
      "role": "scene_index",
      "path": "runs/run_20260225_001/artifacts/03-note-taking/scene_index.json",
      "sha256": "a1b2c3..."
    },
    {
      "role": "media_metadata",
      "path": "runs/run_20260225_001/artifacts/00-media-ingest/metadata.json",
      "sha256": "d4e5f6..."
    },
    {
      "role": "movie_outline",
      "path": "runs/run_20260225_001/artifacts/user-input/outline.txt",
      "sha256": "g7h8i9..."
    }
  ]
}
```

**必填 params**：
- `template_id`（枚举，见第八节模板注册表）— 叙事角度模板 ID

**可选 params（有默认值）**：
- `language`（默认 `en`）— v0.1 仅支持英文
- `temperature`（默认 `0.7`）— LLM 采样温度，参与 params_hash
- `max_tokens`（默认 `4000`）— LLM 最大生成 token 数
- `humor_density_cap`（默认 `3`，范围 [0, 5]）— 笑点密度上限
- `spoiler_strategy`（默认 `hint_only`，枚举：`full_reveal` / `hint_only` / `no_spoiler`）— 剧透策略
- `model_id`（默认 `null`）— LLM 模型 ID，null 时使用编排层默认模型
- `max_retries`（默认 `2`）— LLM 生成失败最大重试次数

**必填 inputs**：
- `role: scene_index` — ③ 输出的场景索引（下游唯一入口）
- `role: media_metadata` — ⓪ 输出的媒体元数据 JSON
- `role: movie_outline` — 用户提供的电影大纲（纯文本）

**可选 inputs**：
- `role: topic_report` — ① 选题报告（v0.1 不依赖，有则加入 prompt 上下文）
- `role: knowledge_base` — ④ 知识库（v0.1 不依赖，有则加入 prompt 上下文）

---

## 三、输入 / 输出 Schema 字段

### 输入角色

| 角色 | 来源模块 | 必填 | 说明 |
|------|----------|------|------|
| `scene_index` | `03-note-taking` | ✅ | 场景索引（含 sequences/shots/dialogue） |
| `media_metadata` | `00-media-ingest` | ✅ | 媒体元数据（时长/标题等） |
| `movie_outline` | 用户提供 | ✅ | 电影大纲（纯文本，UTF-8） |
| `topic_report` | `01-topic-selection` | ❌ | 选题报告 JSON |
| `knowledge_base` | `04-research` | ❌ | 知识库 JSON |

### 输出产物（写入 output-dir）

| 角色 | 文件名 | 格式 | 说明 |
|------|--------|------|------|
| `narrative_constraints` | `narrative-constraints.json` | JSON | 核心产出：叙事约束文档（通过 `contracts/narrative-constraints.schema.json` 校验） |
| `text_control_profile` | `text-control-profile.json` | JSON | 派生产出：文本控制档案（确定性规则映射，供 ⑧⑫ 消费） |
| `generation_log` | `generation-log.json` | JSON | LLM 调用审计记录 |

### narrative-constraints.json 结构

```json
{
  "schema_version": "1.0",
  "template_id": "cost_ledger",
  "template_name": "代价论",
  "claim": "Every escape in Fury Road is paid for in blood and sacrifice.",
  "hook_type": "provocative_question",
  "tension_source": "cumulative_cost",
  "climax_positioning": "final_sacrifice",
  "closing_callback": "ironic_echo",
  "person": "third_neutral",
  "catchphrases": ["but freedom has a price", "and the ledger keeps growing"],
  "forbidden_topics": ["behind-the-scenes production", "box office numbers"],
  "humor_density_cap": 2,
  "spoiler_strategy": "hint_only",
  "beat_markers": [
    {
      "beat_type": "hook",
      "sequence_id": "seq_003",
      "time_range": null,
      "intent": "Establish the central question: what does freedom cost?",
      "emotion_tag": "tension"
    },
    {
      "beat_type": "escalation",
      "sequence_id": "seq_015",
      "time_range": null,
      "intent": "First major sacrifice — Nux's failed attempt costs the group their lead.",
      "emotion_tag": "tension"
    },
    {
      "beat_type": "escalation",
      "sequence_id": "seq_042",
      "time_range": null,
      "intent": "The Splendid Angharad's death raises the stakes irreversibly.",
      "emotion_tag": "sadness"
    },
    {
      "beat_type": "climax",
      "sequence_id": "seq_078",
      "time_range": null,
      "intent": "Final chase — every character pays their price in the last stand.",
      "emotion_tag": "climax"
    },
    {
      "beat_type": "close",
      "sequence_id": "seq_085",
      "time_range": null,
      "intent": "Freedom is won, but the ledger is never settled.",
      "emotion_tag": "calm"
    }
  ],
  "needs_review": false,
  "generation_metadata": {
    "model_id": "claude-sonnet-4-20250514",
    "prompt_hash": "sha256:e5f6a1b2...",
    "output_schema_hash": "sha256:1a2b3c4d...",
    "params_hash": "sha256:7f8e9d0c..."
  }
}
```

### narrative-constraints.json 字段说明

| 字段 | 类型 | 必填 | 说明 | 校验规则 |
|------|------|------|------|---------|
| `schema_version` | string | ✅ | 固定 `"1.0"` | — |
| `template_id` | string | ✅ | 模板 ID | 必须在 12 模板枚举内 |
| `template_name` | string | ✅ | 模板中文名 | 由模板注册表填充 |
| `claim` | string | ✅ | 核心叙事主张 | 非空，≥ 20 字符 |
| `hook_type` | string | ✅ | 开场钩子类型 | 枚举（见第八节） |
| `tension_source` | string | ✅ | 张力来源 | 枚举（见第八节） |
| `climax_positioning` | string | ✅ | 高潮定位 | 枚举（见第八节） |
| `closing_callback` | string | ✅ | 结尾回扣 | 枚举（见第八节） |
| `person` | string | ✅ | 叙事人称 | 枚举：`first_person` / `third_neutral` / `third_sardonic` |
| `catchphrases` | string[] | ✅ | 口癖/标志性表达 | 数量 ≤ 3，每条 ≤ 50 字符 |
| `forbidden_topics` | string[] | ✅ | 禁区话题 | 数量 ≤ 10 |
| `humor_density_cap` | int | ✅ | 笑点密度上限 | 范围 [0, 5] |
| `spoiler_strategy` | string | ✅ | 剧透策略 | 枚举：`full_reveal` / `hint_only` / `no_spoiler` |
| `beat_markers` | array | ✅ | 节拍标记列表 | 数量 ∈ [3, 7] |
| `beat_markers[].beat_type` | string | ✅ | 节拍类型 | 枚举：`hook` / `escalation` / `climax` / `reveal` / `payoff` / `close` |
| `beat_markers[].sequence_id` | string | ✅* | 对应 ③ sequence ID | 必须在 scene_index.sequences 中存在 |
| `beat_markers[].time_range` | object | ✅* | `{start: float, end: float}` | start < end，在影片时长内 |
| `beat_markers[].intent` | string | ✅ | 叙事意图 | 非空，≥ 10 字符 |
| `beat_markers[].emotion_tag` | string | ✅ | 情绪标签 | 枚举：`tension` / `humor` / `sadness` / `calm` / `climax` |
| `needs_review` | bool | ✅ | 是否需要人工审核 | — |
| `generation_metadata` | object | ✅ | 生成元数据 | 含 model_id / prompt_hash / output_schema_hash / params_hash |

> \* `sequence_id` 和 `time_range` 至少填一个。优先使用 `sequence_id`（精确定位）；当节拍跨越多个序列时使用 `time_range`。

### text-control-profile.json 结构

确定性 Python 规则映射，不走 LLM。

```json
{
  "schema_version": "1.0",
  "source_template_id": "cost_ledger",
  "tempo": "medium_steady",
  "punchline_frequency": "low",
  "sentence_length_preference": "mixed",
  "connector_set": ["but", "and yet", "the cost was", "what they lost was"],
  "cliffhanger_punctuation": "ellipsis_heavy"
}
```

### text_control_profile 映射规则

所有映射为确定性 Python 规则，不走 LLM。

#### tempo 映射（tension_source 主导，hook_type 仅在特例 override）

| tension_source | tempo | 说明 |
|---------------|-------|------|
| time_pressure | `fast_short` | 倒计时节奏 |
| survival_stakes | `fast_short` | 生存紧迫 |
| cumulative_cost | `medium_steady` | 代价累积 |
| moral_dilemma | `medium_steady` | 深思熟虑 |
| tactical_complexity | `medium_mixed` | 战术分析 |
| system_cascade | `medium_mixed` | 级联展开 |
| villain_threat | `medium_mixed` | 反派博弈 |
| group_dynamics | `medium_mixed` | 群像切换 |
| character_flaw | `medium_steady` | 角色内省 |
| mystery_rules | `slow_deliberate` | 规则揭示 |
| ironic_gap | `medium_mixed` | 反讽节奏 |

特例 override：当 `hook_type=countdown_start` 且 `tension_source` 非 `time_pressure` 时，tempo 强制为 `fast_short`。

#### punchline_frequency 映射

| humor_density_cap | punchline_frequency |
|-------------------|-------------------|
| 0 | `none` |
| 1-2 | `low` |
| 3-4 | `medium` |
| 5 | `high` |

#### sentence_length_preference 映射

| person | sentence_length_preference |
|--------|--------------------------|
| first_person | `short_dominant` |
| third_sardonic | `short_dominant` |
| third_neutral | `mixed` |

#### connector_set 映射（完整 11 种 tension_source）

| tension_source | connector_set |
|---------------|--------------|
| cumulative_cost | `["but", "and yet", "the cost was", "what they lost was"]` |
| time_pressure | `["and the clock was ticking", "with seconds left", "no time to", "before it was too late"]` |
| survival_stakes | `["but", "and then", "no choice but", "the only way out"]` |
| tactical_complexity | `["step one", "the trick was", "what they didn't account for", "and that's when"]` |
| system_cascade | `["which triggered", "and then came", "one failure led to", "the chain reaction"]` |
| moral_dilemma | `["but at what cost", "the question was", "either way", "there was no right answer"]` |
| villain_threat | `["meanwhile", "what he didn't know", "the real game was", "and the trap was set"]` |
| mystery_rules | `["here's the thing", "rule number one", "what nobody told them", "the catch was"]` |
| group_dynamics | `["but not everyone agreed", "while one", "the group fractured when", "trust was"]` |
| character_flaw | `["but that was the problem", "what held them back", "the real enemy was", "and once again"]` |
| ironic_gap | `["except", "the irony was", "what actually happened", "you'd think"]` |

#### cliffhanger_punctuation 映射

| hook_type | cliffhanger_punctuation |
|-----------|----------------------|
| countdown_start | `dash_heavy` |
| provocative_question | `ellipsis_heavy` |
| in_medias_res | `exclamation_mixed` |
| shocking_stat | `balanced` |
| contrast | `balanced` |

### result.json 完整示例

```json
{
  "schema_version": "1.0",
  "ok": true,
  "module_name": "05-narrative-perspective",
  "module_version": "0.1.0",
  "run_id": "run_20260225_001",
  "attempt": 1,
  "inputs_hash": "sha256:a1b2c3d4...",
  "outputs": [
    {
      "role": "narrative_constraints",
      "path": "narrative-constraints.json",
      "sha256": "b2c3d4e5...",
      "contract": "narrative-constraints.schema.json"
    },
    {
      "role": "text_control_profile",
      "path": "text-control-profile.json",
      "sha256": "c3d4e5f6..."
    },
    {
      "role": "generation_log",
      "path": "generation-log.json",
      "sha256": "d4e5f6a1..."
    }
  ],
  "metrics": {
    "beat_markers_count": 5,
    "beat_markers_valid": 5,
    "claim_length": 62,
    "catchphrases_count": 2,
    "forbidden_topics_count": 2,
    "retries": 0,
    "needs_review": false,
    "total_llm_calls": 1,
    "total_llm_tokens_in": 3200,
    "total_llm_tokens_out": 1800,
    "processing_time_sec": 12.5
  },
  "provenance": {
    "tool_versions": {
      "model_id": "claude-sonnet-4-20250514",
      "prompt_hash": "sha256:e5f6a1b2...",
      "output_schema_hash": "sha256:1a2b3c4d..."
    },
    "contracts_version": "1.0",
    "hostname": "mac-m1"
  },
  "error": null,
  "processing_time_sec": 12.5
}
```

---

## 四、文件落盘位置

```
runs/<run-id>/
├── artifacts/
│   └── 05-narrative-perspective/          # = output-dir
│       ├── result.json                    # 模块结果信封
│       ├── narrative-constraints.json     # 核心产出（叙事约束文档）
│       ├── text-control-profile.json      # 确定性派生（供 ⑧⑫ 消费）
│       └── generation-log.json            # LLM 调用记录
├── llm/
│   └── 05-narrative-perspective/          # LLM 全量落盘（审计用）
│       ├── attempt_1/
│       │   ├── request.json               # 完整 LLM 请求（含已渲染 messages）
│       │   ├── raw.txt                    # 原始 LLM 输出
│       │   ├── parsed.json                # 解析后 JSON
│       │   └── validate.json              # 规则校验结果
│       ├── attempt_1_retry_1/             # 重试记录（如有）
│       │   └── ...
│       └── attempt_1_retry_2/
│           └── ...
└── logs/
    └── 05-narrative-perspective/
        └── run.log
```

- `output-dir` 下的文件是正式产物（jobctl merge-result 引用）
- `llm/05-narrative-perspective/` 是审计用全量落盘（不在 result.json outputs 中）
- text-control-profile.json 为确定性派生，无 LLM 落盘

---

## 五、执行流程（步骤化）

### 5.1 run.py 执行流程

```
Step 1: 校验 input-manifest
  - schema 校验（validate_manifest）
  - inputs 中必须有 role=scene_index、role=media_metadata、role=movie_outline
  - 所有 inputs 文件存在性检查
  - 若 sha256 存在 → 校验匹配
  - params.template_id 必须在模板注册表中存在，否则 exit 30 NARR_INVALID_TEMPLATE
  - params.language 必须为 `en`，否则 exit 30 NARR_UNSUPPORTED_LANGUAGE（v0.1 仅支持英文）

Step 2: 读取输入
  - 解析 scene_index.json（JSON 损坏 → exit 30 NARR_SCENE_INDEX_CORRUPT）
    → 提取 sequences[]（id / start_sec / end_sec / duration_sec）
    → 构建 sequence_id 集合（用于 beat_markers 校验）
    → sequences 为空 → exit 30 NARR_EMPTY_SEQUENCES
    → 提取影片总时长：优先 scene_index.proxy_duration_sec；若缺失则 max(seq.end_sec for seq in sequences)
  - 解析 metadata.json（JSON 损坏 → exit 30 NARR_METADATA_CORRUPT）
    → 提取电影标题、时长
    → title fallback: format.tags.title → 文件名（去扩展名）→ "Unknown Title"
  - 读取 outline.txt → 纯文本（为空则 exit 30 NARR_EMPTY_OUTLINE）
  - 如有 topic_report → 加载，提取摘要字段
  - 如有 knowledge_base → 加载，提取相关条目

Step 3: 加载模板定义
  - 从内置模板注册表（templates.py）按 template_id 查找模板对象
  - 提取模板的 hook_type / tension_source / climax_positioning / closing_callback 默认值
  - 这些默认值在 LLM 生成失败时用于降级

Step 4: 构建 prompt
  - 加载 prompts/05-narrative-perspective/prompt.md
  - 填充变量：
    - {{template_id}} / {{template_name}} / {{template_description}}
    - {{movie_title}} / {{movie_duration_min}}
    - {{movie_outline}}
    - {{sequences_summary}}（scene_index sequences 的结构化摘要：id / 时间区间 / 对话摘要）
    - {{humor_density_cap}} / {{spoiler_strategy}} / {{language}}
    - {{default_hook_type}} / {{default_tension_source}} / {{default_climax_positioning}} / {{default_closing_callback}}
    - {{topic_summary}}（可选，有 topic_report 时注入）
    - {{knowledge_summary}}（可选，有 knowledge_base 时注入）
    - {{output_schema}}（output.schema.json 内容）
  - 渲染失败（模板变量缺失/文件不存在）→ exit 30 NARR_PROMPT_RENDER_FAILED
  - 计算 prompt_hash（SHA256 of rendered prompt）
  - 计算 output_schema_hash（SHA256 of output.schema.json）
  - 计算 params_hash（见第九节）
  - 计算 cache_key = sha256(inputs_hash + prompt_hash + output_schema_hash + model_id + params_hash)

Step 5: 调用 LLM（via $LLM_CALLBACK）
  - 落盘 request.json（含完整已渲染 messages + sampling_params + 所有 hash）
  - 执行：$LLM_CALLBACK --request request.json --output response.json
  - 失败（非零退出码）→ exit 10 NARR_LLM_CALL_FAILED（retryable，由编排层重试）
  - response.json 缺少 raw_text 字段 → exit 10 NARR_LLM_RESPONSE_INVALID（retryable）
  - 落盘 raw.txt（response.json 中的 raw_text）

Step 6: 解析 + 规则校验
  - JSON 解析 raw_text → 若失败进入重试（Step 5 重试，最多 2 次）
  - 落盘 parsed.json
  - 规则校验（见第八节）：
    - 字段完整性检查
    - 枚举合法性检查
    - 数值范围检查
    - 人称一致性检查
    - 模板-字段一致性检查
    - 禁区交叉检查

Step 7: 校验 beat_markers 与 scene_index 的绑定
  - 对每个 beat_marker：
    - 若 sequence_id 非 null → 检查是否在 sequence_id 集合中存在
    - 若 time_range 非 null → 检查 start < end 且 end ≤ 影片总时长
    - sequence_id 和 time_range 均为 null → 标记为无效
  - 校验失败的 marker 进入 Step 8 降级流程（不直接退出）

Step 8: 重试 / 降级
  - Step 6 规则校验失败 → 将失败原因注入 prompt，重试（最多 max_retries 次，默认 2）
  - 所有重试后仍失败 → 降级：
    - 使用模板默认值填充所有结构字段（default_hook_type / default_tension_source / default_climax_positioning / default_closing_callback / default_person）
    - 保留 LLM 生成的 claim / catchphrases（若可解析）
    - 设置 needs_review=true
    - → exit 0（ok=true，降级成功）
  - Step 7 beat_markers 校验失败 → 降级：
    - 移除无效 beat_markers
    - 基于当前 scene_index 确定性补点至 3 个：
      - hook → sequences[0].id（首序列）
      - climax → sequences[floor(len*0.75)].id（75% 位置序列）
      - close → sequences[-1].id（末序列）
    - 每个 fallback marker 的 intent 设为 "[auto-generated fallback] {beat_type} at {sequence_id}"
    - 设置 needs_review=true
    - → exit 0（ok=true，降级成功）
  - 降级补点后仍不足 3 个（sequences 不足 3 个）→ exit 20 NARR_BEAT_DEGRADATION_FAILED（degradable）

Step 9: 生成 text_control_profile
  - 调用 text_control.py 的确定性映射函数
  - 输入：narrative-constraints.json 的约束字段
  - 输出：text-control-profile.json（不调用 LLM）

Step 10: 写入产物 + 计算 SHA256
  - 写入 narrative-constraints.json
  - 写入 text-control-profile.json
  - 写入 generation-log.json
  - 计算所有产物 SHA256

Step 11: 写入 result.json
  - 调用 core.result.write_result
  - ok=true（即使 needs_review=true）
  - 落盘 validate.json
```

### 5.2 LLM 调用方式

**回调协议**：

```bash
$LLM_CALLBACK --request <request.json> --output <response.json>
```

**response.json（回调返回）**：

```json
{
  "model_id": "claude-sonnet-4-20250514",
  "raw_text": "...",
  "usage": { "input_tokens": 3200, "output_tokens": 1100 },
  "finish_reason": "end_turn",
  "timestamp": "2026-02-25T10:00:05Z"
}
```

**Mock 模式**：`LLM_MOCK=true` → 从 `prompts/05-narrative-perspective/fixtures/` 读取预定义响应。

---

## 六、Prompt 模板设计

### 6.1 目录结构

```
prompts/05-narrative-perspective/
├── prompt.md              # 唯一入口（含 system + user）
├── output.schema.json     # LLM 单次输出 schema 约束
└── fixtures/
    ├── example_input.json
    └── example_output.json
```

**原则**：一个 LLM 调用 = 一个 `prompt.md` 渲染 + 一个 `output.schema.json` 约束。遵循 Prompt Module 通用规范（见 08-scriptwriting-spec.md 第十七节）。

### 6.2 prompt.md 模板

```markdown
<system>
You are a narrative strategist for movie commentary videos.

Your job is to produce a narrative constraints document — not a script, not an outline.
The document defines HOW the commentary will be told: the central claim, the perspective,
the tone rules, the forbidden zones, and the beat markers that anchor the story to specific scenes.

Every field must be actionable. A claim like "this movie is great" is rejected.
A claim like "every escape in Fury Road is paid for in blood" is accepted.

You output valid JSON only, no markdown fences, no explanation.
</system>

<user>
# Task

Generate a narrative constraints document for a movie commentary video.

## Template

- **Template ID**: {{template_id}}
- **Template Name**: {{template_name}}
- **Template Description**: {{template_description}}
- **Default hook_type**: {{default_hook_type}}
- **Default tension_source**: {{default_tension_source}}
- **Default climax_positioning**: {{default_climax_positioning}}
- **Default closing_callback**: {{default_closing_callback}}

## Movie Information

- **Title**: {{movie_title}}
{{#if movie_duration_min}}- **Duration**: {{movie_duration_min}} minutes{{/if}}

## Movie Outline

{{movie_outline}}

## Scene Index Summary

The following sequences are available for beat_marker binding.
Use sequence_id values exactly as listed. For beats spanning multiple sequences, use time_range instead.

{{sequences_summary}}

{{#if topic_summary}}
## Topic Research Summary

{{topic_summary}}
{{/if}}

{{#if knowledge_summary}}
## Background Knowledge

{{knowledge_summary}}
{{/if}}

## Constraints

- **Language**: {{language}}
- **humor_density_cap**: {{humor_density_cap}} (range 0-5; 0 = no humor, 5 = dense)
- **spoiler_strategy**: {{spoiler_strategy}}

## Rules

1. `claim` must be a single, specific, falsifiable statement about this film — not a generic description
2. `catchphrases` must be ≤ 3 items; each must feel natural in spoken commentary
3. `forbidden_topics` must not appear in any beat_marker `intent`
4. `beat_markers` count must be between 3 and 7
5. Every beat_marker must have either a valid `sequence_id` (from the Scene Index above) or a `time_range`
6. `hook_type`, `tension_source`, `climax_positioning`, `closing_callback` must match the template defaults unless you have a strong reason — if you deviate, stay within the legal enum values
7. `person` must be consistent with the pronouns used in `catchphrases`

## Output Format

Respond with a single JSON object matching this schema:
{{output_schema}}
</user>
```

### 6.3 output.schema.json

```json
{
  "type": "object",
  "required": [
    "claim", "hook_type", "tension_source", "climax_positioning",
    "closing_callback", "person", "catchphrases", "forbidden_topics",
    "humor_density_cap", "spoiler_strategy", "beat_markers"
  ],
  "properties": {
    "claim": { "type": "string", "minLength": 20 },
    "hook_type": {
      "type": "string",
      "enum": ["provocative_question", "shocking_stat", "in_medias_res", "contrast", "countdown_start"]
    },
    "tension_source": {
      "type": "string",
      "enum": ["cumulative_cost", "time_pressure", "survival_stakes", "tactical_complexity",
               "system_cascade", "moral_dilemma", "villain_threat", "mystery_rules",
               "group_dynamics", "character_flaw", "ironic_gap"]
    },
    "climax_positioning": {
      "type": "string",
      "enum": ["final_sacrifice", "deadline_moment", "last_stand", "mission_complete",
               "total_collapse", "impossible_choice", "villain_checkmate", "rules_revealed",
               "trust_break", "transformation", "ultimate_roast"]
    },
    "closing_callback": {
      "type": "string",
      "enum": ["ironic_echo", "cost_tally", "survival_verdict", "mission_debrief",
               "system_warning", "moral_verdict", "villain_legacy", "rules_reminder",
               "group_fate", "growth_reflection", "cynical_punchline"]
    },
    "person": {
      "type": "string",
      "enum": ["first_person", "third_neutral", "third_sardonic"]
    },
    "catchphrases": {
      "type": "array",
      "items": { "type": "string", "minLength": 1, "maxLength": 50 },
      "maxItems": 3
    },
    "forbidden_topics": {
      "type": "array",
      "items": { "type": "string" },
      "maxItems": 10
    },
    "humor_density_cap": { "type": "integer", "minimum": 0, "maximum": 5 },
    "spoiler_strategy": {
      "type": "string",
      "enum": ["full_reveal", "hint_only", "no_spoiler"]
    },
    "beat_markers": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["beat_type", "intent", "emotion_tag"],
        "properties": {
          "beat_type": {
            "type": "string",
            "enum": ["hook", "escalation", "climax", "reveal", "payoff", "close"]
          },
          "sequence_id": { "type": ["string", "null"] },
          "time_range": {
            "type": ["object", "null"],
            "properties": {
              "start": { "type": "number", "minimum": 0 },
              "end": { "type": "number", "minimum": 0 }
            }
          },
          "intent": { "type": "string", "minLength": 10 },
          "emotion_tag": {
            "type": "string",
            "enum": ["tension", "humor", "sadness", "calm", "climax"]
          }
        }
      },
      "minItems": 3,
      "maxItems": 7
    }
  }
}
```

> **约束分层原则**：结构约束（类型/枚举/长度上限/数量上限）进 output.schema.json，由 JSON Schema 校验器执行；语义约束（模板-字段一致性/人称-代词一致性/禁区交叉/beat 绑定）留规则层（validator.py），由 Python 执行。越界处理统一为裁剪+记录 warning（不重试）。

---

## 七、失败分类与返回码

### 终止场景

| 错误场景 | error.code | error.tier | 退出码 |
|---------|------------|------------|--------|
| 输入文件不存在 | `NARR_FILE_NOT_FOUND` | unrecoverable | 30 |
| outline.txt 为空 | `NARR_EMPTY_OUTLINE` | unrecoverable | 30 |
| Schema 校验失败 | `NARR_INVALID_MANIFEST` | unrecoverable | 30 |
| template_id 不在枚举内 | `NARR_INVALID_TEMPLATE` | unrecoverable | 30 |
| language 非 `en` | `NARR_UNSUPPORTED_LANGUAGE` | unrecoverable | 30 |
| scene_index.json 解析失败 | `NARR_SCENE_INDEX_CORRUPT` | unrecoverable | 30 |
| metadata.json 解析失败 | `NARR_METADATA_CORRUPT` | unrecoverable | 30 |
| sequences 为空 | `NARR_EMPTY_SEQUENCES` | unrecoverable | 30 |
| prompt 渲染失败 | `NARR_PROMPT_RENDER_FAILED` | unrecoverable | 30 |
| LLM 回调失败 | `NARR_LLM_CALL_FAILED` | retryable | 10 |
| LLM response.json 缺少必要字段 | `NARR_LLM_RESPONSE_INVALID` | retryable | 10 |
| 所有重试后 JSON 解析仍失败 | `NARR_PARSE_FAILED` | unrecoverable | 30 |
| beat_markers 降级补点后仍不足 3 个 | `NARR_BEAT_DEGRADATION_FAILED` | degradable | 20 |

### 成功场景（exit 0，ok=true）

| 场景 | 行为 |
|------|------|
| 全部校验通过 | needs_review=false |
| 规则校验失败 → 重试后通过 | needs_review=false |
| 规则校验失败 → 降级为模板默认值 | needs_review=true |
| beat_markers 校验失败 → 确定性补点成功 | needs_review=true |
| 可选输入缺失 | 跳过对应上下文，needs_review=false |

---

## 八、质检规则（规则校验层）

### 8.1 规则校验（PRIMARY，确定性，零成本）

| 检查项 | 规则 | 失败行为 |
|--------|------|---------|
| 字段完整性 | 所有必填字段非空 | 重试 |
| claim 长度 | ≥ 20 字符 | 重试 |
| 枚举合法性 | hook_type / tension_source / climax_positioning / closing_callback / person / beat_type / emotion_tag / spoiler_strategy 在预定义枚举内 | 重试 |
| 模板-字段一致性 | template_id 与 hook_type / tension_source / climax_positioning / closing_callback 的合法组合（每个模板有允许的枚举子集） | 重试 |
| 数值范围 | humor_density_cap ∈ [0, 5]；catchphrases 每条 ≤ 50 字符；forbidden_topics ≤ 10 条 | 裁剪到范围边界 + 记录 warning |
| beat_markers 数量 | ∈ [3, 7] | 重试 |
| beat_markers 必含类型 | 至少 1 个 `hook` + 1 个 `climax` | 重试 |
| beat_markers 绑定 | 每个 marker 的 sequence_id 在 scene_index 中存在，或 time_range 在时长内 | 重试 |
| beat_markers intent | 每条 ≥ 10 字符 | 重试 |
| catchphrases 数量 | ≤ 3 | 由 output.schema 约束 |
| catchphrases 长度 | 每条 ≤ 50 字符 | 由 output.schema 约束 |
| 人称-代词一致性 | person=third_neutral/third_sardonic 时 catchphrases 不含 "I"/"my"/"me"；person=first_person 时不含 "he"/"she"/"they" 作主语 | 重试 |
| 禁区交叉检查 | forbidden_topics 关键词不出现在 beat_markers[].intent 中 | 重试 |
| forbidden_topics 数量 | ≤ 10 | 由 output.schema 约束 |

> **v1.0 扩展**：LLM 验证器（SECONDARY），仅处理规则层标记的冲突 + 语义抽检：
> - claim 可执行性：独立 LLM 判断"这个主张能具体指导写 5 段不同的稿子吗？"
> - beat_markers 可映射性：独立 LLM 判断每个 marker 是否能对应到具体场景
> - 约束自相矛盾：独立 LLM 检查 claim/禁区/剧透策略是否互相冲突
> - 建议生成模型与验证模型使用不同供应商/不同家族

### 8.2 模板注册表

12 个叙事角度模板。每个模板定义：
- `template_description` — prompt 渲染用的模板描述
- `allowed_*` — 该模板允许的枚举子集（LLM 可在子集内选择）
- `default_*` — 降级时使用的默认值（必须在 allowed 子集内）
- `default_person` / `default_humor_cap` — 模板级默认值

#### T01 `thrill_replay` — 爽点复盘

| 字段 | 值 |
|------|-----|
| template_description | 以视觉奇观和动作高潮为锚点，逐个复盘影片爽点，强调感官冲击与战术精妙 |
| allowed_hook_type | in_medias_res, shocking_stat |
| allowed_tension_source | survival_stakes, tactical_complexity |
| allowed_climax_positioning | last_stand, mission_complete |
| allowed_closing_callback | survival_verdict, mission_debrief |
| default_hook_type | in_medias_res |
| default_tension_source | survival_stakes |
| default_climax_positioning | last_stand |
| default_closing_callback | survival_verdict |
| default_person | third_neutral |
| default_humor_cap | 2 |

#### T02 `countdown` — 倒计时压力锅

| 字段 | 值 |
|------|-----|
| template_description | 以明确的时间限制为叙事引擎，逐步压缩剩余时间，制造窒息感 |
| allowed_hook_type | countdown_start, in_medias_res |
| allowed_tension_source | time_pressure |
| allowed_climax_positioning | deadline_moment, last_stand |
| allowed_closing_callback | survival_verdict, cost_tally |
| default_hook_type | countdown_start |
| default_tension_source | time_pressure |
| default_climax_positioning | deadline_moment |
| default_closing_callback | survival_verdict |
| default_person | third_neutral |
| default_humor_cap | 1 |

#### T03 `survival_route` — 生存闯关

| 字段 | 值 |
|------|-----|
| template_description | 以求生/逃亡路线为主线，每个关卡消耗资源或牺牲同伴，强调生存代价 |
| allowed_hook_type | in_medias_res, provocative_question |
| allowed_tension_source | survival_stakes |
| allowed_climax_positioning | last_stand, final_sacrifice |
| allowed_closing_callback | survival_verdict, cost_tally |
| default_hook_type | in_medias_res |
| default_tension_source | survival_stakes |
| default_climax_positioning | last_stand |
| default_closing_callback | survival_verdict |
| default_person | third_neutral |
| default_humor_cap | 1 |

#### T04 `mission_procedure` — 任务拆解

| 字段 | 值 |
|------|-----|
| template_description | 将复杂任务拆解为步骤，逐步展示战术执行与意外变数 |
| allowed_hook_type | shocking_stat, in_medias_res |
| allowed_tension_source | tactical_complexity |
| allowed_climax_positioning | mission_complete, last_stand |
| allowed_closing_callback | mission_debrief, survival_verdict |
| default_hook_type | shocking_stat |
| default_tension_source | tactical_complexity |
| default_climax_positioning | mission_complete |
| default_closing_callback | mission_debrief |
| default_person | third_neutral |
| default_humor_cap | 2 |

#### T05 `system_chain` — 灾难链式反应

| 字段 | 值 |
|------|-----|
| template_description | 追踪系统性灾难的级联传播，每个环节失败触发下一个更大的崩溃 |
| allowed_hook_type | shocking_stat, countdown_start |
| allowed_tension_source | system_cascade |
| allowed_climax_positioning | total_collapse, deadline_moment |
| allowed_closing_callback | system_warning, cost_tally |
| default_hook_type | shocking_stat |
| default_tension_source | system_cascade |
| default_climax_positioning | total_collapse |
| default_closing_callback | system_warning |
| default_person | third_neutral |
| default_humor_cap | 0 |

#### T06 `cost_ledger` — 代价论

| 字段 | 值 |
|------|-----|
| template_description | 以"代价"为核心视角，追踪每次选择付出的牺牲，最终清算总账 |
| allowed_hook_type | provocative_question, contrast |
| allowed_tension_source | cumulative_cost |
| allowed_climax_positioning | final_sacrifice, impossible_choice |
| allowed_closing_callback | cost_tally, ironic_echo |
| default_hook_type | provocative_question |
| default_tension_source | cumulative_cost |
| default_climax_positioning | final_sacrifice |
| default_closing_callback | cost_tally |
| default_person | third_neutral |
| default_humor_cap | 1 |

#### T07 `moral_choice` — 选择题审判

| 字段 | 值 |
|------|-----|
| template_description | 聚焦道德困境与两难抉择，每个选择都有不可逆后果 |
| allowed_hook_type | provocative_question, contrast |
| allowed_tension_source | moral_dilemma |
| allowed_climax_positioning | impossible_choice, final_sacrifice |
| allowed_closing_callback | moral_verdict, ironic_echo |
| default_hook_type | provocative_question |
| default_tension_source | moral_dilemma |
| default_climax_positioning | impossible_choice |
| default_closing_callback | moral_verdict |
| default_person | third_neutral |
| default_humor_cap | 0 |

#### T08 `villain_game` — 反派剧本

| 字段 | 值 |
|------|-----|
| template_description | 从反派视角解读剧情，展示猎杀游戏的规则与反派的战术优势 |
| allowed_hook_type | in_medias_res, provocative_question |
| allowed_tension_source | villain_threat |
| allowed_climax_positioning | villain_checkmate, last_stand |
| allowed_closing_callback | villain_legacy, cynical_punchline |
| default_hook_type | in_medias_res |
| default_tension_source | villain_threat |
| default_climax_positioning | villain_checkmate |
| default_closing_callback | villain_legacy |
| default_person | third_sardonic |
| default_humor_cap | 2 |

#### T09 `rules_explainer` — 规则科普

| 字段 | 值 |
|------|-----|
| template_description | 拆解影片世界观/机制/怪物设定，逐步揭示规则体系 |
| allowed_hook_type | shocking_stat, provocative_question |
| allowed_tension_source | mystery_rules |
| allowed_climax_positioning | rules_revealed, villain_checkmate |
| allowed_closing_callback | rules_reminder, system_warning |
| default_hook_type | shocking_stat |
| default_tension_source | mystery_rules |
| default_climax_positioning | rules_revealed |
| default_closing_callback | rules_reminder |
| default_person | third_neutral |
| default_humor_cap | 2 |

#### T10 `ensemble_stress` — 群像众生相

| 字段 | 值 |
|------|-----|
| template_description | 封闭空间/群体压力下的众生相，追踪群体动力与信任崩塌 |
| allowed_hook_type | in_medias_res, contrast |
| allowed_tension_source | group_dynamics |
| allowed_climax_positioning | trust_break, impossible_choice |
| allowed_closing_callback | group_fate, moral_verdict |
| default_hook_type | in_medias_res |
| default_tension_source | group_dynamics |
| default_climax_positioning | trust_break |
| default_closing_callback | group_fate |
| default_person | third_neutral |
| default_humor_cap | 1 |

#### T11 `character_arc` — 角色成长弧

| 字段 | 值 |
|------|-----|
| template_description | 追踪单主角从缺陷到蜕变的完整弧线，强调内在转变 |
| allowed_hook_type | contrast, provocative_question |
| allowed_tension_source | character_flaw |
| allowed_climax_positioning | transformation, impossible_choice |
| allowed_closing_callback | growth_reflection, ironic_echo |
| default_hook_type | contrast |
| default_tension_source | character_flaw |
| default_climax_positioning | transformation |
| default_closing_callback | growth_reflection |
| default_person | third_neutral |
| default_humor_cap | 2 |

#### T12 `cynical_roast` — 毒舌吐槽

| 字段 | 值 |
|------|-----|
| template_description | 以反讽/批判视角解构影片，用毒舌金句做价值裁决 |
| allowed_hook_type | provocative_question, shocking_stat |
| allowed_tension_source | ironic_gap |
| allowed_climax_positioning | ultimate_roast, villain_checkmate |
| allowed_closing_callback | cynical_punchline, ironic_echo |
| default_hook_type | provocative_question |
| default_tension_source | ironic_gap |
| default_climax_positioning | ultimate_roast |
| default_closing_callback | cynical_punchline |
| default_person | third_sardonic |
| default_humor_cap | 4 |

### 枚举定义

**hook_type**：
- `provocative_question` — 抛出核心问题
- `shocking_stat` — 震撼数据/事实
- `in_medias_res` — 从高潮切入
- `contrast` — 强烈对比
- `countdown_start` — 倒计时开始

**tension_source**：
- `cumulative_cost` — 累积代价
- `time_pressure` — 时间压力
- `survival_stakes` — 生存赌注
- `tactical_complexity` — 战术复杂度
- `system_cascade` — 系统级联
- `moral_dilemma` — 道德困境
- `villain_threat` — 反派威胁
- `mystery_rules` — 神秘规则
- `group_dynamics` — 群体动力
- `character_flaw` — 角色缺陷
- `ironic_gap` — 反讽落差

**climax_positioning**：
- `final_sacrifice` — 最终牺牲
- `deadline_moment` — 截止时刻
- `last_stand` — 最后一搏
- `mission_complete` — 任务完成
- `total_collapse` — 全面崩溃
- `impossible_choice` — 不可能的选择
- `villain_checkmate` — 反派将杀
- `rules_revealed` — 规则揭晓
- `trust_break` — 信任崩塌
- `transformation` — 蜕变
- `ultimate_roast` — 终极吐槽

**closing_callback**：
- `ironic_echo` — 反讽回响
- `cost_tally` — 代价清算
- `survival_verdict` — 生存裁决
- `mission_debrief` — 任务复盘
- `system_warning` — 系统警告
- `moral_verdict` — 道德裁决
- `villain_legacy` — 反派遗产
- `rules_reminder` — 规则提醒
- `group_fate` — 群体命运
- `growth_reflection` — 成长反思
- `cynical_punchline` — 毒舌金句

---

## 九、幂等 / resume / 缓存

### resume

| 场景 | 行为 |
|------|------|
| `--resume` | 检查 llm/ 下 validate.json(overall_passed=true) **且** validate.json 中记录的 cache_key 与当前 5 要素计算的 cache_key 一致 → 跳过 LLM 调用，直接用 parsed.json；cache_key 不匹配 → 视为参数变更，强制重新调用 LLM |
| `--force` | 删除全部产物 + llm 落盘，重跑 |
| attempt > 1 | 编排层传新 output-dir |

### 缓存键

```
cache_key = sha256(inputs_hash + prompt_hash + output_schema_hash + model_id + params_hash)
```

**params_hash 包含**：template_id, temperature, max_tokens, humor_density_cap, spoiler_strategy, language。

---

## 十、LLM 全量落盘

### request.json

```json
{
  "timestamp": "2026-02-25T10:00:00Z",
  "model_id": "claude-sonnet-4-20250514",
  "messages": [
    { "role": "system", "content": "You are a professional movie commentary narrative designer..." },
    { "role": "user", "content": "# Task\n\nGenerate a narrative constraint document..." }
  ],
  "sampling_params": { "temperature": 0.7, "max_tokens": 4000, "stop": null },
  "prompt_template": "prompt.md",
  "prompt_hash": "sha256:e5f6...",
  "output_schema_hash": "sha256:1a2b...",
  "variables": {
    "template_id": "cost_ledger",
    "movie_title": "Mad Max: Fury Road",
    "total_sequences": 85
  },
  "cache_key": "sha256:..."
}
```

### validate.json

```json
{
  "schema_valid": true,
  "cache_key": "sha256:...",
  "rule_checks": {
    "field_completeness": { "passed": true },
    "enum_legality": { "passed": true },
    "value_ranges": { "passed": true },
    "template_field_consistency": { "passed": true },
    "person_pronoun_consistency": { "passed": true },
    "forbidden_cross_check": { "passed": true },
    "beat_markers_count": { "passed": true, "count": 5 },
    "beat_markers_binding": { "passed": true, "valid": 5, "total": 5 },
    "beat_markers_required_types": { "passed": true, "has_hook": true, "has_climax": true },
    "claim_length": { "passed": true, "length": 62 }
  },
  "overall_passed": true,
  "needs_review": false,
  "model_id": "claude-sonnet-4-20250514",
  "usage": { "input_tokens": 3200, "output_tokens": 1800 }
}
```

---

## 十一、模块内部结构

```
modules/05-narrative-perspective/
├── run.py              # CLI 入口
├── __init__.py
├── lib/
│   ├── __init__.py
│   ├── templates.py    # 模板注册表（12 模板 + 枚举定义 + 校验）
│   ├── generator.py    # LLM 调用 + prompt 渲染
│   ├── validator.py    # 规则校验（字段/枚举/范围/一致性）
│   ├── text_control.py # 确定性 text_control_profile 映射
│   └── beat_checker.py # beat_markers vs scene_index 校验
├── module.yaml
└── tests/
    ├── test_templates.py
    ├── test_validator.py
    ├── test_text_control.py
    └── test_beat_checker.py
```

### module.yaml

```yaml
name: 05-narrative-perspective
version: 0.1.0
stage: P2
type: prompt
description: 叙事视角生成（LLM 推理 + Python 规则校验 + 确定性派生）
runtime: local
dependencies:
  external: []
  python: []
inputs:
  - role: scene_index
  - role: media_metadata
  - role: movie_outline
  - role: topic_report
    optional: true
  - role: knowledge_base
    optional: true
outputs:
  - role: narrative_constraints
  - role: text_control_profile
  - role: generation_log
```

---

## 十二、Schema 文件关系

| Schema | 路径 | 用途 |
|--------|------|------|
| `contracts/narrative-constraints.schema.json` | 业务契约 | 校验完整 narrative-constraints.json 产物 |
| `prompts/05-narrative-perspective/output.schema.json` | LLM 约束 | 校验 LLM 返回 JSON（不含 schema_version/template_name/needs_review/generation_metadata） |

两者 hash 均写入 `result.json provenance.tool_versions`。

---

## 十三、core 库集成

| 功能 | core 模块 |
|------|----------|
| 校验 input-manifest | `core.schema.validate_manifest` |
| 写入 result.json | `core.result.write_result` |
| SHA256 | `core.hashing.file_sha256` |
| 日志 | `core.log` |
| 路径 | `core.paths` |

**不使用**: `core.job`

---

## 十四、测试策略

### 单元测试

| 测试 | 覆盖 |
|------|------|
| `test_templates.py` | 模板注册表完整性、枚举合法性、模板-字段组合校验 |
| `test_validator.py` | 字段完整性、枚举、范围、人称-代词一致性、禁区交叉、claim 长度 |
| `test_text_control.py` | 所有映射规则覆盖（每种 tension_source / hook_type / person 组合） |
| `test_beat_checker.py` | sequence_id 存在性、time_range 范围、数量约束、必含类型 |

### 集成测试（Mock LLM）

| 测试 | 覆盖 |
|------|------|
| mock → 正常生成 | 黄金路径：LLM 返回合法 JSON → 校验通过 → 产物写入 |
| mock → 校验失败 → 重试 → 通过 | 重试路径 |
| mock → 全部重试失败 → 降级 | 降级路径：模板默认值 + needs_review=true |
| mock → JSON 解析失败 → exit 30 | 错误路径 |
| `--resume` 跳过已完成 | resume 路径 |
| `--force` 清理重跑 | force 路径 |
| request.json 审计完整性 | 落盘校验 |
| text-control-profile 派生正确性 | 映射校验 |
| jobctl merge-result → validate | 集成校验 |

`LLM_MOCK=true` → 从 `prompts/05-narrative-perspective/fixtures/` 读预定义响应。

---

## 十五、Oracle 审核记录

### 审核轮次 1（v0.1 → v0.2）

- 审核时间：2026-02-25
- 评定：FAIL（3 CRITICAL + 6 MAJOR + 1 MINOR）
- 修复版本：v0.2

| # | 级别 | 问题 | 修复 |
|---|------|------|------|
| 1 | CRITICAL | 模板注册表字段不足（缺 description/default_*/allowed_climax/closing） | 8.2 扩展为 12 个独立模板卡片，补齐全部 default_* 和 allowed_* |
| 2 | CRITICAL | 降级与退出码语义冲突（Step 7 exit 20 vs Step 8 降级成功） | 固化矩阵：降级成功=exit 0+needs_review=true；降级失败=exit 20 |
| 3 | CRITICAL | beat_markers 降级用模板默认值无法绑定当前影片 | 改为基于 scene_index 确定性补点（首/75%/末序列） |
| 4 | MAJOR | 影片时长取 sequences[-1].end_sec 脆弱 | 优先 proxy_duration_sec，fallback max(end_sec)，空序列 exit 30 |
| 5 | MAJOR | 模板-字段一致性规则缺 climax/closing 允许值 | 在 #1 中一并补齐 allowed_climax_positioning / allowed_closing_callback |
| 6 | MAJOR | text_control_profile 映射不完备 | 补全 11 种 tension_source 的 connector_set + tempo 优先级规则 |
| 7 | MAJOR | output.schema claim ≥10 vs 规则层 ≥20 不一致 | schema 统一为 ≥20；catchphrases maxLength:50 / forbidden_topics maxItems:10 进 schema；越界统一裁剪+warning |
| 8 | MAJOR | 错误分类缺 scene_index/metadata 损坏、LLM response 无效、prompt 渲染失败 | 补齐 5 个新错误码 |
| 9 | MAJOR | resume 不校验缓存键一致性 | resume 必须比对 cache_key；validate.json 新增 cache_key 字段 |
| 10 | MINOR | 非英文输入无明确处理 | Step 1 增加 language!=en → exit 30 NARR_UNSUPPORTED_LANGUAGE |

### Open Questions 决策

| # | 问题 | 决策 | 理由 |
|---|------|------|------|
| Q1 | beat 校验失败后退出码？ | 降级成功=exit 0（ok=true, needs_review=true）；降级也失败=exit 20 | 编排层只需判断 exit code，needs_review 由人工审核流程处理 |
| Q2 | 模板默认 beat 来源？ | 完全由 scene_index 做确定性 fallback（首/75%/末序列），不依赖模板预定义 beat | 模板无法预知具体影片的 sequence_id |
| Q3 | v0.1 非英文输入？ | 硬失败 exit 30 NARR_UNSUPPORTED_LANGUAGE | v0.1 prompt 和校验规则均假设英文，best-effort 会产生不可预测行为 |

---

## 十六、接口关系

### 上游

| 来源 | 角色 | 用途 |
|------|------|------|
| 03-note-taking | scene_index | 场景索引（sequences + shots + dialogue） |
| 00-media-ingest | media_metadata | 时长/标题 |
| 用户 | movie_outline | 剧情大纲 |
| 01-topic-selection | topic_report | 选题报告（可选） |
| 04-research | knowledge_base | 知识库（可选） |

### 下游

| 消费 | 角色 | 用途 |
|------|------|------|
| ⑥ 节拍结构 | narrative_constraints | beat_markers → 章节边界 |
| ⑧ 写稿修辞 | narrative_constraints + text_control_profile | 叙事约束 + 文本控制 |
| ⑨ 镜头规划 | narrative_constraints | beat_markers → 镜头匹配时间约束 |
| ⑫ 配音合成 | text_control_profile | 语速/断句/连接词风格 |

---

## 十七、v0.1 限制与后续完善点

以下功能在 v0.1 中**不实现**，标记为后续完善：

| 功能 | 目标版本 | 说明 |
|------|---------|------|
| Best-of-N 多候选生成 | v1.0 | 生成 3-5 个候选，pairwise ranking 选最优 |
| 独立 Critic（异源 LLM） | v1.0 | 异家族模型做"找矛盾/找空泛/找不可执行" |
| Pairwise Ranking | v1.0 | 成对比较选最优候选，比绝对打分更抗尺度漂移 |
| 最小修复重写 | v1.0 | 对 critic 指出的问题做定向重写，只改被点名字段 |
| LLM 语义验证器 | v1.0 | claim 可执行性、beat_markers 可映射性、约束自相矛盾检查 |
| LLM 自动模板选择 | v1.0 | LLM 分析影片后推荐 1-2 个最匹配模板 |
| NLI 一致性模型 | v1.5 | 自然语言推断模型对 claim 与 beat_markers 做蕴含/矛盾判断 |
| 对抗性评审 | v1.5 | 两个 LLM 实例辩论收敛到更稳健视角 |
| 视角漂移检测 | v2.0 | ⑧ 每完成一段自动检查是否偏离 ⑤ 约束（代词/时态/认知动词） |
| 论证结构分析 | v2.0 | 检查主张是否有足够证据支撑 |
| 模板库扩展 | v2.0 | 战术复盘、灾难机理科普等变体模板 |

---

> **使用说明**: 本规格随实现推进更新。Oracle 审核后补充第十五节。
