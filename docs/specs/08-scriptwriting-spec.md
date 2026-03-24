# ⑧ 写稿修辞（08-scriptwriting）— 实现规格

> 版本: 0.2 | 状态: Oracle 审核通过（已修订） | 作者: Jimi

---

## 一、模块概要

| 项 | 说明 |
|----|------|
| 模块名 | `08-scriptwriting` |
| 类型 | Prompt Module（LLM 推理 + Python 质检） |
| 阶段 | P2 |
| 职责 | 基于电影元数据/大纲生成分段解说脚本（Script Segments），含画面锚点、情绪标签、断句点 |
| 入口 | `modules/08-scriptwriting/run.py` |
| 版本定位 | **v0.1（最小可用版）**：不依赖 ④⑤⑥⑦ 上游，接受 ingest metadata + 用户大纲直接生成 |

### v0.1 vs v1.0

| 能力 | v0.1（当前） | v1.0（完整版） |
|------|-------------|---------------|
| 输入依赖 | metadata.json + 用户大纲（纯文本） | ④知识库 + ⑤叙事约束 + ⑥节拍表 + ⑦情绪计划 |
| 生成策略 | 单遍生成 + 后置质检 | 两遍生成（信息稿→风格化）+ 逐段质检 |
| 画面锚点 | `visual_intent` + `shot_hint_keywords`（LLM 推断） | 结合 ③Scene/Shot Index 的实际场景匹配 |
| 情绪标签 | LLM 自主推断 | 对齐 ⑦情绪计划 |
| 去套话 | LLM 自检 + 黑名单正则 | 语料分析黑名单 + 多轮 self-refine |
| 全篇一致性检查 | Python 确定性检查（人名统一、重复句检测） | 完整（视角一致性、节拍覆盖率） |

---

## 二、CLI 参数定义

严格遵循架构统一接口，**不添加模块专有 CLI 参数**：

```bash
python modules/08-scriptwriting/run.py \
  --input-manifest <path/to/input-manifest.json> \
  --output-dir <path/to/output/> \
  --run-id <run-id> \
  [--resume]    # 跳过已完成段落（段落级 resume）
  [--force]     # 忽略已有产物强制重跑
```

### input-manifest 特有字段

```json
{
  "schema_version": "1.0",
  "module_name": "08-scriptwriting",
  "module_version": "0.1.0",
  "run_id": "run_20260222_001",
  "attempt": 1,
  "params": {
    "language": "en",
    "target_duration_min": 8,
    "target_wpm": 150,
    "tone": "engaging_informative",
    "max_sentence_words": 25,
    "segment_target_words": 200,
    "max_retries_per_segment": 2,
    "temperature": 0.7,
    "max_tokens": 2000,
    "cliche_blacklist": ["as we all know", "needless to say", "it goes without saying", "without further ado"],
    "model_id": null
  },
  "inputs": [
    {
      "role": "media_metadata",
      "path": "runs/run_20260222_001/artifacts/00-media-ingest/metadata.json",
      "sha256": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2"
    },
    {
      "role": "movie_outline",
      "path": "runs/run_20260222_001/artifacts/user-input/outline.txt",
      "sha256": "f6e5d4c3b2a1f6e5d4c3b2a1f6e5d4c3b2a1f6e5d4c3b2a1f6e5d4c3b2a1f6e5"
    }
  ]
}
```

**必填 params**：
- `language`（枚举：`en` / `zh`）— 当前主验收仍以英文 strict 为准；`zh` 已接入最小 duplicate/grounding 支持
- `target_duration_min`（范围：3-15）— 目标视频时长（分钟），用于推算总字数

**可选 params（有默认值）**：
- `target_wpm`（默认 150）— 每分钟字数，用于推算总字数 = `target_duration_min × target_wpm`
- `tone`（默认 `engaging_informative`）— 语气风格（枚举：`engaging_informative` / `dramatic` / `humorous` / `analytical`）
- `max_sentence_words`（默认 25）— 单句字数上限（可配音性约束）
- `segment_target_words`（默认 200）— 单段目标字数
- `max_retries_per_segment`（默认 2）— 单段质检失败最大重试次数
- `temperature`（默认 0.7）— LLM 采样温度，参与 params_hash 缓存键
- `max_tokens`（默认 2000）— LLM 最大生成 token 数
- `cliche_blacklist`（默认列表见上）— 套话黑名单，正则匹配用
- `model_id`（默认 null）— LLM 模型 ID，null 时使用编排层默认模型

