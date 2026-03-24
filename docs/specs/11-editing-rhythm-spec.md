# ⑪ 剪辑节奏（11-editing-rhythm）— 实现规格

> 版本: 0.4 | 状态: Sintel Fix 回写 | 作者: Jimi

---

## 一、模块概要

| 项 | 说明 |
|----|------|
| 模块名 | `11-editing-rhythm` |
| 类型 | CLI 模块（纯 Python 确定性逻辑，无 LLM） |
| 阶段 | P3 |
| 职责 | 以⑫配音时间戳为时间轴基准，结合⑥节拍表的章节结构和③场景索引的镜头数据，将离散的视频片段编排成具有节奏感的叙事序列，输出可供⑰直接渲染的 EDL 时间线 |
| 入口 | `modules/11-editing-rhythm/run.py` |
| 版本定位 | **v0.1（最小可用版）**：确定性时间线组装 + 基础节奏调整 + 固定转场规则 |

### v0.1 vs v1.0

| 能力 | v0.1（当前） | v1.0（完整版） |
|------|-------------|---------------|
| 镜头来源 | ③ scene_index sequences + ⑥ sequence_id_range 直接选取 | ⑨ 镜头规划表（精确匹配 + 置信度排序） |
| 节奏控制 | ⑥ emotion_arc + ⑧ emotion_label 做粗粒度调整 | ⑦ 情绪曲线逐帧强度 + 内容类型豁免 |
| 转场类型 | 3 种基础转场（cut / dissolve / fade） | 匹配剪辑 / 动作剪辑 / 条件分支 |
| 轨道数 | 2 轨（video + narration） | 4 轨（video + narration + bgm + sfx） |
| 切点策略 | 句子边界 + 固定偏移（cut_offset_sec） | "观众理解时刻"语义对齐 |
| 冲突解决 | 配音时长优先，镜头时长适配 | 双向协商 + 人工审核候选 |

---

## 二、CLI 参数定义

严格遵循架构统一接口，**不添加模块专有 CLI 参数**：

```bash
python modules/11-editing-rhythm/run.py \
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
  "module_name": "11-editing-rhythm",
  "module_version": "0.1.0",
  "run_id": "run_20260225_001",
  "attempt": 1,
  "params": {
    "cut_offset_sec": 0.3,
    "min_shot_duration_sec": 1.0,
    "max_shot_duration_sec": 8.0,
    "default_pause_sec": 0.0,
    "language": "en"
  },
  "inputs": [
    {
      "role": "voiceover_timestamps",
      "path": "runs/run_20260225_001/artifacts/12-tts-voiceover/voiceover-timestamps.json",
      "sha256": "a1b2c3..."
    },
    {
      "role": "script_segments",
      "path": "runs/run_20260225_001/artifacts/08-scriptwriting/script-segments.json",
      "sha256": "d4e5f6..."
    },
    {
      "role": "beat_sheet",
      "path": "runs/run_20260225_001/artifacts/06-beat-structure/beat-sheet.json",
      "sha256": "g7h8i9..."
    },
    {
      "role": "scene_index",
      "path": "runs/run_20260225_001/artifacts/03-note-taking/scene_index.json",
      "sha256": "j1k2l3..."
    },
    {
      "role": "proxy_video",
      "path": "runs/run_20260225_001/artifacts/00-media-ingest/proxy.mp4",
      "sha256": "m4n5o6..."
    }
  ]
}
```

**必填 inputs**：
- `role: voiceover_timestamps` — ⑫ 输出的句级时间戳（时间轴基准锚点）
- `role: script_segments` — ⑧ 输出的脚本段落（情绪标签 + 画面意图）
- `role: scene_index` — ③ 输出的场景索引（镜头素材来源）
- `role: proxy_video` — ⓪ 输出的代理视频（素材引用 + 时长参考）

**可选 inputs**：
- `role: beat_sheet` — ⑥ 输出的节拍表（章节结构 + 时间预算）。缺失时按配音段落均分章节，needs_review=true

**可选 params（有默认值）**：
- `cut_offset_sec`（默认 `0.3`，范围 [0.0, 1.0]）— 句子边界后延迟切点的偏移量（秒），模拟"观众理解时刻"
- `min_shot_duration_sec`（默认 `1.0`，范围 [0.5, 3.0]）— 单个镜头最短时长（秒）
- `max_shot_duration_sec`（默认 `8.0`，范围 [3.0, 15.0]）— 单个镜头最长时长，超出则强制切分
- `default_pause_sec`（默认 `0.0`，范围 [0.0, 2.0]）— 章节间额外停顿（秒），0 = 不加额外停顿
- `language`（默认 `en`）— v0.1 仅支持英文

---

## 三、输入 / 输出 Schema 字段

### 输入角色

| 角色 | 来源模块 | 必填 | 说明 |
|------|----------|------|------|
| `voiceover_timestamps` | `12-tts-voiceover` | ✅ | 句级时间戳（全局时间线基准） |
| `script_segments` | `08-scriptwriting` | ✅ | 脚本段落（emotion_label / visual_intent）。**v0.1 消费字段**：`id`、`index`、`emotion_label`。**v0.1 暂不消费**：`visual_intent`、`shot_hint_keywords`（记录到 provenance.unused_fields） |
| `scene_index` | `03-note-taking` | ✅ | 场景索引（sequences / shots / timecodes） |
| `proxy_video` | `00-media-ingest` | ✅ | 代理视频文件（素材引用路径 + 时长） |
| `beat_sheet` | `06-beat-structure` | ❌ | 节拍表（章节结构 + emotion_arc）。缺失时降级 |

### 输出产物（写入 output-dir）

| 角色 | 文件名 | 格式 | 说明 |
|------|--------|------|------|
| `edl_timeline` | `edl-timeline.json` | JSON | 核心产出：EDL 时间线（通过 `contracts/edl-timeline.schema.json` 校验） |
| `rhythm_report` | `rhythm-report.json` | JSON | 节奏分析报告（每章节节奏统计 + 校验结果） |

### edl-timeline.json 完整示例

