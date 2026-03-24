# ⑥ 节拍结构（06-beat-structure）— 实现规格

> 版本: 0.2 | 状态: Oracle 审核通过（已修复） | 作者: Jimi

---

## 一、模块概要

| 项 | 说明 |
|----|------|
| 模块名 | `06-beat-structure` |
| 类型 | Prompt Module（LLM 推理 + Python 规则校验） |
| 阶段 | P2 |
| 职责 | 将⑤的叙事约束 + ③的场景索引转化为可执行节拍表（beat sheet），分配各章节时间预算，标记伏笔/兑现对，为⑧提供字数约束，为⑨提供段落目标，为⑯提供 YouTube 章节时间戳原始数据 |
| 入口 | `modules/06-beat-structure/run.py` |
| 版本定位 | **v0.1（最小可用版）**：固定结构配方 + 单次 LLM 生成 + 规则校验 |

### v0.1 vs v1.0

| 能力 | v0.1（当前） | v1.0（完整版） |
|------|-------------|---------------|
| 配方选择 | 由 template_id 确定性映射（3 种配方） | LLM 分析叙事约束后推荐配方 + 用户确认 |
| 生成策略 | 单次 LLM 生成 + 规则校验 | Best-of-N 多候选 + 独立 Critic + 最小修复重写 |
| 门控 | 规则校验（字段完整/范围/绑定/配对） | 两层门控（规则 + 异源 LLM 验证器） |
| 情绪曲线联动 | 不依赖⑦ | ⑦情绪曲线验证节拍密度，反馈调整段落边界 |
| 伏笔识别 | 依赖 LLM 对剧情的理解 | + ③ CLIP 向量检索辅助识别视觉层伏笔 |
| 章节边界 | 基于 beat_markers 推导 | + 语义可映射性检查 |

---

## 二、CLI 参数定义

严格遵循架构统一接口，**不添加模块专有 CLI 参数**：

```bash
python modules/06-beat-structure/run.py \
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
  "module_name": "06-beat-structure",
  "module_version": "0.1.0",
  "run_id": "run_20260225_001",
  "attempt": 1,
  "params": {
    "target_duration_sec": 420,
    "words_per_sec": 2.5,
    "language": "en",
    "temperature": 0.7,
    "max_tokens": 4000,
    "model_id": null,
    "max_retries": 2
  },
  "inputs": [
    {
      "role": "narrative_constraints",
      "path": "runs/run_20260225_001/artifacts/05-narrative-perspective/narrative-constraints.json",
      "sha256": "a1b2c3..."
    },
    {
      "role": "scene_index",
      "path": "runs/run_20260225_001/artifacts/03-note-taking/scene_index.json",
      "sha256": "d4e5f6..."
    },
    {
      "role": "media_metadata",
      "path": "runs/run_20260225_001/artifacts/00-media-ingest/metadata.json",
      "sha256": "g7h8i9..."
    },
    {
      "role": "movie_outline",
      "path": "runs/run_20260225_001/artifacts/user-input/outline.txt",
      "sha256": "j1k2l3..."
    },
    {
      "role": "text_control_profile",
      "path": "runs/run_20260225_001/artifacts/05-narrative-perspective/text-control-profile.json",
      "sha256": "m4n5o6..."
    }
  ]
}
```

**必填 params**：
- `target_duration_sec`（范围 [180, 600]，默认 `420`）— 目标视频总时长（秒）

**可选 params（有默认值）**：
- `words_per_sec`（默认 `2.5`）— 语速（字/秒），用于换算 target_words；参与 params_hash
- `language`（默认 `en`）— v0.1 仅支持英文
- `temperature`（默认 `0.7`）— LLM 采样温度，参与 params_hash
- `max_tokens`（默认 `4000`）— LLM 最大生成 token 数
- `model_id`（默认 `null`）— LLM 模型 ID，null 时使用编排层默认模型
- `max_retries`（默认 `2`）— LLM 生成失败最大重试次数

**必填 inputs**：
- `role: narrative_constraints` — ⑤ 输出的叙事约束文档
- `role: scene_index` — ③ 输出的场景索引
- `role: media_metadata` — ⓪ 输出的媒体元数据 JSON
- `role: movie_outline` — 用户提供的电影大纲（纯文本）

**可选 inputs**：
- `role: text_control_profile` — ⑤ 输出的文本控制档案（有则注入 prompt 上下文）

---

## 三、输入 / 输出 Schema 字段

### 输入角色

| 角色 | 来源模块 | 必填 | 说明 |
|------|----------|------|------|
| `narrative_constraints` | `05-narrative-perspective` | ✅ | 叙事约束文档（含 template_id / beat_markers） |
| `scene_index` | `03-note-taking` | ✅ | 场景索引（含 sequences/shots/dialogue） |
| `media_metadata` | `00-media-ingest` | ✅ | 媒体元数据（时长/标题等） |
| `movie_outline` | 用户提供 | ✅ | 电影大纲（纯文本，UTF-8） |
| `text_control_profile` | `05-narrative-perspective` | ❌ | 文本控制档案（可选，注入 prompt） |

### 输出产物（写入 output-dir）

| 角色 | 文件名 | 格式 | 说明 |
|------|--------|------|------|
| `beat_sheet` | `beat-sheet.json` | JSON | 核心产出：节拍表（章节列表） |
| `generation_log` | `generation-log.json` | JSON | LLM 调用审计记录 |

### beat-sheet.json 完整示例