> **Oracle #5 采纳**：`temperature` 暴露为 manifest 可选 params，参与 `params_hash` 计算。

**inputs 必须包含**：
- `role: media_metadata` — ingest 产出的 metadata.json
- `role: movie_outline` — 用户提供的电影大纲（纯文本，含剧情梗概、主要人物、关键场景）

**inputs 可选**：
- `role: beat_sheet` — ⑥节拍表（v0.1 不依赖，有则使用）
- `role: narrative_constraints` — ⑤叙事约束（v0.1 不依赖，有则使用）
- `role: emotion_plan` — ⑦情绪计划（v0.1 不依赖，有则使用）
- `role: knowledge_base` — ④知识库（v0.1 不依赖，有则使用）
- `role: content_profile` — ④内容分类结果（有则使用；当前用于保守压缩基线与指标回写）

---

## 三、输入 / 输出 Schema 字段

### 输入

| 角色 | 字段 | 必填 | 说明 |
|------|------|------|------|
| `media_metadata` | inputs | ✅ | 电影元数据（时长、标题等） |
| `movie_outline` | inputs | ✅ | 用户大纲（纯文本，UTF-8） |
| `beat_sheet` | inputs | ❌ | 节拍表 JSON（有则结构化分段） |
| `narrative_constraints` | inputs | ❌ | 叙事约束 JSON |
| `emotion_plan` | inputs | ❌ | 情绪计划 JSON |
| `knowledge_base` | inputs | ❌ | 知识库 JSON |
| `content_profile` | inputs | ❌ | 内容分类 JSON（用于压缩比保守区间判定） |

### 输入元数据字段 fallback

> **Oracle #9 修复**：所有元数据字段定义默认值，prompt 中用条件块避免空行。

| 字段 | 来源 | 默认值（缺失时） | 说明 |
|------|------|-----------------|------|
| `movie_title` | `metadata.source.path` basename（去扩展名） | `"Unknown Title"` | FFprobe format.tags.title 经常缺失 |
| `movie_duration_min` | `metadata.source.duration_sec / 60` | `0`（prompt 中省略此行） | 必须有，缺失则 warning |
| `movie_genre` | `metadata` 中无此字段 | `""`（prompt 中省略此行） | v0.1 不依赖 genre |

### 输出产物（写入 output-dir）

| 角色 | 文件名 | 格式 | 说明 |
|------|--------|------|------|
| `script_segments` | `script-segments.json` | JSON | 核心产出，分段脚本（通过 `contracts/script-segments.schema.json` 校验） |
| `script_plain` | `script.txt` | UTF-8 文本 | 纯文本脚本（不含标注，方便人工审阅） |
| `generation_log` | `generation-log.json` | JSON | 每段的 LLM 调用记录（prompt hash / 重试次数 / 质检结果） |

### script-segments.json 结构

```json
{
  "schema_version": "1.0",
  "language": "en",
  "total_words": 1200,
  "total_segments": 6,
  "target_duration_min": 8,
  "estimated_duration_min": 8.0,
  "needs_review_any": false,
  "segments": [
    {
      "index": 0,
      "id": "seg_001",
      "section": "opening",
      "text": "In 1994, a quiet accountant named Andy Dufresne walked into Shawshank State Penitentiary...",
      "word_count": 198,
      "emotion_label": "tension",
      "visual_intent": "Show the imposing prison gates as Andy arrives, emphasizing the contrast between his calm demeanor and the harsh environment.",
      "shot_hint_keywords": ["wide-shot", "prison-exterior", "Andy Dufresne"],
      "break_points": [12, 25, 38],
      "voiceability": {
        "max_sentence_words": 22,
        "hard_words": ["Dufresne"],
        "pronunciation_notes": {"Dufresne": "doo-FRAYN"}
      },
      "needs_review": false,
      "quality_flags": {
        "passed": true,
        "cliche_count": 0,
        "retry_count": 0
      }
    }
  ],
  "consistency_check": {
    "character_names": {"Andy Dufresne": 12, "Red": 8, "Warden Norton": 5},
    "duplicate_sentences": [],
    "total_words_deviation_pct": -0.5,
    "all_segments_passed": true
  }
}
```