```json
{
  "schema_version": "1.0",
  "target_duration_sec": 420.0,
  "actual_duration_sec": 418.5,
  "duration_deviation_pct": 0.36,
  "total_clips": 42,
  "total_chapters": 5,
  "tracks": {
    "video": [
      {
        "track_id": "video",
        "clip_ref": "runs/run_20260225_001/artifacts/00-media-ingest/proxy.mp4",
        "in_point": 12.5,
        "out_point": 17.8,
        "timeline_start": 0.0,
        "timeline_end": 5.3,
        "transition": { "type": "cut", "duration": 0.0 },
        "narration_anchor": "seg_001",
        "chapter_id": "ch_001",
        "volume_db": -100.0
      },
      {
        "track_id": "video",
        "clip_ref": "runs/run_20260225_001/artifacts/00-media-ingest/proxy.mp4",
        "in_point": 45.2,
        "out_point": 51.0,
        "timeline_start": 5.3,
        "timeline_end": 11.1,
        "transition": { "type": "dissolve", "duration": 0.5 },
        "narration_anchor": "seg_002",
        "chapter_id": "ch_002",
        "volume_db": -100.0
      }
    ],
    "narration": [
      {
        "track_id": "narration",
        "clip_ref": "runs/run_20260225_001/artifacts/12-tts-voiceover/voiceover.wav",
        "in_point": 0.0,
        "out_point": 78.2,
        "timeline_start": 0.0,
        "timeline_end": 78.2,
        "transition": { "type": "cut", "duration": 0.0 },
        "narration_anchor": "seg_001",
        "chapter_id": "ch_001",
        "volume_db": 0.0
      }
    ]
  },
  "chapters": [
    {
      "chapter_id": "ch_001",
      "chapter_label": "Opening Hook: The Wasteland Awakens",
      "timeline_start": 0.0,
      "timeline_end": 21.0,
      "segment_ids": ["seg_001"],
      "shot_count": 4,
      "avg_shot_duration_sec": 5.25,
      "emotion_arc": "tension"
    }
  ],
  "validation": {
    "overlaps": 0,
    "gaps_over_2s": 0,
    "segments_covered": 6,
    "segments_total": 6,
    "coverage_pct": 100.0,
    "duration_deviation_pct": 0.36,
    "min_shot_duration_sec": 1.2,
    "max_shot_duration_sec": 7.8
  },
  "needs_review": false
}
```

### edl-timeline.json 顶层字段说明

| 字段 | 类型 | 必填 | 说明 | 校验规则 |
|------|------|------|------|---------|
| `schema_version` | string | ✅ | 固定 `"1.0"` | — |
| `target_duration_sec` | float | ✅ | 目标总时长（秒），来自 beat_sheet 或 voiceover 总时长 | > 0 |
| `actual_duration_sec` | float | ✅ | 实际时间线总时长（秒） | > 0 |
| `duration_deviation_pct` | float | ✅ | `abs(actual - target) / target * 100` | — |
| `total_clips` | int | ✅ | video 轨道总片段数 | ≥ 1 |
| `total_chapters` | int | ✅ | 章节总数 | ≥ 1 |
| `tracks` | object | ✅ | 轨道字典，v0.1 含 `video` + `narration` | — |
| `chapters` | array | ✅ | 章节时间线映射列表 | — |
| `validation` | object | ✅ | EDL 校验结果摘要 | — |
| `needs_review` | bool | ✅ | 是否需要人工审核 | — |

### tracks.video[] / tracks.narration[] 字段说明

| 字段 | 类型 | 必填 | 说明 | 校验规则 |
|------|------|------|------|---------|
| `track_id` | string | ✅ | 轨道标识：`video` 或 `narration` | 枚举 |
| `clip_ref` | string | ✅ | 素材引用路径（取自 manifest 对应 input role 的 `path` 字段，video 轨 = `proxy_video.path`，narration 轨 = `voiceover_timestamps.path` 对应的音频文件路径） | 非空 |
| `in_point` | float | ✅ | 素材内起点（秒） | ≥ 0 |
| `out_point` | float | ✅ | 素材内终点（秒） | > in_point |
| `timeline_start` | float | ✅ | 在最终时间线上的起始位置（秒） | ≥ 0 |
| `timeline_end` | float | ✅ | 在最终时间线上的结束位置（秒） | > timeline_start |
| `transition` | object | ✅ | 转场：`{type, duration}` | type 枚举见第八节 |
| `narration_anchor` | string | ✅ | 对应的 script_segments segment_id | 非空 |
| `chapter_id` | string | ✅ | 所属章节 ID | 非空 |
| `volume_db` | float | ✅ | 音量调整（dB）。video 轨 = -100.0（静音），narration 轨 = 0.0 | — |

**4.3 合同合规声明**：每个 EDL clip（video 轨和 narration 轨）**必须包含以上全部 10 个字段**，无可空字段。单位统一为秒（float，精度 ≤ 3 位小数）。`transition` 对象必须同时包含 `type`（string 枚举）和 `duration`（float ≥ 0）。此字段集与当前 `edl-timeline.schema.json` 契约及 `docs/architecture.md` 中的模块接口说明保持一致（track_id / clip_ref / in_point / out_point / timeline_start / transition{type,duration} / narration_anchor / volume_db），额外增加 `timeline_end`（⑰ render 消费便利）和 `chapter_id`（章节归属）。

### chapters[] 字段说明

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `chapter_id` | string | ✅ | 章节 ID（来自 beat_sheet，或自动生成 `ch_NNN`） |
| `chapter_label` | string | ✅ | 章节标题（来自 beat_sheet，或 "Chapter N"） |
| `timeline_start` | float | ✅ | 章节在时间线上的起始位置 |
| `timeline_end` | float | ✅ | 章节在时间线上的结束位置 |
| `segment_ids` | string[] | ✅ | 该章节包含的 segment ID 列表 |
| `shot_count` | int | ✅ | 该章节的 video 片段数 |
| `avg_shot_duration_sec` | float | ✅ | 该章节平均镜头时长 |
| `emotion_arc` | string | ✅ | 章节情绪（来自 beat_sheet 或 "neutral"） |

### validation 字段说明

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `overlaps` | int | ✅ | video 轨道时间重叠数（应为 0） |
| `gaps_over_2s` | int | ✅ | video 轨道超过 2s 的间隙数 |
| `segments_covered` | int | ✅ | 在 EDL 中有对应条目的 segment 数 |
| `segments_total` | int | ✅ | script_segments 总段落数 |
| `coverage_pct` | float | ✅ | `segments_covered / segments_total * 100` |
| `duration_deviation_pct` | float | ✅ | 时长偏差百分比 |
| `min_shot_duration_sec` | float | ✅ | video 轨最短片段时长 |
| `max_shot_duration_sec` | float | ✅ | video 轨最长片段时长 |
| `source_coverage_sec` | float | ❌ | 合并 source window 后的总覆盖时长 |
| `source_coverage_pct` | float | ❌ | 合并 source window 后覆盖源片的百分比 |
| `max_source_gap_sec` | float | ❌ | 全局最大 source 缺口（含中段与尾段） |
| `leading_source_gap_sec` | float | ❌ | source 起始到第一段素材的缺口 |
| `trailing_source_gap_sec` | float | ❌ | 最后一段素材到源片末尾的缺口 |
| `source_end_sec` | float | ❌ | EDL 最后一段素材落到源片的最远位置 |

### result.json 完整示例