```json
{
  "schema_version": "1.0",
  "target_duration_sec": 420.0,
  "actual_duration_sec": 418.5,
  "duration_deviation_pct": 0.36,
  "total_chapters": 5,
  "total_words": 1047,
  "words_per_sec": 2.5,
  "structure_recipe": "five_act_action",
  "chapters": [
    {
      "chapter_id": "ch_001",
      "chapter_label": "Opening Hook: The Wasteland Awakens",
      "section": "hook",
      "target_duration_sec": 21.0,
      "target_words": 52,
      "segment_goal": "Shock the audience into the world — no context, pure chaos, immediate danger.",
      "sequence_id_range": ["seq_001", "seq_002", "seq_003"],
      "time_range": { "start": 0.0, "end": 180.0 },
      "beat_marker_refs": ["hook"],
      "foreshadow_payoff": {
        "type": "foreshadow",
        "pair_id": "fp_001",
        "description": "Max's war rig chains — hinting at the cost of freedom motif"
      },
      "chapter_tags": ["action", "world-building"],
      "emotion_arc": "tension"
    },
    {
      "chapter_id": "ch_002",
      "chapter_label": "The Escape Plan",
      "section": "setup",
      "target_duration_sec": 63.0,
      "target_words": 158,
      "segment_goal": "Establish the stakes — who is running, what they are running from, and what it will cost.",
      "sequence_id_range": ["seq_004", "seq_005", "seq_006", "seq_007", "seq_008"],
      "time_range": { "start": 180.0, "end": 720.0 },
      "beat_marker_refs": ["escalation"],
      "foreshadow_payoff": null,
      "chapter_tags": ["setup", "character"],
      "emotion_arc": "tension"
    },
    {
      "chapter_id": "ch_003",
      "chapter_label": "The Long Road: Sacrifice After Sacrifice",
      "section": "escalation",
      "target_duration_sec": 231.0,
      "target_words": 578,
      "segment_goal": "Each mile costs someone something — the audience should feel the ledger growing heavier.",
      "sequence_id_range": ["seq_009", "seq_010", "seq_011", "seq_012", "seq_013", "seq_014", "seq_015", "seq_042"],
      "time_range": { "start": 720.0, "end": 4320.0 },
      "beat_marker_refs": ["escalation"],
      "foreshadow_payoff": {
        "type": "payoff",
        "pair_id": "fp_001",
        "description": "Splendid Angharad's death — the chains of freedom demand their first payment"
      },
      "chapter_tags": ["action", "sacrifice", "twist"],
      "emotion_arc": "climax"
    },
    {
      "chapter_id": "ch_004",
      "chapter_label": "The Final Reckoning",
      "section": "reveal",
      "target_duration_sec": 63.0,
      "target_words": 158,
      "segment_goal": "Every character pays their price — the audience understands freedom was never free.",
      "sequence_id_range": ["seq_078", "seq_079", "seq_080"],
      "time_range": { "start": 4320.0, "end": 4860.0 },
      "beat_marker_refs": ["climax"],
      "foreshadow_payoff": null,
      "chapter_tags": ["climax", "action"],
      "emotion_arc": "climax"
    },
    {
      "chapter_id": "ch_005",
      "chapter_label": "The Ledger Never Closes",
      "section": "closing",
      "target_duration_sec": 40.5,
      "target_words": 101,
      "segment_goal": "Freedom is won but the cost is permanent — leave the audience with the weight of the bill.",
      "sequence_id_range": ["seq_083", "seq_084", "seq_085"],
      "time_range": { "start": 4860.0, "end": 5400.0 },
      "beat_marker_refs": ["close"],
      "foreshadow_payoff": null,
      "chapter_tags": ["resolution", "reflection"],
      "emotion_arc": "calm"
    }
  ],
  "foreshadow_payoff_pairs": [
    {
      "pair_id": "fp_001",
      "foreshadow_chapter_id": "ch_001",
      "payoff_chapter_id": "ch_003",
      "description": "Max's chains foreshadow Splendid Angharad's death as the first payment of the freedom ledger"
    }
  ],
  "needs_review": false,
  "generation_metadata": {
    "model_id": "claude-sonnet-4-20250514",
    "prompt_hash": "sha256:f1e2d3c4...",
    "output_schema_hash": "sha256:2b3c4d5e...",
    "params_hash": "sha256:8a9b0c1d..."
  }
}
```

### beat-sheet.json 顶层字段说明

| 字段 | 类型 | 必填 | 说明 | 校验规则 |
|------|------|------|------|---------|
| `schema_version` | string | ✅ | 固定 `"1.0"` | — |
| `target_duration_sec` | float | ✅ | 目标总时长（秒） | 范围 [180, 600] |
| `actual_duration_sec` | float | ✅ | 各章节 target_duration_sec 之和 | 与 target 偏差 ≤ ±20% |
| `duration_deviation_pct` | float | ✅ | `abs(actual - target) / target * 100` | — |
| `total_chapters` | int | ✅ | 章节总数 | 范围 [3, 8] |
| `total_words` | int | ✅ | 各章节 target_words 之和 | — |
| `words_per_sec` | float | ✅ | 语速（字/秒） | 来自 manifest params |
| `structure_recipe` | string | ✅ | 使用的结构配方 ID | 枚举：`five_act_action` / `three_act_drama` / `mystery_reveal` |
| `chapters` | array | ✅ | 章节列表 | 数量 ∈ [3, 8] |
| `foreshadow_payoff_pairs` | array | ✅ | 伏笔/兑现配对列表 | 每个 foreshadow 必须有对应 payoff |
| `needs_review` | bool | ✅ | 是否需要人工审核 | — |
| `generation_metadata` | object | ✅ | 生成元数据 | 含 model_id / prompt_hash / output_schema_hash / params_hash |

### chapters[] 字段说明