### script-segments 字段说明

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `needs_review_any` | bool | ✅ | 顶层：是否存在任何 needs_review 段落 |
| `segments[].index` | int | ✅ | 段落序号（从 0 开始） |
| `segments[].id` | string | ✅ | 段落唯一 ID（`seg_001` 格式） |
| `segments[].section` | string | ✅ | 段落功能（`opening` / `development` / `climax` / `resolution` / `closing`） |
| `segments[].text` | string | ✅ | 段落文本（可配音英文） |
| `segments[].word_count` | int | ✅ | 段落字数（按空白分词计算） |
| `segments[].emotion_label` | string | ✅ | 情绪标签（`tension` / `joy` / `sadness` / `surprise` / `anger` / `neutral` / `humor` / `awe`） |
| `segments[].visual_intent` | string | ✅ | 画面意图描述（供 ⑨镜头规划使用） |
| `segments[].literal_required_windows` | object[] | ✅ | 可选强约束：要求下游在这些 source window 内给出更 literal 的画面支撑 |
| `segments[].bridge_required_markers` | string[] | ✅ | 可选强约束：要求下游在这些 marker 附近提供桥接性转场 |
| `segments[].closure_mode` | string | ✅ | 可选强约束：要求本段以指定 closure 方式落句 |
| `segments[].shot_hint_keywords` | string[] | ✅ | 镜头提示关键词（至少 1 个镜头类型词 + 1 个内容实体词，见下方规则） |
| `segments[].break_points` | int[] | ✅ | 断句点位置（0-based 单词索引，语义"在该 token 后停顿"，见下方规则） |
| `segments[].voiceability.max_sentence_words` | int | ✅ | 本段最长句子的字数 |
| `segments[].voiceability.hard_words` | string[] | ✅ | 发音困难词列表 |
| `segments[].voiceability.pronunciation_notes` | object | ✅ | 发音注释（人名/地名/专有名词） |
| `segments[].needs_review` | bool | ✅ | 本段是否需要人工审核（QC 重试耗尽 或 一致性问题） |
| `segments[].quality_flags.passed` | bool | ✅ | 本段是否通过质检 |
| `segments[].quality_flags.cliche_count` | int | ✅ | 检出套话数 |
| `segments[].quality_flags.retry_count` | int | ✅ | 重试次数 |
| `consistency_check.character_names` | object | ✅ | 人名→出现次数映射 |
| `consistency_check.duplicate_sentences` | array | ✅ | 重复句对列表（相似度 > 0.85） |
| `consistency_check.total_words_deviation_pct` | float | ✅ | 总字数偏差百分比（相对于目标） |
| `consistency_check.all_segments_passed` | bool | ✅ | 全段是否通过质检；若存在重复句或 outline 外实体漂移则为 `false` |

> 当前 `Q2` 最小支持说明：
> - `en`：会拦截全篇重复句、句中实体漂移、句首多词实体漂移。
> - `zh`：会拦截中文重复句；grounding 先基于 `voiceability.hard_words` / `pronunciation_notes` 中的命名信号做最小校验。

> 当前 `Q2` 收口补充：若传入 `content_profile`，模块会在 `metrics` 中额外写出 `compression_ratio`、`compression_ratio_ok`、`content_profile_type`，供 `G-Script` 执行片型感知门禁。

> 当前 `Q15` 最小支持说明：若 beat_sheet chapter 提供 `literal_required_windows` / `bridge_required_markers` / `closure_mode`，模块会将这些字段透传到 prompt 变量与 `script-segments.json` 段落元数据中；当前不强制 LLM 必须返回这些字段，但允许上游结构化约束显式进入写稿层与后续 evidence 链。

> **Oracle #5 修复**：增加 `segments[].needs_review` 和 `needs_review_any` 字段。

### break_points 规范

> **Oracle #6 修复**：严格定义分词规则和语义。

| 属性 | 规则 |
|------|------|
| 分词规则 | 按空白字符分割；标点附着于前一个词（`"Penitentiary..."` 是一个 token）；缩写保持完整（`"don't"` 是一个 token） |
| 索引基准 | **0-based**，语义为"在该 token 后停顿" |
| 约束 | 严格单调递增、去重、不允许 0、不允许 `word_count - 1`（末尾天然停顿） |
| 句边界对齐 | break_points 中至少 80% 的点应与句末标点（`.!?`）对齐 |
| QC 校验 | 非空数组；每个值 `1 ≤ bp < word_count - 1`；单调递增；至少 1 个点 |

### shot_hint_keywords 规范

> **Oracle #10 修复**：增加内容可操作性约束。