```json
{
  "schema_version": "1.0",
  "ok": true,
  "module_name": "11-editing-rhythm",
  "module_version": "0.1.0",
  "run_id": "run_20260225_001",
  "attempt": 1,
  "inputs_hash": "sha256:b2c3d4e5...",
  "outputs": [
    {
      "role": "edl_timeline",
      "path": "edl-timeline.json",
      "sha256": "c3d4e5f6...",
      "contract": "edl-timeline.schema.json"
    },
    {
      "role": "rhythm_report",
      "path": "rhythm-report.json",
      "sha256": "d4e5f6a1..."
    }
  ],
  "metrics": {
    "total_clips": 42,
    "total_chapters": 5,
    "actual_duration_sec": 418.5,
    "target_duration_sec": 420.0,
    "duration_deviation_pct": 0.36,
    "avg_shot_duration_sec": 9.96,
    "min_shot_duration_sec": 1.2,
    "max_shot_duration_sec": 7.8,
    "segments_covered": 6,
    "segments_total": 6,
    "source_coverage_sec": 612.4,
    "source_coverage_pct": 68.961,
    "max_source_gap_sec": 42.8,
    "leading_source_gap_sec": 0.0,
    "trailing_source_gap_sec": 18.6,
    "source_end_sec": 869.4,
    "source_overlaps": 0,
    "transition_bridge_gap_sec": 12.0,
    "source_jump_p95_sec": 18.5,
    "jump_outlier_count": 0,
    "pacing_run_length_max": 4,
    "duration_variance_by_chapter_max": 0.82,
    "keybeat_literal_alignment_rate": 75.0,
    "ending_sequence_closure_score": 0.8,
    "overlaps": 0,
    "gaps_over_2s": 0,
    "needs_review": false,
    "beat_sheet_available": true,
    "processing_time_sec": 2.1
  },
  "provenance": {
    "tool_versions": {},
    "contracts_version": "1.0",
    "hostname": "mac-m1"
  },
  "error": null,
  "processing_time_sec": 2.1
}
```

---

## 四、文件落盘位置

```
runs/<run-id>/
├── artifacts/
│   └── 11-editing-rhythm/          # = output-dir
│       ├── result.json             # 模块结果信封
│       ├── edl-timeline.json       # 核心产出（EDL 时间线）
│       └── rhythm-report.json      # 节奏分析报告
└── logs/
    └── 11-editing-rhythm/
        └── run.log
```

- `output-dir` 下的文件是正式产物（jobctl merge-result 引用）
- 无 LLM 落盘目录（纯确定性模块）

---

## 五、执行流程（步骤化）

### 5.1 run.py 执行流程