| 字段 | 类型 | 必填 | 说明 | 校验规则 |
|------|------|------|------|---------|
| `chapter_id` | string | ✅ | 章节 ID，格式 `ch_NNN` | 唯一，三位零填充 |
| `chapter_label` | string | ✅ | 章节短标题（供⑯直接用于 YouTube 章节） | 非空 |
| `section` | string | ✅ | 所属结构段 | 枚举（见配方定义） |
| `target_duration_sec` | float | ✅ | 该章节目标时长（秒） | > 0 |
| `target_words` | int | ✅ | 目标字数 = `round(target_duration_sec × words_per_sec)` | > 0 |
| `segment_goal` | string | ✅ | 段落目标（观众应感受/理解什么） | ≥ 15 字符 |
| `sequence_id_range` | string[] | ✅* | 该章节覆盖的③序列 ID 列表 | 值必须在 scene_index 中存在 |
| `time_range` | object | ✅* | `{start: float, end: float}`，影片时间区间 | start < end，在影片时长内 |
| `beat_marker_refs` | string[] | ✅ | 引用⑤ beat_markers 的 beat_type 值 | 值必须在 beat_type 枚举内 |

> **注意**：设计文档（`06-structure-结构设计.md`）中 `beat_marker_refs` 描述为引用"节拍 ID"，但⑤的 `narrative-constraints.schema.json` 中 beat_markers 无独立 ID 字段，仅有 `beat_type`。本 spec 统一为引用 `beat_type` 值（枚举：`hook/escalation/climax/reveal/payoff/close`）。
| `foreshadow_payoff` | object\|null | ✅ | 伏笔/兑现标记，无则 null | 见下方子字段 |
| `chapter_tags` | string[] | ✅ | 章节标签（供⑯ YouTube 章节标题使用） | 非空数组 |
| `emotion_arc` | string | ✅ | 预期情绪 | 枚举：`tension` / `humor` / `sadness` / `calm` / `climax` / `awe` |

> \* `sequence_id_range` 和 `time_range` 至少填一个。优先使用 `sequence_id_range`；当章节跨越多个序列且边界模糊时同时填写两者。

### foreshadow_payoff 子字段

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `type` | string | ✅ | `"foreshadow"` 或 `"payoff"` |
| `pair_id` | string | ✅ | 配对 ID，格式 `fp_NNN`，foreshadow 与 payoff 共享同一 pair_id |
| `description` | string | ✅ | 伏笔/兑现内容描述 |

### foreshadow_payoff_pairs[] 字段说明

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `pair_id` | string | ✅ | 配对 ID |
| `foreshadow_chapter_id` | string | ✅ | 埋伏笔的章节 ID |
| `payoff_chapter_id` | string | ✅ | 兑现伏笔的章节 ID |
| `description` | string | ✅ | 配对关系描述 |

### result.json 完整示例

```json
{
  "schema_version": "1.0",
  "ok": true,
  "module_name": "06-beat-structure",
  "module_version": "0.1.0",
  "run_id": "run_20260225_001",
  "attempt": 1,
  "inputs_hash": "sha256:b2c3d4e5...",
  "outputs": [
    {
      "role": "beat_sheet",
      "path": "beat-sheet.json",
      "sha256": "c3d4e5f6..."
    },
    {
      "role": "generation_log",
      "path": "generation-log.json",
      "sha256": "d4e5f6a1..."
    }
  ],
  "metrics": {
    "total_chapters": 5,
    "total_words": 1047,
    "actual_duration_sec": 418.5,
    "target_duration_sec": 420.0,
    "duration_deviation_pct": 0.36,
    "structure_recipe": "five_act_action",
    "foreshadow_payoff_pairs_count": 1,
    "sequences_covered": 19,
    "sequences_total": 85,
    "needs_review": false,
    "retries": 0,
    "total_llm_calls": 1,
    "total_llm_tokens_in": 3800,
    "total_llm_tokens_out": 2100,
    "processing_time_sec": 14.2
  },
  "provenance": {
    "tool_versions": {
      "model_id": "claude-sonnet-4-20250514",
      "prompt_hash": "sha256:f1e2d3c4...",
      "output_schema_hash": "sha256:2b3c4d5e..."
    },
    "contracts_version": "1.0",
    "hostname": "mac-m1"
  },
  "error": null,
  "processing_time_sec": 14.2
}
```

---

## 四、文件落盘位置

```
runs/<run-id>/
├── artifacts/
│   └── 06-beat-structure/          # = output-dir
│       ├── result.json             # 模块结果信封
│       ├── beat-sheet.json         # 核心产出（节拍表）
│       └── generation-log.json     # LLM 调用记录
├── llm/
│   └── 06-beat-structure/          # LLM 全量落盘（审计用）
│       ├── attempt_1/
│       │   ├── request.json        # 完整 LLM 请求（含已渲染 messages）
│       │   ├── raw.txt             # 原始 LLM 输出
│       │   ├── parsed.json         # 解析后 JSON
│       │   └── validate.json       # 规则校验结果
│       ├── attempt_1_retry_1/      # 重试记录（如有）
│       │   └── ...
│       └── attempt_1_retry_2/
│           └── ...
└── logs/
    └── 06-beat-structure/
        └── run.log
```

- `output-dir` 下的文件是正式产物（jobctl merge-result 引用）
- `llm/06-beat-structure/` 是审计用全量落盘（不在 result.json outputs 中）

---
## 五、执行流程（步骤化）

### 5.1 run.py 执行流程