每个段落的 `shot_hint_keywords` 必须满足：
- **至少 1 个镜头类型词**：`close-up` / `wide-shot` / `establishing` / `action` / `reaction` / `over-shoulder` / `pan` / `tracking` / `medium-shot` / `aerial` / `pov` / `montage`
- **至少 1 个内容实体词**：人物名、地点名、具体物件（不在镜头类型词白名单中的词）
- 总计 ≥ 2 项

### result.json 完整示例

```json
{
  "schema_version": "1.0",
  "ok": true,
  "module_name": "08-scriptwriting",
  "module_version": "0.1.0",
  "run_id": "run_20260222_001",
  "attempt": 1,
  "inputs_hash": "sha256:a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
  "outputs": [
    { "role": "script_segments", "path": "script-segments.json", "sha256": "b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3" },
    { "role": "script_plain", "path": "script.txt", "sha256": "c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4" },
    { "role": "generation_log", "path": "generation-log.json", "sha256": "d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5" }
  ],
  "metrics": {
    "total_segments": 6,
    "total_words": 1200,
    "target_words": 1200,
    "words_deviation_pct": 0.0,
    "segments_passed_first_try": 5,
    "segments_retried": 1,
    "segments_needs_review": 0,
    "total_llm_calls": 8,
    "total_llm_tokens_in": 12000,
    "total_llm_tokens_out": 8000,
    "cliche_count_total": 0,
    "consistency_check_passed": true,
    "duplicate_sentence_pairs_count": 0,
    "unsupported_entities_count": 0,
    "compression_ratio": 0.338,
    "compression_ratio_ok": true,
    "content_profile_type": "dialogue_sparse",
    "processing_time_sec": 45.2
  },
  "provenance": {
    "tool_versions": {
      "model_id": "claude-sonnet-4-20250514",
      "prompt_hash": "sha256:e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6",
      "output_schema_hash": "sha256:1a2b3c4d5e6f1a2b3c4d5e6f1a2b3c4d5e6f1a2b3c4d5e6f1a2b3c4d5e6f1a2b"
    },
    "contracts_version": "1.0",
    "hostname": "mac-m1"
  },
  "error": null,
  "processing_time_sec": 45.2
}
```

---

## 四、文件落盘位置

```
runs/<run-id>/
├── artifacts/
│   └── 08-scriptwriting/          # = output-dir
│       ├── result.json            # 模块结果信封
│       ├── script-segments.json   # 核心产出（分段脚本）
│       ├── script.txt             # 纯文本脚本（人工审阅用）
│       └── generation-log.json    # LLM 调用记录
├── artifacts/
│   └── llm/
│       └── 08-scriptwriting/      # LLM 全量落盘（架构 11.2 要求）
│           ├── seg_001/
│           │   ├── request.json   # 完整 LLM 请求（含已渲染 messages）
│           │   ├── raw.txt        # 原始 LLM 输出
│           │   ├── parsed.json    # 解析后 JSON
│           │   └── validate.json  # schema 校验 + QC 结果
│           ├── seg_001_retry_1/   # 重试记录（如有）
│           │   └── ...
│           └── seg_002/
│               └── ...
└── logs/
    └── 08-scriptwriting/
        └── run.log
```

- `output-dir` 下的文件是正式产物（jobctl merge-result 引用）
- `llm/08-scriptwriting/` 是审计用全量落盘（不在 result.json outputs 中）
- **v0.1 无 `consistency/` LLM 落盘** — 一致性检查为纯 Python 确定性逻辑

> **Oracle #7 修复**：移除 consistency/ LLM 落盘目录。

---

## 五、执行流程（步骤化）

### 5.1 run.py 执行流程