```
Step 1: 校验 input-manifest
  - schema 校验（validate_manifest）
  - inputs 中必须有 role=voiceover_timestamps、role=script_segments、role=scene_index、role=proxy_video
  - 所有 inputs 文件存在性检查
  - 若 sha256 存在 → 校验匹配（不匹配 → exit 30 EDIT_SHA256_MISMATCH）
  - params 范围校验：
    - cut_offset_sec ∈ [0.0, 1.0]
    - min_shot_duration_sec ∈ [0.5, 3.0]
    - max_shot_duration_sec ∈ [3.0, 15.0]
    - min < max（否则 exit 30 EDIT_INVALID_MANIFEST）
    - default_pause_sec ∈ [0.0, 2.0]
    - language 必须为 en（v0.1）
  - 校验失败 → exit 30 EDIT_INVALID_MANIFEST

Step 2: 读取输入
  - 解析 voiceover-timestamps.json（JSON 损坏 → exit 30 EDIT_TIMESTAMPS_CORRUPT）
    → 提取 segments[]（id / index / offset_sec / duration_sec / sentences[]）
    → 提取 total_duration_sec（旁白总时长 = 时间线基准长度）
    → segments 为空 → exit 30 EDIT_EMPTY_SEGMENTS
  - 解析 script-segments.json（JSON 损坏 → exit 30 EDIT_SCRIPT_CORRUPT）
    → 提取 segments[]（id / index / section / emotion_label / visual_intent / shot_hint_keywords）
    → 构建 segment_id → segment 映射
  - **⑫ 与 ⑧ 对齐规则**：
    - 主键：`segment_id`（⑫ voiceover_timestamps.segments[].id == ⑧ script_segments.segments[].id）
    - 对齐方式：按 segment_id 做内连接（inner join）
    - 不匹配处理：
      - ⑫ 中存在但 ⑧ 中不存在的 segment_id → 该 segment 使用默认 emotion_label="neutral"，visual_intent=null，记录 warning
      - ⑧ 中存在但 ⑫ 中不存在的 segment_id → 跳过（无时间戳则无法布局），记录 warning
      - 两侧 segment 数量不一致 → needs_review=true
    - 回退：若 segment_id 字段缺失，按 index 顺序（0-based）一一对应，多余部分截断并记录 warning
  - 解析 scene_index.json（JSON 损坏 → exit 30 EDIT_SCENE_INDEX_CORRUPT）
    → 提取 sequences[]（id / shots[] / start_sec / end_sec）
    → 构建 sequence_id → sequence 映射
    → 提取影片总时长：优先 proxy_duration_sec；fallback max(seq.end_sec)
  - 探测 proxy_video 时长（ffprobe，超时 → exit 10 EDIT_FFPROBE_TIMEOUT；文件不存在 → exit 30 EDIT_PROXY_NOT_FOUND）
    → 提取 proxy_path = manifest 中 role=proxy_video 的 path（用于 video 轨 clip_ref）
    → 提取 proxy_duration_sec
  - 如有 beat_sheet → 解析（JSON 损坏 → 记录 warning，视为缺失）
    → 提取 chapters[]（chapter_id / chapter_label / target_duration_sec / sequence_id_range / emotion_arc）
    → 提取 target_duration_sec（顶层）
    → beat_sheet_available = true
  - 如无 beat_sheet → beat_sheet_available = false，进入降级模式（Step 3 处理）

Step 3: 构建 segment-to-chapter 映射（mapper.py）
  A) beat_sheet 可用时：
    - 按 beat_sheet.chapters 顺序，将 script_segments 按 index 顺序分配到各章节
    - 分配策略：按章节 target_words 比例分配 segments
      - 计算每章节 target_words 占总 target_words 的比例
      - 按比例将 segments 顺序分配（不拆分单个 segment）
      - 最后一个章节兜底接收剩余 segments
    - 每个 segment 获得 chapter_id、chapter_label、emotion_arc
  B) beat_sheet 缺失时（降级）：
    - 将所有 segments 视为单一章节
    - chapter_id = "ch_001"，chapter_label = "Full Commentary"
    - emotion_arc = "neutral"
    - needs_review = true

Step 4: 构建镜头选取（mapper.py）
  对每个章节：
  A) beat_sheet 可用且 sequence_id_range 非空时：
    - 从 scene_index 中查找 sequence_id_range 对应的 sequences
    - 收集这些 sequences 下的所有 shots（按 timecode_in 排序）
    - 若找到 0 个 shots → fallback 到 B
  B) 无 sequence_id_range 或无匹配 shots 时：
    - 使用 proxy_video 作为连续素材
    - 按章节在影片中的时间比例，计算 in_point / out_point 区间
    - 在区间内按 avg_shot_duration 均匀切分为虚拟 shots
  - avg_shot_duration = 章节旁白时长 / 目标镜头数
  - 目标镜头数 = max(1, round(章节旁白时长 / 5.0))（默认每 5 秒一个镜头）
  - avg_shot_duration 钳制到 [params.min_shot_duration_sec, params.max_shot_duration_sec]
  - 每个 shot 记录：shot_id / in_point / out_point / source（"scene_index" 或 "proxy_continuous"）

Step 5: 计算时间线布局（layout.py）
  A) Narration 轨道：
    - 直接使用 voiceover_timestamps 的 segments
    - 每个 segment 生成一个 narration clip：
      - clip_ref = voiceover-timestamps.json 的 `audio_path` 字段（必填；若该字段缺失或为空 → 回退使用 manifest 中 role=voiceover_timestamps 的 `path` 字段原值，不做扩展名猜测）
      - in_point = segment.offset_sec
      - out_point = segment.offset_sec + segment.duration_sec
      - timeline_start = segment.offset_sec（旁白即时间线基准）
      - timeline_end = timeline_start + segment.duration_sec
      - volume_db = 0.0
  B) Video 轨道：
    - 对每个 segment，取其分配到的 shots 列表
    - 将 shots 按顺序铺在 segment 的时间区间内
    - 每个 shot 的 timeline 时长 = segment 时长 / 该 segment 的 shot 数
    - 应用 cut_offset_sec：在句子边界处，视频切点延迟 cut_offset_sec
      - 遍历 segment.sentences[]，在每个 sentence 结束时间 + cut_offset_sec 处插入切点
      - 若 cut_offset_sec 导致切点超出 segment 边界 → 裁剪到 segment 边界
    - 每个 video clip：
      - clip_ref = proxy_path（manifest 中 role=proxy_video 的 path）
      - in_point / out_point = shot 在源视频中的时间区间
      - 若 shot 源时长短于目标 clip 时长，`source_out` 按 shot 边界封顶（不外推）
      - timeline_start / timeline_end = 在最终时间线上的位置
      - volume_db = -100.0（静音，旁白轨提供音频）
  C) Sintel 修复预处理（进入 Step 6 前执行）：
    - `fill_video_gaps`：补齐 video 轨空洞（优先扩展前一镜头，必要时补前导片段）
    - `clamp_clips_to_narration`：将 clip 时间窗钳制到所属 narration segment 边界
    - `split_long_clips`：将超过 `max_shot_duration_sec` 的 clip 等分切片

Step 6: 应用节奏调整（rhythm.py）
  - 对每个 video clip，根据所属章节的 emotion_arc 调整时长：
    | emotion_arc | shot_duration_factor | min_shot_sec | 说明 |
    |-------------|---------------------|--------------|------|
    | tension     | 0.85                | 1.0          | 快切制造紧张 |
    | climax      | 0.80                | 0.8          | 极速切换高潮 |
    | humor       | 1.00                | 1.5          | 正常节奏，留住笑点 |
    | sadness     | 1.15                | 2.0          | 慢切让情绪呼吸 |
    | calm        | 1.10                | 1.5          | 舒缓节奏 |
    | awe         | 1.20                | 2.5          | 延长镜头展示奇观 |
  - 调整后的 shot 时长 = original_duration × shot_duration_factor
  - 裁剪到 [min_shot_sec, max_shot_duration_sec] 范围
  - 调整后重新计算 timeline_start / timeline_end（保持连续无间隙）
  - 使用 `narration_offset_map` 记录每个 segment 的旁白锚点，调整后调用 `_anchor_segment_to_narration` 回锚，防止重排后时间漂移
  - 若调整导致 video 轨总时长与 narration 轨不匹配：
    - **局部比例回分配**：计算差值 delta = narration_duration - video_duration
    - 将 delta 按各 clip 时长权重分摊到 segment 内所有 clips（而非仅拉伸最后一个）
    - 分摊公式：clip_i.adjustment = delta × (clip_i.duration / segment_total_duration)
    - 分摊后每个 clip 仍须满足 [min_shot_duration_sec, max_shot_duration_sec] 约束
    - 若某 clip 触及边界无法继续分摊 → 将剩余 delta 转移给相邻 clip
    - **终止条件**：当 segment 内所有 clip 均已触达 min/max 边界，仍有剩余 delta 时：
      - |remaining_delta| ≤ 0.1s → 忽略（精度容差），正常继续
      - |remaining_delta| > 0.1s 且 ≤ segment_duration × 0.5 → 记录 warning（`rhythm_clamp_residual`），needs_review=true，强制将残余均摊到所有 clip（允许突破 min/max ± 10%）
      - |remaining_delta| > segment_duration × 0.5 → exit 20 EDIT_VALIDATION_FAILED（节奏调整无法收敛）
    - 分摊后任何 clip 的 source out_point 不得超出 proxy_duration_sec（超出 → 裁剪到 proxy 边界）
    - 分摊总量 > segment 时长 50% → 记录 warning，needs_review=true

Step 7: 分配转场（transitions.py）
  - 转场规则表：
    | 上下文 | 转场类型 | 时长 |
    |--------|---------|------|
    | 章节内，相邻 clips | cut | 0.0s |
    | 章节边界，相同 emotion_arc | dissolve | 0.3s |
    | 章节边界，不同 emotion_arc | dissolve | 0.5s |
    | 第一个 video clip | 无（cut） | 0.0s |
    | 最后一个 video clip | fade_out | 0.3s |
    | 旁白间隙 > 1.0s 后的首个 clip | fade_in | 0.2s |
  - `dissolve` / `fade` 仅作为转场标记写入 EDL，不在本模块内移动 timeline
  - `dissolve` 若检测到前后片段素材不足，则降级为 `cut`
  - narration 轨道不加转场（全部 cut）

Step 8: 校验 EDL（validator.py）
  - 检查项：
    | 检查项 | 规则 | 失败行为 |
    |--------|------|---------|
    | video 轨无重叠 | 相邻 clip 的 timeline 区间不重叠 | 自动修正：后一 clip 的 start = 前一 clip 的 end |
    | video 轨无大间隙 | 相邻 clip 间隙 ≤ 2.0s | 记录 warning（不修正） |
    | 段落全覆盖 | 每个 script_segment 在 narration 轨有对应 clip | 缺失 → needs_review=true |
    | 总时长偏差 | `abs(actual - target) / target` | 偏差 > 30% → needs_review=true（warning）；偏差 > 50% → exit 20 EDIT_VALIDATION_FAILED |
    | 最短镜头 | video clip 时长 ≥ min_shot_duration_sec × 0.5 | 过短 clip 合并到相邻 clip |
    | 最长镜头 | video clip 时长 ≤ max_shot_duration_sec × 1.5 | 过长 clip 在中点切分 |
    | in_point < out_point | 所有 clip | 违反 → 移除该 clip + warning |
    | timeline 单调递增 | video 轨 timeline_start 严格递增 | 违反 → 按 timeline_start 排序 |
  - 校验后仍有 overlaps > 0 → exit 20 EDIT_VALIDATION_FAILED
  - 构建 validation 摘要对象

Step 9: 写入产物
  - 构建 chapters[] 时间线映射（从 video 轨 clips 聚合每章节的 timeline 范围）
  - 写入 edl-timeline.json（完整 EDL 时间线）
  - 写入 rhythm-report.json（每章节节奏统计 + 校验详情）
  - `rhythm-report.json.metrics.structural_continuity` 额外输出：
    - `transition_bridge_gap_sec`: chapter 边界前后 source 跳跃的最大值
    - `source_jump_p95_sec`: 全片 source jump 的 p95
    - `jump_outlier_count`: `source_jump_sec > 45s` 的跳跃次数
    - `pacing_run_length_max`: 同一节奏长度连续 run 的最大值
    - `duration_variance_by_chapter`: 每章镜头时长方差
    - `keybeat_literal_alignment_rate`: 以每章首/尾 segment 为 key beat 的 literal 对齐率（`subtitle_anchor` 或 `sentence_aligned` 视为 literal）
    - `ending_sequence_closure_score`: 基于尾章 clip 数、尾段 gap、末尾 transition 与 jump 稳定度计算的 0-1 分值
  - 计算所有产物文件 SHA256
  - 写盘失败 → exit 30 EDIT_WRITE_FAILED
  - 写入 result.json（调用 core.result.write_result）
```