```
Step 1: 校验 input-manifest
  - schema 校验（validate_manifest）
  - inputs 中必须有 role=narrative_constraints、role=scene_index、role=media_metadata、role=movie_outline
  - 所有 inputs 文件存在性检查
  - 若 sha256 存在 → 校验匹配
  - params.target_duration_sec 必须在 [180, 600] 内，否则 exit 30 BEAT_INVALID_MANIFEST
  - params.language 必须为 `en`，否则 exit 30 BEAT_INVALID_MANIFEST（v0.1 仅支持英文）

Step 2: 读取输入
  - 解析 narrative-constraints.json（JSON 损坏 → exit 30 BEAT_NARRATIVE_CORRUPT）
    → 提取 template_id（用于配方选择）
    → 提取 beat_markers[]（beat_type / sequence_id / time_range / intent / emotion_tag）
    → 构建 beat_type 集合（用于 beat_marker_refs 校验）
  - 解析 scene_index.json（JSON 损坏 → exit 30 BEAT_SCENE_INDEX_CORRUPT）
    → 提取 sequences[]（id / start_sec / end_sec / duration_sec）
    → 构建 sequence_id 集合（用于 sequence_id_range 校验）
    → sequences 为空 → exit 30 BEAT_EMPTY_SEQUENCES
    → 提取影片总时长：优先 scene_index.proxy_duration_sec；若缺失则 max(seq.end_sec for seq in sequences)
  - 解析 metadata.json（JSON 损坏 → 记录 warning，使用 scene_index 时长 fallback）
    → 提取电影标题、时长
    → title fallback: format.tags.title → 文件名（去扩展名）→ "Unknown Title"
  - 读取 outline.txt → 纯文本（为空则 exit 30 BEAT_EMPTY_OUTLINE）
  - 如有 text_control_profile → 加载，提取 tempo / connector_set 字段注入 prompt 上下文

Step 3: 选择结构配方（确定性，基于 template_id）
  - 从内置配方注册表（recipes.py）按 template_id 查找配方
  - 配方映射规则（见第八节）
  - 提取配方的 sections[]（section_name / ratio / allowed_emotion_arcs）
  - 若 template_id 不在映射表中 → 使用默认配方 five_act_action，标记 needs_review=true

Step 4: 计算时间预算
  - target_duration_sec = manifest.params.target_duration_sec（默认 420）
  - 对每个 section：
    - section_duration_sec = target_duration_sec × section.ratio
    - section_target_words = round(section_duration_sec × words_per_sec)
  - 构建 section_budget 字典（供 prompt 注入）

Step 5: 构建 prompt
  - 加载 prompts/06-beat-structure/prompt.md
  - 填充变量：
    - {{movie_title}} / {{movie_duration_min}}
    - {{movie_outline}}
    - {{sequences_summary}}（scene_index sequences 的结构化摘要：id / 时间区间 / 对话摘要）
    - {{narrative_constraints_summary}}（template_id / claim / beat_markers 摘要）
    - {{structure_recipe}} / {{recipe_description}}
    - {{section_budgets}}（各 section 的名称 / 目标秒数 / 目标字数）
    - {{target_duration_sec}} / {{words_per_sec}} / {{language}}
    - {{beat_marker_types}}（⑤ beat_markers 中出现的 beat_type 值列表）
    - {{text_control_summary}}（可选，有 text_control_profile 时注入 tempo / connector_set）
    - {{output_schema}}（output.schema.json 内容）
  - 渲染失败（模板变量缺失/文件不存在）→ exit 30 BEAT_PROMPT_RENDER_FAILED
  - 计算 prompt_hash（SHA256 of rendered prompt）
  - 计算 output_schema_hash（SHA256 of output.schema.json）
  - 计算 params_hash（见第九节）
  - 计算 cache_key = sha256(inputs_hash + prompt_hash + output_schema_hash + model_id + params_hash)

Step 6: 调用 LLM（via $LLM_CALLBACK）
  - 落盘 request.json（含完整已渲染 messages + sampling_params + 所有 hash）
  - 执行：$LLM_CALLBACK --request request.json --output response.json
  - 失败（非零退出码）→ exit 10 BEAT_LLM_CALL_FAILED（retryable，由编排层重试）
  - response.json 缺少 raw_text 字段 → exit 10 BEAT_LLM_RESPONSE_INVALID（retryable）
  - 落盘 raw.txt（response.json 中的 raw_text）

Step 7: 解析 + 规则校验
  - JSON 解析 raw_text → 若失败进入重试（Step 6 重试，最多 max_retries 次）
  - 落盘 parsed.json
  - 规则校验（见第八节）：
    - 字段完整性检查
    - 枚举合法性检查（section / emotion_arc / foreshadow_payoff.type）
    - 数值范围检查（target_duration_sec / total_chapters）
    - segment_goal 长度检查（≥ 15 字符）
    - 章节数量检查（∈ [3, 8]）
    - 总时长偏差检查（≤ ±20%）

Step 8: 校验章节与 scene_index 的绑定
  - 对每个 chapter：
    - 若 sequence_id_range 非空 → 检查每个 ID 是否在 sequence_id 集合中存在
    - 若 time_range 非 null → 检查 start < end 且 end ≤ 影片总时长
    - sequence_id_range 为空且 time_range 为 null → 标记为无效绑定
  - 检查序列覆盖率：所有章节覆盖的 sequence_id 集合 / 总序列数 ≥ 90%（允许 ±10% 未覆盖）
  - 校验失败的章节进入 Step 10 降级流程（不直接退出）

Step 9: 校验伏笔/兑现配对完整性
  - 收集所有 chapter.foreshadow_payoff 非 null 的条目
  - 对每个 pair_id：
    - 必须同时存在 type=foreshadow 和 type=payoff 的章节
    - foreshadow 章节的 chapter_id 顺序必须早于 payoff 章节
  - 不完整的配对（有 foreshadow 无 payoff）→ 降级：移除该 foreshadow 标记，记录 warning，设置 needs_review=true
  - 重建 foreshadow_payoff_pairs 列表

Step 10: 重试 / 降级
  - Step 7 规则校验失败 → 将失败原因注入 prompt，重试（最多 max_retries 次，默认 2）
  - 所有重试后仍失败 → 降级：
    - 基于 section_budget 做纯时间均分，生成最小合法章节列表
    - 每章节 segment_goal 设为 "[auto-generated] {section} segment covering {sequence_count} sequences"
    - sequence_id_range 按序列数量均分到各章节
    - foreshadow_payoff 全部设为 null，foreshadow_payoff_pairs 为空数组
    - 设置 needs_review=true
    - → exit 0（ok=true，降级成功）
  - Step 8 章节绑定校验失败 → 降级补绑定：
    - 移除无效的 sequence_id_range 条目
    - 基于 time_range 重新推导 sequence_id_range（取时间区间内的所有 sequences）
    - 设置 needs_review=true
  - LLM 总时长偏差 > ±20% → 强制按比例压缩/扩展：
    - 优先压缩 escalation/setup 段，保留 hook 和 reveal 段时长
    - 重新计算 target_words = round(adjusted_duration × words_per_sec)
    - 设置 needs_review=true
  - 降级后章节数仍 < 3（sequences 不足 3 个）→ exit 20 BEAT_DURATION_DEGRADATION_FAILED

Step 11: 写入产物
  - 写入 beat-sheet.json（完整节拍表，含顶层计算字段）
  - 写入 generation-log.json（LLM 调用次数、token 用量、重试次数、降级标记）
  - 计算所有产物文件 SHA256
  - 写盘失败 → exit 30 BEAT_WRITE_FAILED

Step 12: 写入 result.json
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
  "usage": { "input_tokens": 3800, "output_tokens": 2100 },
  "finish_reason": "end_turn",
  "timestamp": "2026-02-25T10:00:05Z"
}
```