```
Step 1: 校验 input-manifest
  - schema 校验（validate_manifest）
  - inputs 中必须有 role=media_metadata 和 role=movie_outline
  - 所有 inputs 文件存在性检查
  - 若 sha256 存在 → 校验匹配

Step 2: 读取输入（含 fallback）
  - 解析 metadata.json → 提取电影时长、标题
    → title fallback: format.tags.title → 文件名(去扩展名) → "Unknown Title"
    → genre fallback: 无此字段时为 ""（prompt 中省略此行）
  - 读取 outline.txt → 纯文本（为空则 exit 30 SCRIPT_EMPTY_OUTLINE）
  - 如有 beat_sheet → 解析分段结构
  - 如有 narrative_constraints / emotion_plan / knowledge_base → 加载
  - 如有 content_profile → 提取压缩比区间与片型信息

Step 3: 计算生成参数
  - target_words = target_duration_min × target_wpm
  - segment_count = ceil(target_words / segment_target_words)
  - 构建段落规划表（每段的目标字数、section 类型分配）
  - 计算 params_hash（用于缓存键，见第九节）

Step 4: 段落级 resume 检查（--resume 模式）
  - 扫描 llm/08-scriptwriting/seg_XXX/validate.json
  - overall_passed=true 的段落 → 加入已完成列表，跳过生成
  - 已完成列表中的 parsed.json → 直接用于最终组装

Step 5: 逐段生成（核心 LLM 循环）
  - 对每个未完成段落 i:
    a. 构建 prompt（加载 prompt.md + 填充上下文 + 前序段落摘要）
    b. 调用 LLM 回调 → 获取原始输出 + model_id + usage
    c. 全量落盘（request.json / raw.txt）
    d. 解析 LLM 输出为 segment JSON
    e. 解析失败 → 记录 raw.txt，进入重试
    f. 落盘 parsed.json
    g. 质检（见 Step 6）
    h. 质检未通过 → 重试（含失败原因在重试 prompt 中）
    i. 仍未通过 → 保留最后一次结果，needs_review=true
    j. 记录到 generation-log
    k. 落盘 validate.json

Step 6: 单段质检（纯 Python）
  - 字数、句长、套话、画面锚点、镜头提示、断句点、情绪标签、JSON 完整性

Step 7: 全篇一致性检查（纯 Python）
  - 人名统一、重复句检测（全篇任意段对 Jaccard > 0.85）、总字数偏差、段落覆盖

Step 8: 组装最终产物
  - script-segments.json + script.txt + generation-log.json

Step 9: 回写 profile-aware 指标
  - compression_ratio
  - compression_ratio_ok
  - content_profile_type

Step 10: 计算所有产物 sha256

Step 11: 写入 result.json
```

### 5.2 LLM 调用方式

> **Oracle Q1 采纳**：编排层回调，模块不引入 API key。

**回调协议**：

```bash
$LLM_CALLBACK --request <request.json> --output <response.json>
```

**response.json（回调返回）**：

```json
{
  "model_id": "claude-sonnet-4-20250514",
  "raw_text": "...",
  "usage": { "input_tokens": 1500, "output_tokens": 800 },
  "finish_reason": "end_turn",
  "timestamp": "2026-02-22T20:00:05Z"
}
```

**Mock 模式**：`LLM_MOCK=true` → 从 fixtures 读取预定义响应。

### 5.3 前序段落摘要

不调用 LLM。Python 确定性拼接：每个已完成段落取前 2 句（或前 50 词），格式 `"Segment 0 (opening): [text...]"`。

---

## 六、Prompt 模板设计

### 6.1 目录结构

> **Oracle #1 修复**：`prompt.md` 作为唯一规范入口。

```
prompts/08-scriptwriting/
├── prompt.md              # 唯一入口（含 system + user）
├── output.schema.json     # 单段输出 schema
└── fixtures/
    ├── example_input.json
    └── example_output.json
```

**原则**：一个 LLM 调用 = 一个 `prompt.md` 渲染 + 一个 `output.schema.json` 约束。所有 Prompt Module 统一此模式。

### 6.2 prompt.md 模板

```markdown
<system>
You are a professional movie commentary scriptwriter for YouTube.

Your scripts are:
- Engaging and informative, never boring or generic
- Written for voiceover — every sentence must be speakable in one breath
- Rich with visual anchors — every paragraph tells the editor what to show
- Free of AI clichés and filler phrases

You write in English. You output valid JSON only, no markdown fences.
</system>

<user>
# Task

You are writing segment {{segment_index}} of {{total_segments}} for a movie commentary video.

## Movie Information

- **Title**: {{movie_title}}
{{#if movie_duration_min}}- **Duration**: {{movie_duration_min}} minutes{{/if}}
{{#if movie_genre}}- **Genre**: {{movie_genre}}{{/if}}

## Segment Requirements

- **Section**: {{section_type}} ({{section_description}})
- **Target words**: {{segment_target_words}} (±20%)
- **Tone**: {{tone}}
- **Language**: English

## Movie Outline

{{movie_outline}}

{{#if previous_segments_summary}}
## Previous Segments Summary

{{previous_segments_summary}}
{{/if}}

## Rules

1. Every sentence MUST be ≤ {{max_sentence_words}} words
2. Do NOT use these cliché phrases: {{cliche_blacklist}}
3. Include `visual_intent` describing what should be on screen (≥ 10 words)
4. Include `shot_hint_keywords`: ≥1 camera type + ≥1 content entity
5. Mark `break_points` as 0-based word indices for pauses. Monotonically increasing, range [1, word_count-2]. Align with sentence boundaries.
6. Assign `emotion_label` from: tension, joy, sadness, surprise, anger, neutral, humor, awe
7. List hard-to-pronounce words in `pronunciation_notes`

## Output Format

Respond with a single JSON object:
{{output_schema}}
</user>
```