---

## 六、失败分类与返回码

### 6.1 Q11 report-only 指标说明

Q11 新增指标当前全部为 report-only：

- 不改变 `edl-timeline.schema.json` 既有 contract；
- 通过 `rhythm-report.json` 与 `result.json.metrics` 暴露给 gate / evidence bundle；
- `G-EditRhythm` 当前只以 warn 级观测，不作为 hard fail 条件。

### 6.2 canonical result 暴露规则

凡 `G-EditRhythm` 会读取的硬指标，必须同时进入 `result.json.metrics`。当前最少包括：

- `overlaps`
- `source_overlaps`
- `segments_coverage_pct`
- `duration_deviation_pct`
- `max_source_gap_sec`
- `trailing_source_gap_sec`
- `needs_review`

`rhythm-report.json` 保留明细与诊断用途，不替代模块正式 result contract。

### 终止场景

| 错误场景 | error.code | error.tier | 退出码 |
|---------|------------|------------|--------|
| ffprobe 超时或瞬时不可用 | `EDIT_FFPROBE_TIMEOUT` | retryable | 10 |
| 临时文件 IO 失败（磁盘满、权限瞬时错误） | `EDIT_IO_TRANSIENT` | retryable | 10 |
| 输入文件不存在 | `EDIT_FILE_NOT_FOUND` | unrecoverable | 30 |
| input-manifest schema 校验失败 | `EDIT_INVALID_MANIFEST` | unrecoverable | 30 |
| voiceover-timestamps.json 解析失败 | `EDIT_TIMESTAMPS_CORRUPT` | unrecoverable | 30 |
| script-segments.json 解析失败 | `EDIT_SCRIPT_CORRUPT` | unrecoverable | 30 |
| scene_index.json 解析失败 | `EDIT_SCENE_INDEX_CORRUPT` | unrecoverable | 30 |
| beat-sheet.json 解析失败（必填时） | `EDIT_BEAT_SHEET_CORRUPT` | unrecoverable | 30 |
| proxy 视频不存在或无法探测 | `EDIT_PROXY_NOT_FOUND` | unrecoverable | 30 |
| voiceover_timestamps segments 为空 | `EDIT_EMPTY_SEGMENTS` | unrecoverable | 30 |
| 输入文件 SHA256 校验不匹配 | `EDIT_SHA256_MISMATCH` | unrecoverable | 30 |
| 产物写盘失败 | `EDIT_WRITE_FAILED` | unrecoverable | 30 |
| EDL 校验修正后仍有重叠 | `EDIT_VALIDATION_FAILED` | degradable | 20 |

### 成功场景（exit 0，ok=true）

| 场景 | 行为 |
|------|------|
| 全部校验通过 | needs_review=false |
| beat_sheet 缺失 → 单章节降级 | needs_review=true |
| beat_sheet.json 解析失败（可选输入）→ 视为缺失 | needs_review=true |
| scene_index 无匹配 shots → proxy 连续切分 | needs_review=true |
| 总时长偏差 > ±30% | needs_review=true |
| 段落未全覆盖 | needs_review=true |
| 节奏调整导致 video/narration 不匹配 > 50% | `EDIT_VALIDATION_FAILED`，exit 20 |

---

## 七、质检规则

### 7.1 EDL 结构校验（PRIMARY，确定性，零成本）

| 检查项 | 规则 | 失败行为 |
|--------|------|---------|
| 字段完整性 | 所有必填字段非空 | exit 30 |
| video 轨无重叠 | 相邻 clip timeline 区间不重叠 | 自动修正 |
| video 轨无大间隙 | 相邻 clip 间隙 ≤ 2.0s | 记录 warning |
| narration 轨连续 | narration clips 按 offset_sec 顺序排列 | 自动排序 |
| 段落全覆盖 | 每个 segment_id 在 narration 轨出现 | needs_review=true |
| 总时长偏差 | > 30% warning + needs_review；> 50% exit 20 | 分级处理 |
| 镜头时长范围 | min_shot × 0.5 ≤ clip 时长 ≤ max_shot × 1.5 | 合并/切分 |
| in_point < out_point | 所有 clip | 移除违规 clip |
| timeline 单调递增 | video 轨 timeline_start 严格递增 | 自动排序 |
| transition 枚举合法 | type ∈ {cut, dissolve, fade_in, fade_out} | 降级为 cut |
| transition duration ≥ 0 | 非负 | 设为 0.0 |
| chapter_id 引用合法 | 所有 clip 的 chapter_id 在 chapters[] 中存在 | 设为最近章节 |
| narration_anchor 引用合法 | 所有 clip 的 narration_anchor 在 script_segments 中存在 | 记录 warning |