**Mock 模式**：`LLM_MOCK=true` → 从 `prompts/06-beat-structure/fixtures/` 读取预定义响应。

---

## 六、Prompt 模板设计

### 6.1 目录结构

```
prompts/06-beat-structure/
├── prompt.md              # 唯一入口（含 system + user）
├── output.schema.json     # LLM 单次输出 schema 约束
└── fixtures/
    ├── example_input.json
    └── example_output.json
```

**原则**：一个 LLM 调用 = 一个 `prompt.md` 渲染 + 一个 `output.schema.json` 约束。遵循 Prompt Module 通用规范。

### 6.2 prompt.md 模板

```markdown
<system>
You are a narrative structure architect for movie commentary videos.

Your job is to produce a beat sheet — an executable chapter plan that maps the movie's
actual scenes to a predefined structure recipe. Each chapter must have a clear time budget,
a specific audience goal, and optional foreshadow/payoff markers.

You are NOT writing the script. You are designing the structure that the scriptwriter will follow.

Every segment_goal must be specific and actionable. "Introduce the characters" is rejected.
"Show the audience that every escape attempt costs someone their life" is accepted.

You output valid JSON only, no markdown fences, no explanation.
</system>

<user>
# Task

Generate a beat sheet for a movie commentary video.

## Movie Information

- **Title**: {{movie_title}}
{{#if movie_duration_min}}- **Duration**: {{movie_duration_min}} minutes{{/if}}

## Movie Outline

{{movie_outline}}

## Narrative Constraints Summary

- **Template**: {{narrative_constraints_summary.template_id}}
- **Central Claim**: {{narrative_constraints_summary.claim}}
- **Beat Markers from ⑤**:
{{narrative_constraints_summary.beat_markers_list}}

## Scene Index Summary

The following sequences are available for chapter binding.
Use sequence_id values exactly as listed.

{{sequences_summary}}

## Structure Recipe: {{structure_recipe}}

{{recipe_description}}

### Time Budgets

| Section | Target Duration (sec) | Target Words | Ratio |
|---------|----------------------|--------------|-------|
{{section_budgets_table}}

## Parameters

- **Target total duration**: {{target_duration_sec}} seconds
- **Words per second**: {{words_per_sec}}
- **Language**: {{language}}
- **Valid beat_type values for beat_marker_refs**: {{beat_marker_types}}

{{#if text_control_summary}}
## Text Control Context

- **Tempo**: {{text_control_summary.tempo}}
- **Connectors**: {{text_control_summary.connector_set}}
{{/if}}

## Rules

1. Total chapter count must be between 3 and 8
2. Sum of all chapter `target_duration_sec` must be within ±20% of {{target_duration_sec}}
3. Every `segment_goal` must be ≥ 15 characters and describe a specific audience experience
4. Every chapter must have either a non-empty `sequence_id_range` (using IDs from the Scene Index above) or a `time_range`
5. `beat_marker_refs` values must come from the valid beat_type values listed above
6. `foreshadow_payoff` pairs must be complete — every foreshadow must have a matching payoff in a later chapter
7. `chapter_tags` must be non-empty; include at least one tag relevant to ⑯ YouTube chapter generation
8. `emotion_arc` must be one of: tension, humor, sadness, calm, climax, awe
9. `section` values must match the recipe sections listed in the Time Budgets table
10. `target_words` = round(`target_duration_sec` × {{words_per_sec}}) — compute this yourself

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
    "chapters",
    "foreshadow_payoff_pairs"
  ],
  "properties": {
    "chapters": {
      "type": "array",
      "minItems": 3,
      "maxItems": 8,
      "items": {
        "type": "object",
        "required": [
          "chapter_id",
          "chapter_label",
          "section",
          "target_duration_sec",
          "target_words",
          "segment_goal",
          "beat_marker_refs",
          "foreshadow_payoff",
          "chapter_tags",
          "emotion_arc"
        ],
        "properties": {
          "chapter_id": {
            "type": "string",
            "pattern": "^ch_[0-9]{3}$"
          },
          "chapter_label": {
            "type": "string",
            "minLength": 1
          },
          "section": {
            "type": "string",
            "enum": [
              "hook", "setup", "escalation", "reveal", "closing",
              "confrontation", "resolution",
              "clues", "misdirection", "aftermath"
            ]
          },
          "target_duration_sec": {
            "type": "number",
            "exclusiveMinimum": 0
          },
          "target_words": {
            "type": "integer",
            "minimum": 1
          },
          "segment_goal": {
            "type": "string",
            "minLength": 15
          },
          "sequence_id_range": {
            "type": "array",
            "items": { "type": "string" }
          },
          "time_range": {
            "type": ["object", "null"],
            "properties": {
              "start": { "type": "number", "minimum": 0 },
              "end": { "type": "number", "minimum": 0 }
            }
          },
          "beat_marker_refs": {
            "type": "array",
            "items": {
              "type": "string",
              "enum": ["hook", "escalation", "climax", "reveal", "payoff", "close"]
            }
          },
          "foreshadow_payoff": {
            "type": ["object", "null"],
            "properties": {
              "type": {
                "type": "string",
                "enum": ["foreshadow", "payoff"]
              },
              "pair_id": {
                "type": "string",
                "pattern": "^fp_[0-9]{3}$"
              },
              "description": {
                "type": "string",
                "minLength": 1
              }
            },
            "required": ["type", "pair_id", "description"]
          },
          "chapter_tags": {
            "type": "array",
            "minItems": 1,
            "items": { "type": "string" }
          },
          "emotion_arc": {
            "type": "string",
            "enum": ["tension", "humor", "sadness", "calm", "climax", "awe"]
          }
        }
      }
    },
    "foreshadow_payoff_pairs": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["pair_id", "foreshadow_chapter_id", "payoff_chapter_id", "description"],
        "properties": {
          "pair_id": { "type": "string", "pattern": "^fp_[0-9]{3}$" },
          "foreshadow_chapter_id": { "type": "string" },
          "payoff_chapter_id": { "type": "string" },
          "description": { "type": "string", "minLength": 1 }
        }
      }
    }
  }
}
```