### 6.3 output.schema.json

> **Oracle Q4 采纳**：`prompts/` = 单段 LLM 约束，`contracts/` = 完整产物 schema。

```json
{
  "type": "object",
  "required": ["text", "word_count", "emotion_label", "visual_intent", "shot_hint_keywords", "break_points", "voiceability"],
  "properties": {
    "text": { "type": "string", "minLength": 50 },
    "word_count": { "type": "integer", "minimum": 50 },
    "emotion_label": { "type": "string", "enum": ["tension","joy","sadness","surprise","anger","neutral","humor","awe"] },
    "visual_intent": { "type": "string", "minLength": 10 },
    "shot_hint_keywords": { "type": "array", "items": { "type": "string" }, "minItems": 2 },
    "break_points": { "type": "array", "items": { "type": "integer", "minimum": 1 }, "minItems": 1 },
    "voiceability": {
      "type": "object",
      "required": ["max_sentence_words", "hard_words", "pronunciation_notes"],
      "properties": {
        "max_sentence_words": { "type": "integer" },
        "hard_words": { "type": "array", "items": { "type": "string" } },
        "pronunciation_notes": { "type": "object" }
      }
    }
  }
}
```

---

## 七、失败分类与返回码

> **Oracle #8 修复**：明确所有场景的策略，消除冲突。

### 终止场景

| 错误场景 | error.code | error.tier | 退出码 |
|---------|------------|------------|--------|
| 输入文件不存在 | `SCRIPT_FILE_NOT_FOUND` | unrecoverable | 30 |
| outline.txt 为空 | `SCRIPT_EMPTY_OUTLINE` | unrecoverable | 30 |
| Schema 校验失败 | `SCRIPT_INVALID_MANIFEST` | unrecoverable | 30 |
| LLM 回调失败 | `SCRIPT_LLM_CALL_FAILED` | retryable | 10 |
| 所有段落解析失败 | `SCRIPT_ALL_PARSE_FAILED` | unrecoverable | 30 |
| 所有段落质检失败 | `SCRIPT_ALL_SEGMENTS_FAILED` | unrecoverable | 30 |
| ≥50% 段落 needs_review | `SCRIPT_MAJORITY_FAILED` | degradable | 20 |

### 成功场景（exit 0，ok=true）

| 场景 | 行为 |
|------|------|
| 全部段落通过 | needs_review_any=false |
| <50% 段落 needs_review | needs_review_any=true，对应段落标注 |
| 一致性检查发现问题 | 记录在 consistency_check，并使 `metrics.consistency_check_passed=false` |
| 总字数偏差 > 20% | warning 日志 + metrics（由 G-Script 门禁决定是否重跑） |
| 可选输入缺失 | 跳过对应上下文 |

### 边界场景

| 场景 | 行为 |
|------|------|
| 单段解析失败（重试耗尽） | 空壳 segment（text=raw前500字符），needs_review=true |
| 总字数偏差 > 30% | exit 0 + warning（已生成全部，retryable 无意义） |

---

## 八、质检规则

### 8.1 单段质检（纯 Python）

| 检查项 | 规则 | 失败行为 |
|--------|------|---------|
| 字数范围 | `target × 0.8 ≤ word_count ≤ target × 1.2` | 重试 |
| 句长上限 | 所有句子 ≤ max_sentence_words 词 | 重试 |
| 套话黑名单 | cliche_blacklist 中短语不得出现（不区分大小写） | 重试 |
| 画面锚点 | visual_intent ≥ 10 字符 | 重试 |
| 镜头提示 | ≥ 2 项（≥1 镜头类型词 + ≥1 内容实体词） | 重试 |
| 断句点 | 非空、严格单调递增、值在 [1, word_count-2] | 重试 |
| 情绪标签 | 在合法枚举内 | 重试 |
| JSON 完整性 | output.schema.json 校验通过 | 重试 |