### 7.2 节奏质量指标（rhythm-report.json）

| 指标 | 计算方式 | 参考范围 |
|------|---------|---------|
| 每章节平均镜头时长 | 章节 video clips 时长均值 | 2-6s（动作片）/ 4-8s（剧情片） |
| 每章节镜头数 | 章节 video clips 数量 | ≥ 2 |
| 全片平均镜头时长 | 全部 video clips 时长均值 | 3-7s |
| 节奏变化率 | 相邻章节平均镜头时长差异 | 有变化 > 0（单调=无节奏感） |
| 最长连续同时长段 | 连续 N 个 clip 时长差异 < 0.5s | ≤ 5（避免机械感） |

---

## 八、转场规则

### 8.1 转场类型枚举

| 类型 | 含义 | 时长范围 |
|------|------|---------|
| `cut` | 硬切（无过渡） | 0.0s |
| `dissolve` | 叠化（前后画面交叉淡入淡出） | 0.3-0.5s |
| `fade_in` | 从黑场淡入 | 0.2-0.3s |
| `fade_out` | 淡出到黑场 | 0.2-0.3s |

### 8.2 转场选择规则

| 优先级 | 条件 | 转场 | 时长 |
|--------|------|------|------|
| 1 | 第一个 video clip | cut | 0.0s |
| 2 | 最后一个 video clip | fade_out | 0.3s |
| 3 | 旁白间隙 > 1.0s 后的首个 clip | fade_in | 0.2s |
| 4 | 章节边界 + 不同 emotion_arc | dissolve | 0.5s |
| 5 | 章节边界 + 相同 emotion_arc | dissolve | 0.3s |
| 6 | 章节内相邻 clips | cut | 0.0s |

> 优先级从高到低匹配，首个命中的规则生效。

### 8.3 转场应用模型（Sintel 修复后）

v0.4 中，`11-editing-rhythm` 只负责转场类型决策与降级，不执行 dissolve 重叠位移：

- `dissolve` / `fade_in` / `fade_out`：写入 EDL `transition` 字段，timeline 位置保持不变
- `dissolve` 可用性校验：若前一 clip 剩余时长或当前 clip 源时长小于转场时长，则降级为 `cut`
- 降级仅修改 `transition`，不改 `timeline_start` / `timeline_end`

说明：真实画面重叠或效果实现交由渲染侧处理；本模块避免在编排阶段二次位移导致时轴漂移。

---

## 九、幂等 / resume / 缓存

### resume

| 场景 | 行为 |
|------|------|
| `--resume` | 检查 edl-timeline.json 存在 **且** result.json 中 inputs_hash 与当前计算的 inputs_hash 一致 → 跳过；不一致 → 视为输入变更，重新生成 |
| `--force` | 删除全部产物，重跑 |
| attempt > 1 | 编排层传新 output-dir |

### 缓存键

```
inputs_hash = sha256(canonical_json({
  "module_name": "11-editing-rhythm",
  "module_version": "0.1.0",
  "algo_rev": 1,
  "inputs": [
    {"role": "voiceover_timestamps", "sha256": "..."},
    {"role": "script_segments", "sha256": "..."},
    {"role": "scene_index", "sha256": "..."},
    {"role": "proxy_video", "sha256": "..."},
    {"role": "beat_sheet", "sha256": "..._or_empty"}
  ],
  "params": {sorted params object}
}))
```

- `canonical_json`：键按字母序排列，无多余空白，确保确定性序列化
- `algo_rev`：算法版本号（整数），核心算法变更时递增（代码升级后避免误命中旧缓存）
- inputs 数组按 role 字母序排列；可选 input 缺失时 sha256 = ""
- module_version 变更（如 0.1.0 → 0.2.0）自动使旧缓存失效

---

## 十、降级方案

### 10.1 降级决策表

| 输入状态 | 行为 | error.tier | exit code | needs_review |
|---------|------|-----------|-----------|-------------|
| beat_sheet 缺失（manifest 无此 role） | 所有 segments 归入单一章节 "Full Commentary"，emotion_arc="neutral" | — | 0 | true |
| beat_sheet.json 解析失败（JSON 损坏） | 同上，视为缺失，记录 warning | — | 0 | true |
| beat_sheet 存在但结构损坏（缺少 chapters 字段） | 同上，视为缺失，记录 warning | — | 0 | true |
| beat_sheet.chapters 为空数组 | 同上，视为缺失，记录 warning | — | 0 | true |
| sequence_id_range 指向不存在的 sequence | 该章节使用 proxy_video 连续切分，记录 warning | — | 0 | true |
| scene_index sequences 为空 | 使用 proxy_video 作为单一连续素材，按 segment 边界切分 | — | 0 | true |
| scene_index shots 为空（sequences 有但 shots 无） | 使用 sequence 的 start_sec/end_sec 作为虚拟 shot 边界 | — | 0 | true |
| voiceover_timestamps 仅有段落级（无 sentences） | 每 segment 视为单一块，不做段内切点 | — | 0 | true |
| voiceover_timestamps 部分 segment 缺少 duration_sec | 从 sentences 末尾时间推算；若 sentences 也缺失 → exit 30 | unrecoverable | 30 | — |
| script_segments 部分 segment 缺少 emotion_label | 该 segment 使用 "neutral" 作为默认值，记录 warning | — | 0 | true |
| proxy 总时长 < narration 总时长 | 循环复用 proxy（公式见十三点五节边界条件 #3），记录 warning | — | 0 | true |
| 总时长偏差 > ±30% | 记录 warning，不自动修正 | — | 0 | true |
| 总时长偏差 > ±50% | 记录 warning + error envelope | degradable | 20 | true |
| 节奏调整后 video/narration 时长不匹配 > 50% | 记录 warning，强制对齐到 narration 时长 | — | 0 | true |
| ffprobe 超时（瞬时系统错误） | 可重试 | retryable | 10 | — |
| 临时文件 IO 失败 | 可重试 | retryable | 10 | — |

### 10.2 降级行为详述

| 触发条件 | 降级行为 |
|---------|---------|
| beat_sheet 缺失 | 所有 segments 归入单一章节 "Full Commentary"，emotion_arc="neutral"，needs_review=true |
| beat_sheet.json 解析失败 | 同上，视为缺失 |
| scene_index sequences 为空 | 使用 proxy_video 作为单一连续素材，按 segment 边界切分，needs_review=true |
| 章节的 sequence_id_range 在 scene_index 中无匹配 | 该章节使用 proxy_video 连续切分 |
| scene_index shots 为空（sequences 有但 shots 无） | 使用 sequence 的 start_sec/end_sec 作为虚拟 shot 边界 |
| voiceover_timestamps 仅有段落级（无 sentences） | 每 segment 视为单一块，不做段内切点 |
| 总时长偏差 > ±30% | 记录 warning，needs_review=true，不自动修正 |
| 节奏调整后 video/narration 时长不匹配 > 50% | 记录 warning，强制对齐到 narration 时长 |