> **约束分层原则**：结构约束（类型/枚举/长度下限/数量范围/格式）进 output.schema.json，由 JSON Schema 校验器执行；语义约束（sequence_id 存在性/time_range 范围/伏笔配对完整性/序列覆盖率/总时长偏差）留规则层（validator.py），由 Python 执行。

---
## 七、失败分类与返回码

### 终止场景

| 错误场景 | error.code | error.tier | 退出码 |
|---------|------------|------------|--------|
| 输入文件不存在 | `BEAT_FILE_NOT_FOUND` | unrecoverable | 30 |
| input-manifest schema 校验失败 | `BEAT_INVALID_MANIFEST` | unrecoverable | 30 |
| scene_index.json 解析失败 | `BEAT_SCENE_INDEX_CORRUPT` | unrecoverable | 30 |
| sequences 为空 | `BEAT_EMPTY_SEQUENCES` | unrecoverable | 30 |
| narrative-constraints.json 解析失败 | `BEAT_NARRATIVE_CORRUPT` | unrecoverable | 30 |
| outline.txt 为空 | `BEAT_EMPTY_OUTLINE` | unrecoverable | 30 |
| prompt 渲染失败 | `BEAT_PROMPT_RENDER_FAILED` | unrecoverable | 30 |
| LLM 回调失败 | `BEAT_LLM_CALL_FAILED` | retryable | 10 |
| LLM response.json 缺少必要字段 | `BEAT_LLM_RESPONSE_INVALID` | retryable | 10 |
| 所有重试后 JSON 解析仍失败 | `BEAT_PARSE_FAILED` | unrecoverable | 30 |
| 输入文件 SHA256 校验不匹配 | `BEAT_SHA256_MISMATCH` | unrecoverable | 30 |
| 产物写盘失败 | `BEAT_WRITE_FAILED` | unrecoverable | 30 |
| 降级后章节数仍 < 3 | `BEAT_DURATION_DEGRADATION_FAILED` | degradable | 20 |

### 成功场景（exit 0，ok=true）

| 场景 | 行为 |
|------|------|
| 全部校验通过 | needs_review=false |
| 规则校验失败 → 重试后通过 | needs_review=false |
| 规则校验失败 → 降级为时间均分 | needs_review=true |
| LLM 总时长偏差 > ±20% → 强制压缩 | needs_review=true |
| 伏笔无配对 → 移除 foreshadow 标记 | needs_review=true |
| 章节绑定校验失败 → 降级补绑定 | needs_review=true |
| template_id 不在配方映射表 → 使用默认配方 | needs_review=true |
| ③ sequences < 10 → 纯时间均分，无场景级映射 | needs_review=true |
| 可选输入（text_control_profile）缺失 | 跳过对应上下文，needs_review=false |

---

## 八、质检规则

### 8.1 规则校验（PRIMARY，确定性，零成本）

| 检查项 | 规则 | 失败行为 |
|--------|------|---------|
| 字段完整性 | 所有必填字段非空 | 重试 |
| 章节数量 | total_chapters ∈ [3, 8] | 重试 |
| 总时长偏差 | `abs(actual - target) / target ≤ 0.20` | 重试（偏差 > 20% 则强制压缩） |
| segment_goal 长度 | 每章节 ≥ 15 字符 | 重试 |
| section 枚举合法性 | 值必须在当前配方的 section 列表内 | 重试 |
| emotion_arc 枚举合法性 | 值必须在 `tension/humor/sadness/calm/climax/awe` 内 | 重试 |
| chapter_tags 非空 | 每章节至少 1 个 tag | 重试 |
| beat_marker_refs 合法性 | 值必须在 `hook/escalation/climax/reveal/payoff/close` 内 | 重试 |
| sequence_id_range 存在性 | 每个 ID 必须在 scene_index.sequences 中存在 | 重试 |
| time_range 范围 | start < end，end ≤ 影片总时长 | 重试 |
| 绑定完整性 | 每章节 sequence_id_range 非空 或 time_range 非 null | 降级补绑定 |
| 序列覆盖率 | 所有章节覆盖的序列 ≥ 总序列数 × 90% | 记录 warning（不重试） |
| 伏笔配对完整性 | 每个 pair_id 同时存在 foreshadow 和 payoff | 移除孤立 foreshadow + warning |
| 伏笔顺序 | foreshadow 章节顺序早于 payoff 章节 | 重试 |
| target_words 一致性 | `target_words == round(target_duration_sec × words_per_sec)` | 自动修正（不重试） |
| chapter_id 唯一性 | 所有 chapter_id 不重复 | 重试 |
| pair_id 格式 | 符合 `fp_NNN` 格式 | 重试 |