> **镜头类型词白名单**：close-up, wide-shot, establishing, action, reaction, over-shoulder, pan, tracking, medium-shot, aerial, pov, montage

### 8.2 全篇一致性（纯 Python）

> **Oracle #7 修复**：v0.1 只 Python，不调 LLM。

| 检查项 | 规则 | 失败行为 |
|--------|------|---------|
| 人名统一 | 同一人物不同写法 = 0 | 自动替换为首次写法 |
| 重复句 | 全篇任意段对 Jaccard > 0.85 = 0 | 标记，并使 consistency_check 失败 |
| 总字数偏差 | 记录值 | ≤0.2 正常，>0.2 warning |
| 段落覆盖 | opening + closing 必须存在 | 缺失则追加生成 |

### 8.3 可配音性（纯 Python）

分句规则：`.!?` + 换行。难词识别：大写非句首词、非 ASCII 词、长度 >12 字符词。

---

## 九、幂等 / resume / 缓存

### resume

> **Oracle #4 修复**：段落级 resume。

| 场景 | 行为 |
|------|------|
| `--resume` | 扫描 validate.json(overall_passed=true) → 跳过已完成段落 |
| `--force` | 删除全部产物 + llm 落盘，重跑 |
| attempt > 1 | 编排层传新 output-dir |

### 缓存键

> **Oracle #2 修复**：完整 5 要素。

```
cache_key = sha256(inputs_hash + prompt_hash + output_schema_hash + model_id + params_hash)
```

**params_hash 包含**：temperature, max_tokens, target_duration_min, target_wpm, segment_target_words, max_sentence_words, tone, cliche_blacklist, 段落规划表。

---

## 十、LLM 全量落盘

> **Oracle #3 修复**：request.json 含完整已渲染 messages。

### request.json

```json
{
  "timestamp": "2026-02-22T20:00:00Z",
  "model_id": "claude-sonnet-4-20250514",
  "messages": [
    { "role": "system", "content": "You are a professional..." },
    { "role": "user", "content": "# Task\n\nYou are writing segment 0 of 6..." }
  ],
  "sampling_params": { "temperature": 0.7, "max_tokens": 2000, "stop": null },
  "prompt_template": "prompt.md",
  "prompt_hash": "sha256:e5f6...",
  "output_schema_hash": "sha256:1a2b...",
  "variables": { "segment_index": 0, "total_segments": 6, "section_type": "opening" },
  "cache_key": "sha256:..."
}
```

### validate.json

```json
{
  "schema_valid": true,
  "qc_checks": {
    "word_count": {"passed": true, "actual": 198, "range": [160, 240]},
    "max_sentence_words": {"passed": true, "actual": 22, "limit": 25},
    "cliche_count": {"passed": true, "count": 0},
    "visual_intent": {"passed": true, "length": 128},
    "shot_hint_keywords": {"passed": true, "count": 3, "has_shot_type": true, "has_entity": true},
    "break_points": {"passed": true, "count": 3, "monotonic": true, "range_valid": true}
  },
  "overall_passed": true,
  "needs_review": false,
  "model_id": "claude-sonnet-4-20250514",
  "usage": { "input_tokens": 1500, "output_tokens": 800 }
}
```

---

## 十一、模块内部结构

```
modules/08-scriptwriting/
├── run.py              # CLI 入口
├── __init__.py
├── lib/
│   ├── __init__.py
│   ├── planner.py      # 段落规划
│   ├── generator.py    # LLM 调用封装
│   ├── qc.py           # 质检（单段 + 一致性）
│   ├── cliche.py       # 套话检测
│   └── voiceability.py # 可配音性检查
├── module.yaml
└── tests/
    ├── test_planner.py
    ├── test_qc.py
    └── test_cliche.py
```

### module.yaml

```yaml
name: 08-scriptwriting
version: 0.1.0
stage: P2
type: prompt
description: 分段写稿修辞（LLM 推理 + Python 质检）
runtime: local
dependencies:
  external: []
  python: []
inputs:
  - role: media_metadata
  - role: movie_outline
  - role: beat_sheet
    optional: true
  - role: narrative_constraints
    optional: true
  - role: emotion_plan
    optional: true
  - role: knowledge_base
    optional: true
outputs:
  - role: script_segments
  - role: script_plain
  - role: generation_log
```