---

## 十一、模块内部结构

```
modules/11-editing-rhythm/
├── run.py              # CLI 入口（9 步执行流程）
├── __init__.py
├── lib/
│   ├── __init__.py
│   ├── mapper.py       # segment-to-chapter 映射 + 镜头选取
│   ├── layout.py       # 时间线布局计算（narration + video 轨道）
│   ├── rhythm.py       # 情绪节奏调整（emotion_arc → shot_duration_factor）
│   ├── transitions.py  # 转场类型分配规则
│   └── validator.py    # EDL 校验（重叠/间隙/覆盖率/时长偏差）
├── module.yaml
└── tests/
    ├── test_mapper.py
    ├── test_layout.py
    ├── test_rhythm.py
    └── test_validator.py
```

### module.yaml

```yaml
name: 11-editing-rhythm
version: 0.1.0
stage: P3
type: cli
description: 剪辑节奏编排（确定性时间线组装 + 基础节奏调整 + 固定转场规则）
runtime: local
dependencies:
  external:
    - ffprobe
  python: []
inputs:
  - role: voiceover_timestamps
  - role: script_segments
  - role: scene_index
  - role: proxy_video
  - role: beat_sheet
    optional: true
outputs:
  - role: edl_timeline
  - role: rhythm_report
```

---

## 十二、Schema 文件关系

| Schema | 路径 | 用途 |
|--------|------|------|
| `contracts/edl-timeline.schema.json` | 业务契约 | 校验完整 edl-timeline.json 产物 |

> v0.1 仅一个输出 schema。rhythm-report.json 无独立契约（内部产物）。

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

## 十三点五、边界条件行为表

| # | 场景 | 期望行为 | exit code | needs_review |
|---|------|---------|-----------|-------------|
| 1 | 空章节（beat_sheet 中某 chapter 的 target_words=0） | 跳过该章节，不生成 clips，记录 warning | 0 | true |
| 2 | 单 segment（voiceover_timestamps 仅 1 个 segment） | 正常处理，生成单章节单 segment 的 EDL | 0 | false |
| 3 | proxy 时长 < narration 总时长 | 循环复用 proxy（见下方公式），记录 warning | 0 | true |

**proxy 循环复用公式**（边界条件 #3 详述）：

当 `proxy_duration_sec < narration_total_duration_sec` 时，video 轨的 `in_point` / `out_point` 按模运算循环：
- `effective_in = desired_in_point % proxy_duration_sec`
- `effective_out = effective_in + shot_duration`
- 若 `effective_out > proxy_duration_sec`（跨周期边界）：将该 shot 拆为两个 clip：
  - clip_A: `in_point = effective_in`, `out_point = proxy_duration_sec`
  - clip_B: `in_point = 0.0`, `out_point = effective_out - proxy_duration_sec`
  - clip_A 与 clip_B 之间使用 `cut` 转场（不允许跨周期 dissolve）
- 循环复用标记：`provenance.proxy_looped = true`，`provenance.loop_count = ceil(narration_total / proxy_duration)`
| 4 | chapter pause（default_pause_sec > 0）与 "no gaps > 2s" 规则 | chapter pause 插入为显式黑场 clip（clip_ref="black", volume_db=-100），不计入 gap 检测 | 0 | false |
| 5 | 所有 segments 的 emotion_label 相同 | 正常处理，节奏变化率=0，记录 info（非 warning） | 0 | false |
| 6 | beat_sheet chapters 数量 > segments 数量 | 多余章节无 segment 分配，生成空章节（shot_count=0），记录 warning | 0 | true |
| 7 | 单个 segment 时长极短（< 1.0s） | 生成 1 个 video clip，时长 = segment 时长（豁免 min_shot_duration_sec），记录 warning | 0 | true |
| 8 | ffprobe 返回 proxy 时长 = 0 | exit 30 EDIT_PROXY_NOT_FOUND（视为无效素材） | 30 | — |

---

## 十四、测试策略

### 单元测试

| 测试 | 覆盖 |
|------|------|
| `test_mapper.py` | segment-to-chapter 映射（有/无 beat_sheet）、镜头选取（scene_index 有 shots / 无 shots / proxy fallback）、边界情况（单 segment、单 chapter） |
| `test_layout.py` | narration 轨道生成、video 轨道生成、cut_offset_sec 应用、句子级切点插入、segment 边界裁剪 |
| `test_rhythm.py` | 6 种 emotion_arc 的 factor 应用、min/max shot duration 裁剪、video/narration 对齐、拉伸/压缩 warning |
| `test_validator.py` | 重叠检测+修正、间隙检测、覆盖率计算、时长偏差计算、过短 clip 合并、过长 clip 切分、timeline 排序 |

### 集成测试

| 测试 | 覆盖 |
|------|------|
| 黄金路径 | 完整输入 → edl-timeline.json + rhythm-report.json + result.json 全验证 |
| beat_sheet 缺失 | 降级为单章节 + needs_review=true |
| scene_index 无 shots | proxy 连续切分 + needs_review=true |
| `--resume` 跳过已完成 | inputs_hash 匹配 → 跳过 |
| `--force` 清理重跑 | 删除产物 → 重新生成 |
| jobctl merge-result → validate | 集成校验 |

---

## 十五、接口关系

### 上游

| 来源 | 角色 | 用途 |
|------|------|------|
| `12-tts-voiceover` | voiceover_timestamps | 句级时间戳（时间线基准锚点） |
| `08-scriptwriting` | script_segments | 段落文本 + emotion_label + visual_intent |
| `06-beat-structure` | beat_sheet | 章节结构 + emotion_arc + sequence_id_range（可选） |
| `03-note-taking` | scene_index | sequences + shots（镜头素材来源） |
| `00-media-ingest` | proxy_video | 代理视频（素材引用 + 时长参考） |

### 下游

| 消费 | 角色 | 用途 |
|------|------|------|
| ⑰ 渲染交付 | edl_timeline | EDL 时间线 → FFmpeg 渲染指令 |

---

## 十六、Oracle 审核开放问题决策记录

> 以下问题由 Oracle v0.1 审核提出，v0.2 中给出决策。