### 8.2 结构配方注册表

v0.1 提供 3 种配方。配方由 template_id 确定性映射，不走 LLM。

#### 配方 1：`five_act_action`

适用模板：`thrill_replay`, `countdown`, `survival_route`, `mission_procedure`, `system_chain`, `villain_game`

| Section | 比例 | 默认时长（420s 基准） | 允许 emotion_arc |
|---------|------|---------------------|-----------------|
| `hook` | 5% | 21s | tension, climax |
| `setup` | 15% | 63s | tension, calm |
| `escalation` | 55% | 231s | tension, climax, sadness, awe |
| `reveal` | 15% | 63s | climax, tension, awe |
| `closing` | 10% | 42s | calm, sadness, awe |

#### 配方 2：`three_act_drama`

适用模板：`cost_ledger`, `moral_choice`, `ensemble_stress`, `character_arc`, `cynical_roast`

| Section | 比例 | 默认时长（420s 基准） | 允许 emotion_arc |
|---------|------|---------------------|-----------------|
| `setup` | 20% | 84s | calm, tension |
| `confrontation` | 60% | 252s | tension, climax, sadness, humor |
| `resolution` | 20% | 84s | calm, sadness, awe |

#### 配方 3：`mystery_reveal`

适用模板：`rules_explainer`

| Section | 比例 | 默认时长（420s 基准） | 允许 emotion_arc |
|---------|------|---------------------|-----------------|
| `hook` | 10% | 42s | tension, awe |
| `clues` | 40% | 168s | tension, calm |
| `misdirection` | 20% | 84s | tension, humor |
| `reveal` | 20% | 84s | climax, awe |
| `aftermath` | 10% | 42s | calm, sadness |

#### template_id → 配方映射表

| template_id | structure_recipe |
|-------------|-----------------|
| `thrill_replay` | `five_act_action` |
| `countdown` | `five_act_action` |
| `survival_route` | `five_act_action` |
| `mission_procedure` | `five_act_action` |
| `system_chain` | `five_act_action` |
| `villain_game` | `five_act_action` |
| `cost_ledger` | `three_act_drama` |
| `moral_choice` | `three_act_drama` |
| `ensemble_stress` | `three_act_drama` |
| `character_arc` | `three_act_drama` |
| `cynical_roast` | `three_act_drama` |
| `rules_explainer` | `mystery_reveal` |

> 不在映射表中的 template_id → 使用 `five_act_action`，设置 needs_review=true。

### 8.3 降级方案

| 触发条件 | 降级行为 |
|---------|---------|
| ⑤ narrative_constraints 质量差（beat_markers 为空或全部无效） | 使用默认配方 `five_act_action`，needs_review=true |
| ③ scene_index sequences < 10 | 纯时间均分，不做场景级映射，sequence_id_range 为空，time_range 按比例填充 |
| LLM 总时长偏差 > ±20% | 强制按比例压缩：优先压缩 escalation/confrontation/clues，保留 hook/reveal/aftermath |
| 伏笔无配对（有 foreshadow 无 payoff） | 移除该 foreshadow 标记，记录 warning，needs_review=true |
| 所有重试后规则校验仍失败 | 纯时间均分生成最小合法节拍表，needs_review=true |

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

**params_hash 包含**：target_duration_sec, words_per_sec, temperature, max_tokens, language。

> inputs_hash = sha256(narrative_constraints.sha256 + scene_index.sha256 + media_metadata.sha256 + movie_outline.sha256 + text_control_profile.sha256_or_empty)

---

## 十、LLM 全量落盘

### request.json

```json
{
  "timestamp": "2026-02-25T10:00:00Z",
  "model_id": "claude-sonnet-4-20250514",
  "messages": [
    {
      "role": "system",
      "content": "You are a narrative structure architect for movie commentary videos..."
    },
    {
      "role": "user",
      "content": "# Task\n\nGenerate a beat sheet for a movie commentary video..."
    }
  ],
  "sampling_params": { "temperature": 0.7, "max_tokens": 4000, "stop": null },
  "prompt_template": "prompt.md",
  "prompt_hash": "sha256:f1e2d3c4...",
  "output_schema_hash": "sha256:2b3c4d5e...",
  "variables": {
    "movie_title": "Mad Max: Fury Road",
    "structure_recipe": "five_act_action",
    "target_duration_sec": 420,
    "total_sequences": 85
  },
  "cache_key": "sha256:9c8b7a6f..."
}
```

### validate.json

```json
{
  "schema_valid": true,
  "cache_key": "sha256:9c8b7a6f...",
  "rule_checks": {
    "field_completeness": { "passed": true },
    "chapter_count": { "passed": true, "count": 5 },
    "duration_deviation": { "passed": true, "deviation_pct": 0.36 },
    "segment_goal_lengths": { "passed": true, "min_length": 52 },
    "section_enum": { "passed": true },
    "emotion_arc_enum": { "passed": true },
    "beat_marker_refs": { "passed": true },
    "sequence_id_binding": { "passed": true, "valid": 5, "total": 5 },
    "time_range_bounds": { "passed": true },
    "sequence_coverage": { "passed": true, "covered": 19, "total": 85, "pct": 22.4, "warning": "coverage below 90% — scene_index has sparse sequences" },
    "foreshadow_payoff_pairs": { "passed": true, "complete_pairs": 1, "orphaned": 0 },
    "chapter_id_uniqueness": { "passed": true },
    "target_words_consistency": { "passed": true, "auto_corrected": 0 }
  },
  "overall_passed": true,
  "needs_review": false,
  "model_id": "claude-sonnet-4-20250514",
  "usage": { "input_tokens": 3800, "output_tokens": 2100 }
}
```