---

## 十二、Schema 文件关系

| Schema | 路径 | 用途 |
|--------|------|------|
| `contracts/script-segments.schema.json` | 业务契约 | 校验完整 script-segments.json 产物 |
| `prompts/08-scriptwriting/output.schema.json` | LLM 约束 | 校验单段 LLM 返回 JSON |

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
| `test_planner.py` | 字数推算、分段数量、section 分配、params_hash |
| `test_qc.py` | 字数/句长/情绪/锚点/shot_hint/break_points/一致性 |
| `test_cliche.py` | 黑名单匹配、大小写不敏感 |

### 集成测试（Mock LLM）

| 测试 | 覆盖 |
|------|------|
| mock → 正常生成 | 黄金路径 |
| mock → 质检失败 → 重试 → 通过 | 重试路径 |
| mock → 全部失败 → exit 30 | 错误路径 |
| mock → 解析失败 → 空壳 segment + needs_review | 降级路径 |
| mock → ≥50% needs_review → exit 20 | 多段失败 |
| `--resume` 段落级恢复 | resume |
| request.json 审计完整性 | 落盘 |

`LLM_MOCK=true` → 从 `prompts/08-scriptwriting/fixtures/` 读预定义响应。

---

## 十五、Oracle 审核记录

| # | 严重度 | 问题 | 处理 |
|---|--------|------|------|
| 1 | CRITICAL | prompt 路径与架构 11.2 不一致 | ✅ 统一 prompt.md 唯一入口 |
| 2 | CRITICAL | cache key 缺 output_schema_hash/params_hash | ✅ 补全 5 要素 |
| 3 | CRITICAL | request.json 缺已渲染 messages/usage | ✅ 含完整 messages + sampling_params |
| 4 | MAJOR | --resume 不支持段落级 | ✅ validate.json 为完成标记 |
| 5 | MAJOR | needs_review 字段缺失 | ✅ 增加段落级 + 顶层 |
| 6 | MAJOR | break_points 不精确 | ✅ 定义分词/0-based/单调递增/句边界 |
| 7 | MAJOR | 一致性 Python vs LLM 矛盾 | ✅ v0.1 只 Python |
| 8 | MAJOR | 错误分级冲突 | ✅ 重写策略表 |
| 9 | MINOR | 元数据 fallback 缺失 | ✅ 定义默认值 |
| 10 | MINOR | shot_hint_keywords 约束弱 | ✅ 要求镜头词+实体词 |

### 开放问题决议

| 问题 | 决策 |
|------|------|
| Q1 LLM 调用 | 编排层回调 ($LLM_CALLBACK) |
| Q2 重复句 | Jaccard 0.85，全篇任意段对 |
| Q3 段落 resume | 支持 |
| Q4 schema 拆分 | contracts/ = 产物，prompts/ = LLM 约束 |
| Q5 temperature | 可选 params，参与 params_hash |

---

## 十六、接口关系

### 上游

| 来源 | 角色 | 用途 |
|------|------|------|
| 00-media-ingest | media_metadata | 时长/标题 |
| 用户 | movie_outline | 剧情大纲 |

### 下游

| 消费 | 角色 | 用途 |
|------|------|------|
| ⑨ 镜头规划 | script_segments | visual_intent + shot_hint_keywords |
| ⑫ 配音合成 | script_segments | text + break_points |
| ⑯ SEO | script_segments | 关键词提取 |
| G-Script 门禁 | script_segments | needs_review_any / deviation |

---

## 十七、Prompt Module 通用规范（首次定义）

> 后续 ①⑤⑥⑦⑯ 必须遵循：

| 约定 | 内容 |
|------|------|
| 入口模板 | `prompts/<module>/prompt.md`（唯一入口） |
| 输出约束 | `prompts/<module>/output.schema.json` |
| LLM 调用 | `$LLM_CALLBACK` 回调 |
| request.json | 已渲染 messages + sampling_params + prompt_hash + output_schema_hash + cache_key |
| 缓存键 | inputs_hash + prompt_hash + output_schema_hash + model_id + params_hash |
| needs_review | QC 耗尽 → true，顶层 needs_review_any |
| 落盘 | `llm/<module>/seg_XXX/{request.json, raw.txt, parsed.json, validate.json}` |
| 一致性 | v0.1 纯 Python |
| Mock | `LLM_MOCK=true` → fixtures |