| # | 问题 | 决策 | 理由 |
|---|------|------|------|
| Q1 | `clip_ref` 规范是"资产 ID"还是"文件路径"？ | **文件路径**（manifest 中对应 input role 的 `path` 字段，相对于项目根目录） | 与 ⑰ render 消费方式一致，render 直接用路径调用 FFmpeg；资产 ID 需额外映射层，v0.1 不引入。**TODO v1.0**: 考虑改为"相对 run 根目录"或 artifact URI 以提升可移植性 |
| Q2 | 转场时间模型：真实重叠还是伪转场？ | **伪转场标记**（dissolve/fade 仅写入 EDL transition；不在本模块做 timeline 重叠或位移） | 与 Fix I 一致：编排阶段保持时轴稳定；素材不足时 dissolve 降级为 cut，实际视觉效果由渲染侧决定 |
| Q3 | `duration deviation` 硬失败阈值？ | **> 30% warning + needs_review；> 50% exit 20** | 30% 是合理容差（节奏调整 + 转场扣减），50% 说明时间线严重偏离，需要人工干预 |
| Q4 | beat_sheet 可选但损坏时是否降级？ | **是**，降级为单章节继续，标记 needs_review=true | beat_sheet 本身是可选输入，损坏不应阻塞整条流水线 |
| Q5 | proxy 总时长 < narration 时的策略？ | **循环复用 proxy**（模运算公式见十三点五节边界条件 #3），记录 warning + needs_review=true | 冻结最后帧视觉效果差；exit 20 过于激进；循环复用至少保证有画面，人工审核后可替换 |

---

## 十七、v0.1 限制与后续完善点

以下功能在 v0.1 中**不实现**，标记为后续完善：

| 功能 | 目标版本 | 说明 |
|------|---------|------|
| ⑨ 镜头规划表集成 | v1.0 | 精确镜头匹配 + 置信度排序，替代 scene_index 直接选取 |
| ⑦ 情绪曲线集成 | v1.0 | 逐帧情绪强度 → 精细节奏控制，替代 emotion_arc 粗粒度调整 |
| 多轨道支持 | v1.0 | bgm + sfx 轨道，含 ducking 和混音参数 |
| 高级转场 | v1.0 | 匹配剪辑（match cut）、动作剪辑（action cut）、J-cut / L-cut |
| 语义切点对齐 | v1.0 | 基于内容理解的"观众理解时刻"精确对齐，替代固定 offset |
| 内容类型豁免 | v1.5 | 信息密集型镜头豁免节奏压缩规则 |
| 节奏偏差度量 | v1.5 | pace_deviation_pct 写入 QC Report |
| 条件分支 EDL | v2.0 | EDL 支持条件指令（如"配音超时则延长最后镜头"） |
| 帧级视觉相似度 | v2.0 | 支持匹配剪辑的自动识别 |

---

## 附录 十八: Sintel 出片修复记录

### Fix D: 布局预处理补齐与裁边
**问题背景**: Sintel 实际出片中，视频轨在段落边界出现空洞、跨段越界和超长镜头，后续节奏调整容易连锁失稳。
**修复方案**: 在节奏调整前新增三段预处理流水线，先补洞、再按旁白边界裁剪、再切分超长镜头。
**影响文件**: `lib/layout.py` - `fill_video_gaps()`、`clamp_clips_to_narration()`、`split_long_clips()`
**行为变更**:
- 之前: video clip 直接进入 rhythm，可能保留时间空洞, 之后: 先扩展前片段或补前导片段填平 gap
- 之前: clip 可跨 narration segment 边界, 之后: clip 时间窗被钳制到所属 narration 锚点区间
- 之前: 超长 clip 由后续环节被动兜底, 之后: 进入 rhythm 前按上限等分切片

### Fix G: 节奏调整后段落回锚
**问题背景**: Sintel 中对片段做节奏重分配后，部分段落首镜头偏离原旁白起点，产生累计漂移。
**修复方案**: 建立 `narration_offset_map` 记录段落锚点，节奏重排后调用 `_anchor_segment_to_narration` 执行整体平移回锚。
**影响文件**: `lib/rhythm.py` - `apply_rhythm_adjustments()`、`_anchor_segment_to_narration()`
**行为变更**:
- 之前: 仅保证段内连续，不保证段首对齐 narration, 之后: 每段首 clip 强制回到 narration_start
- 之前: 多段处理后时间误差会累积, 之后: 以段为单位消除漂移累积
- 之前: 偏移问题依赖 validator 兜底, 之后: 在 rhythm 阶段主动纠偏

### Fix H: 源素材终点封顶
**问题背景**: Sintel 某些 shot 的源时长小于目标 clip 时长时，渲染链路会尝试读取 shot 边界外内容。
**修复方案**: 在 `build_video_track` 生成 clip 时，对 `source_out` 进行边界封顶，不再外推超过 shot 可用范围。
**影响文件**: `lib/layout.py` - `build_video_track()`
**行为变更**:
- 之前: 目标时长可能推动 `source_out` 越过 shot 边界, 之后: `source_out` 最大为 shot 实际可用终点
- 之前: 可能触发 FFmpeg 读取越界, 之后: 源区间读取保持在素材边界内
- 之前: 越界由下游报错暴露, 之后: 上游布局阶段即完成防护

### Fix I: dissolve 降级不再改时轴
**问题背景**: Sintel 出片中 dissolve 可用性不足时，旧逻辑会在降级同时做时间线位移，导致相邻片段位置联动变化。
**修复方案**: 移除 dissolve overlap 位移处理，仅保留可用性检查与 `dissolve -> cut` 降级。
**影响文件**: `lib/transitions.py` - `_apply_dissolve_overlap()`
**行为变更**:
- 之前: dissolve 相关处理可能改写 clip 时轴, 之后: 不再改动 `timeline_start/timeline_end`
- 之前: 转场降级可能触发连锁位移, 之后: 降级仅改 `transition` 字段
- 之前: 时间线稳定性依赖多轮修正, 之后: 转场阶段保持时间轴稳定

### Fix J: 全局 source gap 与尾段覆盖指标
**问题背景**: 仅有 `max_continuous_gap_sec` 时，能够发现同 narration anchor 内的局部跳空，但无法识别整段剧情被漏掉或结尾没真正落住的情况。
**修复方案**: 基于 EDL video 轨的 source window 合并结果，新增 `source_coverage_sec`、`source_coverage_pct`、`max_source_gap_sec`、`leading_source_gap_sec`、`trailing_source_gap_sec`、`source_end_sec`，并作为 Batch 1 验收指标输出。
**影响文件**: `lib/validator.py` - `compute_source_coverage_metrics()`；`run.py` - result metrics / EDL validation 扩展
**行为变更**:
- 之前: 只能看到局部同段 source jump, 之后: 可以看到整条 source 时间线的最大缺口
- 之前: 结尾漏段需要人工翻 EDL 才能确认, 之后: `trailing_source_gap_sec` 直接暴露尾段缺失
- 之前: 结尾完整性无法进入 gate, 之后: 下游 gate 可直接读取这些指标做阻断

---

> **使用说明**: 本规格文档定义 11-editing-rhythm 模块的 v0.1 实现范围。所有编码工作以本文档为准。