---

## 十一、模块内部结构

```
modules/06-beat-structure/
├── run.py              # CLI 入口
├── __init__.py
├── lib/
│   ├── __init__.py
│   ├── recipes.py      # 配方注册表（3 种配方 + template_id 映射 + 时间预算计算）
│   ├── generator.py    # LLM 调用 + prompt 渲染
│   ├── validator.py    # 规则校验（字段/枚举/范围/绑定/配对）
│   └── binder.py       # 章节与 scene_index 绑定校验 + 降级补绑定
├── module.yaml
└── tests/
    ├── test_recipes.py
    ├── test_validator.py
    └── test_binder.py
```

### module.yaml

```yaml
name: 06-beat-structure
version: 0.1.0
stage: P2
type: prompt
description: 节拍结构生成（LLM 推理 + Python 规则校验 + 确定性配方映射）
runtime: local
dependencies:
  external: []
  python: []
inputs:
  - role: narrative_constraints
  - role: scene_index
  - role: media_metadata
  - role: movie_outline
  - role: text_control_profile
    optional: true
outputs:
  - role: beat_sheet
  - role: generation_log
```

---

## 十二、Schema 文件关系

| Schema | 路径 | 用途 |
|--------|------|------|
| `contracts/beat-sheet.schema.json` | 业务契约 | 校验完整 beat-sheet.json 产物（含顶层字段） |
| `prompts/06-beat-structure/output.schema.json` | LLM 约束 | 校验 LLM 返回 JSON（仅含 chapters + foreshadow_payoff_pairs，不含顶层计算字段） |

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

**不使用**：`core.job`

---

## 十四、测试策略

### 单元测试

| 测试 | 覆盖 |
|------|------|
| `test_recipes.py` | 配方注册表完整性、template_id 映射、时间预算计算（各比例 × target_duration_sec）、section 枚举合法性 |
| `test_validator.py` | 字段完整性、枚举、范围、segment_goal 长度、总时长偏差、chapter_id 唯一性、target_words 一致性 |
| `test_binder.py` | sequence_id 存在性、time_range 范围、覆盖率计算、伏笔配对完整性、伏笔顺序校验 |

### 集成测试（Mock LLM）

| 测试 | 覆盖 |
|------|------|
| mock → 正常生成 | 黄金路径：LLM 返回合法 JSON → 校验通过 → 产物写入 |
| mock → 校验失败 → 重试 → 通过 | 重试路径 |
| mock → 全部重试失败 → 降级 | 降级路径：时间均分 + needs_review=true |
| mock → 总时长偏差 > 20% → 强制压缩 | 压缩路径 |
| mock → 伏笔无配对 → 移除 foreshadow | 伏笔降级路径 |
| sequences < 10 → 纯时间均分 | 稀疏场景路径 |
| `--resume` 跳过已完成 | resume 路径 |
| `--force` 清理重跑 | force 路径 |
| request.json 审计完整性 | 落盘校验 |
| jobctl merge-result → validate | 集成校验 |

`LLM_MOCK=true` → 从 `prompts/06-beat-structure/fixtures/` 读预定义响应。

---

## 十五、接口关系

### 上游

| 来源 | 角色 | 用途 |
|------|------|------|
| `05-narrative-perspective` | narrative_constraints | template_id（配方选择）+ beat_markers（章节边界推导）|
| `03-note-taking` | scene_index | sequences（章节绑定 + 覆盖率校验）|
| `00-media-ingest` | media_metadata | 影片时长/标题 |
| 用户 | movie_outline | 剧情大纲（注入 prompt） |
| `05-narrative-perspective` | text_control_profile | tempo/connector_set（可选，注入 prompt 上下文） |

### 下游

| 消费 | 角色 | 用途 |
|------|------|------|
| ⑧ 写稿修辞 | beat_sheet | 每章节 target_words（字数约束）+ segment_goal（段落目标）|
| ⑨ 镜头规划 | beat_sheet | sequence_id_range + time_range（缩小检索范围）|
| ⑯ 元数据生成 | beat_sheet | chapter_label + chapter_tags + foreshadow_payoff_pairs（YouTube 章节时间戳）|

---

## 十六、v0.1 限制与后续完善点

以下功能在 v0.1 中**不实现**，标记为后续完善：

| 功能 | 目标版本 | 说明 |
|------|---------|------|
| ⑦ 情绪曲线联动验证 | v1.0 | 节拍表生成后，⑦对情绪密度验证，反馈调整段落边界 |
| Best-of-N 多候选生成 | v1.0 | 生成 3-5 个候选节拍表，pairwise ranking 选最优 |
| 独立 Critic（异源 LLM） | v1.0 | 异家族模型检查 segment_goal 可执行性和伏笔合理性 |
| LLM 自动配方推荐 | v1.0 | LLM 分析叙事约束后推荐最匹配配方 + 用户确认 |
| 视觉层伏笔识别 | v2.0 | 结合③ CLIP 向量检索，识别道具/颜色等视觉层重复元素 |
| 多线并行结构 | v2.0 | 倒叙、多线并行、套娃叙事等专业层结构配方 |
| 配方库扩展 | v2.0 | 战术复盘、灾难机理科普等变体配方 |

---

> **使用说明**: 本规格文档定义 06-beat-structure 模块的 v0.1 实现范围。所有编码工作以本文档为准。
