# ③ 看片笔记（03-note-taking）— 实现规格

> 版本: 0.2 | 状态: Oracle 审核修订 | 作者: Jimi

---

## 一、模块概要

| 项 | 说明 |
|----|------|
| 模块名 | `03-note-taking` |
| 类型 | CLI 模块 |
| 阶段 | P1 |
| 职责 | 场景切点检测 → ASR 转写 → 切点合并 → 输出 Scene Index（下游唯一入口）+ Shot Index + ASR 转写 + Sequence Index |
| 入口 | `modules/03-note-taking/run.py` |

v1 实现阶段 1、2、4，跳过阶段 3（CLIP 嵌入）和阶段 5（LLM 叙事标注）。

---

## 二、CLI 参数定义

严格遵循架构统一接口，**不添加模块专有 CLI 参数**：

```bash
python modules/03-note-taking/run.py \
  --input-manifest <path/to/input-manifest.json> \
  --output-dir <path/to/output/> \
  --run-id <run-id> \
  [--resume]    # 从上次中断处继续（跳过已完成阶段产物）
  [--force]     # 忽略已有产物强制重跑
```

### input-manifest 特有字段

```json
{
  "schema_version": "1.0",
  "module_name": "03-note-taking",
  "module_version": "0.1.0",
  "run_id": "run_20260224_001",
  "attempt": 1,
  "params": {
    "detector": "AdaptiveDetector",
    "adaptive_threshold": 3.0,
    "detector_min_scene_len": 15,
    "detector_window_width": 2,
    "detector_min_content_val": 15.0,
    "asr_model": "medium",
    "asr_language": null,
    "merge_dialogue_gap_sec": 2.0,
    "merge_time_window_sec": 2.0
  },
  "inputs": [
    {
      "role": "proxy_video",
      "path": "artifacts/00-media-ingest/proxy.mp4",
      "sha256": "abc123..."
    },
    {
      "role": "source_audio",
      "path": "artifacts/00-media-ingest/audio.wav",
      "sha256": "def456..."
    },
    {
      "role": "media_metadata",
      "path": "artifacts/00-media-ingest/metadata.json",
      "sha256": "ghi789..."
    },
    {
      "role": "subtitle",
      "path": "external/movie.srt",
      "sha256": "jkl012..."
    }
  ]
}
```

**必填 inputs**：
- `role: proxy_video` — ⓪ 输出的代理视频（H.264, 720p, 25fps, CFR）
- `role: source_audio` — ⓪ 输出的分离音频（PCM 16-bit, 44.1kHz, mono）
- `role: media_metadata` — ⓪ 输出的媒体元数据 JSON

**可选 inputs**：
- `role: subtitle` — 外部字幕文件（SRT/ASS），有则优先用于对白锚定，无则纯 ASR

**可选 params（有默认值）**：
- `detector`（默认 `AdaptiveDetector`）
- `adaptive_threshold`（默认 `3.0`，动态比率阈值，非固定像素差异）
- `detector_min_scene_len`（默认 `15`，单位：帧）
- `detector_window_width`（默认 `2`，滑动窗口宽度）
- `detector_min_content_val`（默认 `15.0`，最小内容变化值）
- `asr_model`（默认 `medium`，可选 `tiny` / `small` / `medium` / `large-v2`）
- `asr_language`（默认 `null`，null 表示自动检测）
- `merge_dialogue_gap_sec`（默认 `2.0`，同一对话段内允许的最大静默间隔）
- `merge_time_window_sec`（默认 `2.0`，无对白时相邻切点合并的时间窗口）

---

## 三、输入 / 输出 Schema 字段

### 输入角色

| 角色 | 来源模块 | 必填 | 说明 |
|------|----------|------|------|
| `proxy_video` | `00-media-ingest` | ✅ | H.264, 720p, 25fps, CFR |
| `source_audio` | `00-media-ingest` | ✅ | PCM 16-bit, 44.1kHz, mono |
| `media_metadata` | `00-media-ingest` | ✅ | 含 proxy.fps, proxy.duration_sec |
| `subtitle` | 外部提供 | ❌ | SRT/ASS，有则优先用于对白锚定 |

### 输出产物（写入 output-dir）

| 角色 | 文件名 | 格式 | 说明 |
|------|--------|------|------|
| `scene_index` | `scene_index.json` | JSON | **下游唯一入口**：聚合 shot/sequence/asr 的完整索引 |
| `shot_index` | `shot_index.json` | JSON | 原始切点列表 + 关键帧路径 |
| `asr_transcript` | `asr_transcript.json` | JSON | 带时间戳的 ASR 转写结果 |
| `sequence_index` | `sequence_index.json` | JSON | 合并后的序列列表 |
| `keyframes` | `keyframes/shot_XXXX.jpg` | JPEG | 每个 shot 的关键帧图像 |

> `scene_index` 是下游模块（⑤叙事视角、⑥节拍结构、⑪剪辑节奏）的**唯一消费入口**。下游不直接读取 shot_index / asr_transcript / sequence_index，而是通过 scene_index 获取所有需要的信息。

> `result.json` 始终写入 output-dir，是模块输出的核心信封，必须通过 `module-result.schema.json` 校验。

### shot_index.json 结构

```json
{
  "version": "0.1",
  "source_hash": "sha256:abc123...",
  "params_hash": "sha256:def456...",
  "proxy_fps": 25.0,
  "proxy_duration_sec": 5400.0,
  "detector": "AdaptiveDetector",
  "detector_params": {
    "adaptive_threshold": 3.0,
    "min_scene_len": 15,
    "window_width": 2,
    "min_content_val": 15.0
  },
  "shots": [
    {
      "id": "shot_0001",
      "start_sec": 0.0,
      "end_sec": 3.24,
      "start_frame": 0,
      "end_frame": 81,
      "duration_sec": 3.24,
      "keyframe_path": "keyframes/shot_0001.jpg",
      "keyframe_status": "ok"
    },
    {
      "id": "shot_0002",
      "start_sec": 3.24,
      "end_sec": 8.76,
      "start_frame": 81,
      "end_frame": 219,
      "duration_sec": 5.52,
      "keyframe_path": "keyframes/shot_0002.jpg",
      "keyframe_status": "ok"
    }
  ]
}
```

`keyframe_status` 枚举值：
- `ok` — 关键帧正常提取
- `fallback_first_frame` — 中间帧提取失败，回退到首帧
- `missing` — 关键帧提取失败，文件不存在（门控会拦截）

> **v2 扩展**：每个 shot 增加 `clip_embedding`（float32 数组）和 `clip_embedding_dim`（int）字段，用于视觉相似度计算（需 open_clip_torch + MobileCLIP-S0）。

### asr_transcript.json 结构

```json
{
  "version": "0.1",
  "source_hash": "sha256:abc123...",
  "model": "medium",
  "language": "en",
  "segments": [
    {
      "start_sec": 12.4,
      "end_sec": 15.8,
      "text": "We need to get out of here before they find us.",
      "confidence": 0.94,
      "words": [
        { "word": "We", "start": 12.4, "end": 12.6, "confidence": 0.98 },
        { "word": "need", "start": 12.6, "end": 12.9, "confidence": 0.97 }
      ]
    },
    {
      "start_sec": 16.2,
      "end_sec": 18.5,
      "text": "I know a way out through the back.",
      "confidence": 0.91,
      "words": [
        { "word": "I", "start": 16.2, "end": 16.3, "confidence": 0.99 }
      ]
    }
  ]
}
```

> 若使用外部字幕（`role: subtitle`）替代 ASR，`model` 字段值为 `"subtitle_import"`，`words` 数组为空列表。

### sequence_index.json 结构

```json
{
  "version": "0.1",
  "source_hash": "sha256:abc123...",
  "params_hash": "sha256:def456...",
  "proxy_fps": 25.0,
  "total_sequences": 350,
  "sequences": [
    {
      "id": "seq_001",
      "start_sec": 0.0,
      "end_sec": 45.6,
      "duration_sec": 45.6,
      "shot_ids": ["shot_0001", "shot_0002", "shot_0003"],
      "shot_count": 3,
      "dialogue_summary": "Two men discuss the heist plan in a dimly lit bar.",
      "has_dialogue": true,
      "merge_reason": "dialogue_anchor",
      "merge_confidence": 0.92
    },
    {
      "id": "seq_002",
      "start_sec": 45.6,
      "end_sec": 47.2,
      "duration_sec": 1.6,
      "shot_ids": ["shot_0004"],
      "shot_count": 1,
      "dialogue_summary": "",
      "has_dialogue": false,
      "merge_reason": "no_merge",
      "merge_confidence": 1.0
    },
    {
      "id": "seq_003",
      "start_sec": 47.2,
      "end_sec": 48.9,
      "duration_sec": 1.7,
      "shot_ids": ["shot_0005", "shot_0006"],
      "shot_count": 2,
      "dialogue_summary": "",
      "has_dialogue": false,
      "merge_reason": "time_window",
      "merge_confidence": 0.75
    }
  ]
}
```

`merge_reason` 枚举值：
- `dialogue_anchor` — 对白锚定合并
- `time_window` — 时间窗口兜底合并
- `no_merge` — 单 shot 未合并

> **v2 扩展**：每个 sequence 增加 `primary_label`、`secondary_labels`、`label_confidence`、`emotion_tags`、`characters`、`clip_embedding`、`needs_review` 字段，由阶段 5 LLM 叙事标注填充。

### scene_index.json 结构（下游唯一入口）

`scene_index.json` 聚合 shot_index + asr_transcript + sequence_index 的核心信息，作为下游模块的**唯一消费入口**。下游不直接读取其他三个产物文件。

```json
{
  "version": "0.1",
  "module_version": "0.1.0",
  "source_hash": "sha256:abc123...",
  "proxy_fps": 25.0,
  "proxy_duration_sec": 5400.0,
  "subtitle_source": "asr",
  "asr_model": "medium",
  "asr_language_detected": "en",
  "summary": {
    "shot_count": 412,
    "sequence_count": 350,
    "asr_segment_count": 1240,
    "asr_coverage_ratio": 0.87
  },
  "sequences": [
    {
      "id": "seq_001",
      "start_sec": 0.0,
      "end_sec": 45.6,
      "duration_sec": 45.6,
      "has_dialogue": true,
      "dialogue_summary": "Two men discuss the heist plan in a dimly lit bar.",
      "merge_reason": "dialogue_anchor",
      "merge_confidence": 0.92,
      "shots": [
        {
          "id": "shot_0001",
          "start_sec": 0.0,
          "end_sec": 3.24,
          "duration_sec": 3.24,
          "keyframe_path": "keyframes/shot_0001.jpg",
          "keyframe_status": "ok"
        },
        {
          "id": "shot_0002",
          "start_sec": 3.24,
          "end_sec": 8.76,
          "duration_sec": 5.52,
          "keyframe_path": "keyframes/shot_0002.jpg",
          "keyframe_status": "ok"
        }
      ],
      "dialogue_segments": [
        {
          "start_sec": 1.2,
          "end_sec": 4.8,
          "text": "We need to get out of here before they find us.",
          "confidence": 0.94
        }
      ]
    }
  ]
}
```

`subtitle_source` 枚举值：
- `asr` — faster-whisper 转写
- `subtitle_import` — 外部字幕导入
- `none` — 无对白源（纯音乐/无声片段）

> **设计意图**：下游模块只需读取 `scene_index.json` 即可获得完整的时间线、对白、切点信息，无需理解 shot_index / asr_transcript / sequence_index 的内部结构。这降低了模块间耦合，也简化了下游的输入契约。

```json
{
  "schema_version": "1.0",
  "ok": true,
  "module_name": "03-note-taking",
  "module_version": "0.1.0",
  "run_id": "run_20260224_001",
  "attempt": 1,
  "inputs_hash": "sha256:abc123...",
  "outputs": [
    { "role": "scene_index",    "path": "scene_index.json",    "sha256": "..." },
    { "role": "shot_index",     "path": "shot_index.json",     "sha256": "..." },
    { "role": "asr_transcript", "path": "asr_transcript.json", "sha256": "..." },
    { "role": "sequence_index", "path": "sequence_index.json", "sha256": "..." }
  ],
  "metrics": {
    "proxy_duration_sec": 5400.0,
    "degraded": false,
    "shot_count": 412,
    "asr_segment_count": 1240,
    "asr_coverage_ratio": 0.87,
    "subtitle_source": "asr",
    "asr_model": "medium",
    "asr_language_detected": "en",
    "subtitle_used": false,
    "sequence_count": 350,
    "merge_dialogue_count": 280,
    "merge_time_window_count": 45,
    "no_merge_count": 25,
    "stage1_time_sec": 45.2,
    "stage2_time_sec": 320.5,
    "stage4_time_sec": 8.3
  },
  "provenance": {
    "tool_versions": {
      "scenedetect": "0.6.x",
      "faster_whisper": "1.0.x"
    },
    "contracts_version": "1.0",
    "hostname": "mac-m1"
  },
  "error": null,
  "processing_time_sec": 374.0
}
```

### result.json 失败示例（exit 30，unrecoverable）

```json
{
  "schema_version": "1.0",
  "ok": false,
  "module_name": "03-note-taking",
  "module_version": "0.1.0",
  "run_id": "run_20260224_001",
  "attempt": 1,
  "inputs_hash": "sha256:abc123...",
  "outputs": [],
  "metrics": {
    "proxy_duration_sec": 5400.0,
    "degraded": false,
    "shot_count": 3,
    "stage1_time_sec": 12.1
  },
  "provenance": {
    "tool_versions": {
      "scenedetect": "0.6.x",
      "faster_whisper": "1.0.x"
    },
    "contracts_version": "1.0",
    "hostname": "mac-m1"
  },
  "error": {
    "code": "NOTE_SHOT_QC_FAILED",
    "tier": "unrecoverable",
    "message": "Shot count 3 below minimum 180 (duration 90.0 min * 2)",
    "details": {
      "shot_count": 3,
      "shot_count_min": 180,
      "proxy_duration_sec": 5400.0
    }
  },
  "processing_time_sec": 12.1
}
```

### result.json 降级示例（exit 20，degraded）

```json
{
  "schema_version": "1.0",
  "ok": true,
  "module_name": "03-note-taking",
  "module_version": "0.1.0",
  "run_id": "run_20260224_001",
  "attempt": 1,
  "inputs_hash": "sha256:abc123...",
  "outputs": [
    { "role": "scene_index",    "path": "scene_index.json",    "sha256": "..." },
    { "role": "shot_index",     "path": "shot_index.json",     "sha256": "..." },
    { "role": "asr_transcript", "path": "asr_transcript.json", "sha256": "..." },
    { "role": "sequence_index", "path": "sequence_index.json", "sha256": "..." }
  ],
  "metrics": {
    "proxy_duration_sec": 5400.0,
    "degraded": true,
    "shot_count": 412,
    "asr_segment_count": 980,
    "asr_coverage_ratio": 0.72,
    "subtitle_source": "subtitle_import",
    "asr_model": "medium",
    "asr_language_detected": "en",
    "subtitle_used": true,
    "sequence_count": 340,
    "merge_dialogue_count": 270,
    "merge_time_window_count": 40,
    "no_merge_count": 30,
    "stage1_time_sec": 45.2,
    "stage2_time_sec": 5.1,
    "stage4_time_sec": 7.8
  },
  "provenance": {
    "tool_versions": {
      "scenedetect": "0.6.x",
      "faster_whisper": "1.0.x"
    },
    "contracts_version": "1.0",
    "hostname": "mac-m1"
  },
  "error": {
    "code": "NOTE_ASR_DEGRADED",
    "tier": "degradable",
    "message": "ASR transcription failed, fell back to subtitle import",
    "details": {
      "original_error": "CUDA out of memory",
      "fallback": "subtitle_import"
    }
  },
  "processing_time_sec": 58.1
}
```

---

## 四、文件落盘位置

```
runs/<run-id>/
├── artifacts/
│   └── 03-note-taking/              # = output-dir
│       ├── result.json              # 模块结果信封（核心，必须通过 schema 校验）
│       ├── scene_index.json         # 下游唯一入口：聚合索引
│       ├── shot_index.json          # 阶段 1 产物：原始切点列表
│       ├── asr_transcript.json      # 阶段 2 产物：ASR 转写结果
│       ├── sequence_index.json      # 阶段 4 产物：合并序列列表
│       ├── keyframes/               # 阶段 1 产物：关键帧图像
│       │   ├── shot_0001.jpg
│       │   ├── shot_0002.jpg
│       │   └── ...
│       ├── .stage1.done             # 阶段 1 完成标记（resume 用）
│       ├── .stage2.done             # 阶段 2 完成标记（resume 用）
│       └── .stage4.done             # 阶段 4 完成标记（resume 用）
└── logs/
    └── 03-note-taking/
        └── run.log                  # 模块运行日志（含各阶段子进程输出）
```

- result.json 中 outputs[].path 为**相对于 output-dir 的路径**
- 关键帧图像路径在 shot_index.json 中也使用相对路径（`keyframes/shot_XXXX.jpg`）
- `.stageN.done` 标记文件内容为该阶段产物的 sha256，用于 resume 时完整性验证

---

## 五、执行流程（步骤化）

模块主进程负责编排，每个阶段在**独立子进程**中运行（见本节末尾子进程隔离说明）。

```
Step 1: 校验 input-manifest
  - schema 校验（validate_manifest）
  - 检查必填 inputs 角色：proxy_video、source_audio、media_metadata
  - 检查各 inputs[].path 文件存在性（支持 run-relative 和 absolute，通过 _resolve_input_path）
  - 读取 media_metadata.json，提取 proxy.fps、proxy.duration_sec

Step 2: 阶段级缓存检查
  - 计算 source_hash = sha256(proxy_video_sha256 + source_audio_sha256 + subtitle_sha256_or_empty + module_version)
  - 计算 stage1_params_hash = sha256(detector + adaptive_threshold + min_scene_len + window_width + min_content_val)
  - 计算 stage2_params_hash = sha256(asr_model + asr_language)
  - 计算 stage4_params_hash = sha256(merge_dialogue_gap_sec + merge_time_window_sec)
  - 若 shot_index.json 存在且内部 source_hash/params_hash 匹配 → 跳过阶段 1
  - 若 asr_transcript.json 存在且内部 source_hash/model 匹配 → 跳过阶段 2
  - 若 sequence_index.json 存在且内部 source_hash/params_hash 匹配 → 跳过阶段 4

Step 3: 阶段 1 — 场景切点检测（子进程 stage1_worker.py）
  - 输入：proxy.mp4
  - 工具：PySceneDetect AdaptiveDetector(adaptive_threshold=3.0, min_scene_len=15, window_width=2, min_content_val=15.0)
  - 操作：检测切点 → 提取关键帧（每 shot 取中间帧，Pillow 保存 JPEG）
  - 输出：shot_index.json + keyframes/
  - 完成后写 .stage1.done

Step 4: 阶段 2 — ASR 转写（子进程 stage2_worker.py）
  - 若存在 subtitle 输入 → 解析 SRT/ASS → 直接生成 asr_transcript.json（model="subtitle_import"）
  - 否则：加载 faster-whisper 模型 → 转写 audio.wav（word_timestamps=True）→ 写入 asr_transcript.json
  - 完成后写 .stage2.done

Step 5: 阶段 4 — 切点合并（子进程 stage4_worker.py）
  - 输入：shot_index.json + asr_transcript.json
  - 执行切点合并算法（见本节末尾）
  - 输出：sequence_index.json
  - 完成后写 .stage4.done

Step 6: 校验产出
  - shot_index.json 可解析，shots 数量在合理范围（见第八节门控）
  - asr_transcript.json 可解析，计算 asr_coverage_ratio
  - sequence_index.json 可解析，sequence_count <= shot_count

Step 7: 生成 scene_index.json（主进程）
  - 读取 shot_index.json + asr_transcript.json + sequence_index.json
  - 聚合为 scene_index.json（结构见第三节）
  - 确定 subtitle_source 枚举值（asr / subtitle_import / none）

Step 8: 计算所有产物 sha256（含 scene_index.json）

Step 9: 写入 result.json（通过 core.result.write_result 原子写入 + schema 校验）
```

### 子进程隔离方案

每个阶段通过 `subprocess.run()` 启动独立 Python 子进程，主进程仅负责编排和结果收集：

```
主进程 run.py
  ├── subprocess: stage1_worker.py  (PySceneDetect，完成后进程退出，OS 回收内存)
  ├── subprocess: stage2_worker.py  (faster-whisper，完成后进程退出，OS 回收内存)
  └── subprocess: stage4_worker.py  (纯 Python 合并逻辑，无大模型)
```

- 子进程通过 CLI 参数接收输入/输出路径，通过退出码（0 / 10 / 30）向主进程报告状态
- 主进程等待子进程退出后再启动下一阶段，**严格串行**，避免 M1 Pro 16GB 内存同时加载多个大模型
- 子进程退出后 OS 自动回收 PyTorch/MPS 内存，规避 PyTorch issue #154329 的 MPS 内存泄漏问题

**超时与清理**：
- 每个子进程通过 `subprocess.run(timeout=N)` 设置超时上限：
  - stage1（场景检测）：`timeout = max(proxy_duration_sec * 2, 300)`（至少 5 分钟）
  - stage2（ASR 转写）：`timeout = max(proxy_duration_sec * 10, 600)`（至少 10 分钟，ASR 最慢）
  - stage4（切点合并）：`timeout = 120`（纯 CPU 计算，2 分钟足够）
- 超时触发 `subprocess.TimeoutExpired` → 主进程执行清理：
  1. `process.kill()` 强制终止子进程
  2. 删除该阶段的不完整产物文件（避免下次 resume 误命中损坏文件）
  3. 不删除 `.stageN.done` 标记（因为超时意味着该标记尚未写入）
  4. 写入 result.json（`ok=false`, `error.code="NOTE_STAGE_TIMEOUT"`, `error.tier="retryable"`）
  5. exit 10（retryable）

### 切点合并算法（阶段 4）

输入：shot 列表 + ASR segment 列表（或字幕 segment 列表）

```
1. 构建对话块列表
   - 将 asr_transcript.segments 按 start_sec 排序
   - 合并间隔 < merge_dialogue_gap_sec 的相邻 segment，形成"对话块"
   - 每个对话块记录 [start_sec, end_sec, text_concat, avg_confidence]

2. 对白锚定（Primary）
   - 遍历 shot 列表，为每个 shot 查找时间重叠的对话块
     重叠条件：shot.start_sec < dialogue.end_sec AND shot.end_sec > dialogue.start_sec
   - 将与同一对话块重叠的连续 shot 合并为一个 sequence
     merge_reason = "dialogue_anchor"
     merge_confidence = 对话块的 avg_confidence
     dialogue_summary = 对话块的 text_concat
     has_dialogue = true

3. 时间窗口兜底（Fallback）
   - 对未被对白锚定的 shot，检查与前一个未合并 shot 的间距
   - 若 shot[i].start_sec - shot[i-1].end_sec < merge_time_window_sec → 合并
     merge_reason = "time_window"
     merge_confidence = 0.75（固定值）
     has_dialogue = false

4. 剩余未合并 shot
   - 每个 shot 单独成为一个 sequence
     merge_reason = "no_merge"
     merge_confidence = 1.0
     has_dialogue = false

5. 输出 sequence 列表，按 start_sec 排序，重新编号 seq_001, seq_002, ...
```

> **v2 扩展**：步骤 2 之后增加视觉相似度信号（需 CLIP 嵌入 + FAISS cosine 距离），步骤 3 之后增加音频连续性信号（需 librosa 频谱连续性），两者作为合并置信度的加权输入。

---

## 六、幂等 / 重跑策略

| 场景 | 行为 |
|------|------|
| 首次运行 | 正常执行全部阶段 |
| `--resume` | 检查各阶段 `.stageN.done` 标记 + 产物 JSON 可解析 → 存在则跳过对应阶段 |
| `--force` | 删除 output-dir 下所有产物和 `.stageN.done` 标记，重新执行全部阶段 |
| `source_hash` + `params_hash` 匹配 | 阶段级缓存命中，跳过该阶段（即使无 `--resume` 标志） |
| `attempt > 1` | 产物覆盖写入同一目录（v1 简化） |

**缓存命中条件**（每阶段独立判断）：
- 阶段 1：`shot_index.json` 存在 + 文件内 `source_hash` 和 `params_hash` 与当前计算值匹配
- 阶段 2：`asr_transcript.json` 存在 + 文件内 `source_hash` 和 `model` 与当前参数匹配
- 阶段 4：`sequence_index.json` 存在 + 文件内 `source_hash` 和 `params_hash` 与当前计算值匹配

**`source_hash` 计算**：
```
source_hash = sha256(
    inputs["proxy_video"].sha256
  + inputs["source_audio"].sha256
  + inputs["subtitle"].sha256 or ""   # 无字幕时为空串
  + module_version                     # "0.1.0"
)
```

> 纳入 `subtitle.sha256` 确保字幕变更时缓存失效；纳入 `module_version` 确保模块升级后重新计算。

**幂等保证**：同一输入 + 同一参数 + 同一模块版本 → 同一产出。PySceneDetect 和 faster-whisper 在相同输入下输出确定，天然幂等。

---

## 七、失败分类与返回码

### Exit Code ↔ Tier ↔ ok 真值表

| 退出码 | error.tier | result.ok | 编排器行为 | 说明 |
|--------|------------|-----------|-----------|------|
| 0 | — | `true` | 继续 | 成功 |
| 10 | `retryable` | `false` | 按策略重试（最多 N 次） | 可重试错误 |
| 20 | `degradable` | `true` | 降级继续，标记 `metrics.degraded=true` | 降级完成 |
| 30 | `unrecoverable` | `false` | 终止，报告用户 | 不可恢复 |

> 退出码与 `error.tier` 必须一致，`jobctl merge-result` 在合并时校验。
> exit 20 时 `ok=true`，因为产出可用（只是质量降级）；`metrics.degraded=true` 供门禁读取。

### 错误场景明细

| 错误场景 | error.code | error.tier | 退出码 | 处理 |
|----------|------------|------------|--------|------|
| 必填输入文件不存在 | `NOTE_INPUT_NOT_FOUND` | unrecoverable | 30 | 终止 |
| input-manifest schema 校验失败 | `NOTE_INVALID_MANIFEST` | unrecoverable | 30 | 终止 |
| media_metadata.json 解析失败 | `NOTE_METADATA_CORRUPT` | unrecoverable | 30 | 终止 |
| PySceneDetect 子进程崩溃 | `NOTE_SCENE_DETECT_FAILED` | retryable | 10 | 重试 |
| faster-whisper 模型加载失败 | `NOTE_ASR_MODEL_LOAD_FAILED` | retryable | 10 | 重试（可能内存不足） |
| faster-whisper 转写中途失败 | `NOTE_ASR_PARTIAL_FAILED` | retryable | 10 | 若有字幕则降级 exit 20；否则 exit 10 |
| 切点数量 QC 失败 | `NOTE_SHOT_QC_FAILED` | unrecoverable | 30 | 终止，提示检查视频文件 |
| ASR 覆盖率 ≥1% 但低于阈值且无字幕 | `NOTE_ASR_DEGRADED` | degradable | 20 | 降级继续，metrics.degraded=true |
| ASR 覆盖率 <1% 且无字幕 | `NOTE_ASR_COVERAGE_LOW` | unrecoverable | 30 | 终止，输入可能无效 |
| **降级场景** | | | **退出码 20** | |
| ASR 部分失败但字幕兜底成功 | `NOTE_ASR_DEGRADED` | degradable | 20 | ok=true, metrics.degraded=true, metrics.subtitle_used=true |

退出码约定（遵循架构 §5.4）：
- `0`：成功
- `10`：可重试错误（模型加载失败、内存不足）
- `20`：降级完成（ASR 失败但字幕兜底，ok=true + metrics.degraded=true）
- `30`：不可恢复错误（输入缺失、schema 校验失败、QC 失败）

---

## 八、门控与验收

| 检查项 | 阈值 | 失败处理 |
|--------|------|----------|
| `shot_count` ≥ 最小值 | `duration_min * 2`（每分钟至少 2 个 shot） | exit 30，`NOTE_SHOT_QC_FAILED` |
| `shot_count` ≤ 最大值 | `duration_min * 120`（每分钟至多 120 个 shot） | exit 30，`NOTE_SHOT_QC_FAILED` |
| 所有关键帧文件存在 | 100%（shot_index 中每条 keyframe_path 对应文件存在） | exit 30，`NOTE_KEYFRAME_MISSING` |
| `asr_coverage_ratio` ≥ 阈值 | `0.3`（至少 30% 时长有对白转写） | 若有字幕则降级 exit 20；否则 exit 30，`NOTE_ASR_COVERAGE_LOW` |
| `sequence_count` ≤ `shot_count` | 严格成立 | exit 30，合并逻辑错误 |
| `scene_index.json` 可解析 | JSON schema 通过 | exit 30 |
| `sequence_index.json` 可解析 | JSON schema 通过 | exit 30 |
| `shot_index.json` 可解析 | JSON schema 通过 | exit 30 |
| `asr_transcript.json` 可解析 | JSON schema 通过 | exit 30 |

其中 `duration_min = proxy_duration_sec / 60`。

### 切点密度公式

```
duration_min = proxy_duration_sec / 60
shot_count_min = duration_min * 2      # 90 分钟电影 → 至少 180 个 shot
shot_count_max = duration_min * 120    # 90 分钟电影 → 至多 10800 个 shot
```

> 阈值来源：典型电影每分钟 10-30 个 shot，2 和 120 为宽松边界，仅拦截明显异常（如全黑视频 0 shot 或噪声视频万级 shot）。

### ASR 覆盖率公式

```
asr_covered_sec = sum(seg.end_sec - seg.start_sec for seg in segments)
asr_coverage_ratio = asr_covered_sec / proxy_duration_sec
```

- 分子：所有 ASR segment 的时长总和（去重前，允许微量重叠）
- 分母：`proxy_duration_sec`（代理视频总时长，来自 media_metadata.json 的 `proxy.duration_sec`）
- 阈值：`0.3`（30%）

> 注意：`asr_coverage_ratio < 0.3` 不代表 ASR 质量差，纯动作片对白稀少属正常情况。门控失败时在 result.json 中输出 warning 并记入 metrics，由编排层决定是否继续下游。

---

## 九、依赖与环境

### v1 依赖

```
scenedetect >= 0.6    # PySceneDetect，场景切点检测
faster-whisper >= 1.0 # ASR 转写（pip install faster-whisper）
Pillow                # 关键帧图像提取与保存
numpy                 # 数值计算
```

### ASR 选型说明：faster-whisper vs whisper.cpp

| 维度 | faster-whisper | whisper.cpp |
|------|---------------|-------------|
| 语言 | Python（CTranslate2 后端） | C++（需编译绑定） |
| 安装 | `pip install faster-whisper`，零编译 | 需 cmake 编译或预编译 wheel |
| Python 集成 | 原生 Python API，直接返回 segment 对象 | 需 subprocess 或 pywhispercpp 绑定 |
| word_timestamps | ✅ 内置支持 | ✅ 支持（需额外参数） |
| MPS/CoreML | CTranslate2 自动选择 CPU/MPS | 支持 CoreML（需编译选项） |
| 内存占用 | medium 模型 ~2GB | medium 模型 ~1.5GB |
| 社区活跃度 | 高（GitHub 15k+ stars） | 高（GitHub 30k+ stars） |

**选择 faster-whisper 的理由**：
1. 纯 Python 生态，`pip install` 即用，无编译依赖，降低环境搭建成本
2. 原生 Python API 返回结构化 segment 对象，无需解析 subprocess 输出
3. CTranslate2 后端在 CPU 上比原版 Whisper 快 4x，内存占用更低
4. 与项目 Python 技术栈一致，调试和错误处理更直接

**Fallback 策略**：
- faster-whisper 模型加载失败（`NOTE_ASR_MODEL_LOAD_FAILED`）→ exit 10，由编排层重试
- faster-whisper 转写中途失败（`NOTE_ASR_PARTIAL_FAILED`）→ 若有外部字幕则降级为字幕导入（exit 20, ok=true, subtitle_source="subtitle_import"）；否则 exit 10 重试
- v2 可考虑增加 whisper.cpp 作为备选后端（通过 `params.asr_backend` 参数切换）

### module.yaml

```yaml
name: 03-note-taking
version: 0.1.0
stage: P1
type: cli
description: 场景切点检测 + ASR 转写 + 切点合并
runtime: local
dependencies:
  python:
    - scenedetect >= 0.6
    - faster-whisper >= 1.0
    - Pillow
    - numpy
inputs:
  - role: proxy_video
  - role: source_audio
  - role: media_metadata
  - role: subtitle
    required: false
outputs:
  - role: scene_index
  - role: shot_index
  - role: asr_transcript
  - role: sequence_index
```

### 运行环境约束

- **平台**：macOS（M1 Pro），16GB 统一内存
- **MPS 加速**：faster-whisper 通过 `device="auto"` 自动选择 MPS/CPU
- **串行执行**：阶段 1、2、4 严格串行，不可并发（内存约束）
- **子进程隔离**：每阶段独立子进程，完成后 OS 回收内存，规避 MPS 内存泄漏（PyTorch issue #154329）

> **v2 扩展**：新增依赖 `open_clip_torch`（MobileCLIP-S0 模型）、`faiss-cpu`、`librosa`，分别用于阶段 3 CLIP 嵌入和阶段 4 音频连续性信号。

---

## 十、枚举兼容条款

本模块定义的所有枚举值遵循**前向兼容**原则：

| 枚举字段 | 当前值 | 兼容规则 |
|----------|--------|----------|
| `merge_reason` | `dialogue_anchor`, `time_window`, `no_merge` | 下游必须容忍未知值（treat as `no_merge`） |
| `subtitle_source` | `asr`, `subtitle_import`, `none` | 下游必须容忍未知值（treat as `none`） |
| `keyframe_status` | `ok`, `fallback_first_frame`, `missing` | 下游必须容忍未知值（treat as `ok`） |
| `error.tier` | `retryable`, `degradable`, `unrecoverable` | 编排层已有约定，不可扩展 |
| `error.code` | `NOTE_*` 系列 | 可新增，下游按 `error.tier` 决策，不依赖具体 code |

**规则**：
1. v2 可新增枚举值，但不可删除或重命名已有值
2. 下游消费者遇到未知枚举值时，必须 fallback 到上表中的默认值，不可报错
3. 新增枚举值必须更新本 spec 版本号（minor bump）

---

## 十一、已知限制与后续

### v1 已知限制

1. **跳过阶段 3（CLIP 嵌入）**：shot_index 无视觉嵌入，切点合并仅依赖对白和时间窗口，无法识别视觉连续但无对白的场景
2. **跳过阶段 5（LLM 叙事标注）**：sequence_index 无 `primary_label`、`emotion_tags` 等语义标签，下游模块（⑤叙事视角、⑥节拍结构）需自行处理
3. **dialogue_summary 为拼接实现**：v1 直接拼接 ASR 文本，无摘要压缩，长对话场景可能过长
4. **ASR 覆盖率阈值固定**：`0.3` 对纯动作片可能误报，v2 应根据影片类型动态调整
5. **字幕解析仅完整支持 SRT**：ASS 格式为尽力而为，复杂样式标签会被剥离

### v2 扩展点

> **v2 扩展**：阶段 3 — CLIP 嵌入
> - 为每个 shot 关键帧生成 CLIP 嵌入向量（open_clip_torch + MobileCLIP-S0）
> - 写入 shot_index.json 的 `clip_embedding` 和 `clip_embedding_dim` 字段
> - 建立 FAISS 索引（faiss-cpu）支持视觉相似度查询
> - 阶段 4 合并算法增加视觉相似度信号（cosine 距离 < 阈值则倾向合并）

> **v2 扩展**：阶段 5 — LLM 叙事标注
> - 消费 sequence_index.json
> - 为每个 sequence 生成 `primary_label`（场景类型枚举）、`secondary_labels`、`label_confidence`、`emotion_tags`、`characters`
> - 标注置信度低的 sequence 设 `needs_review = true`
> - 写入 sequence_index.json（原地扩展，版本升至 0.2）

### 模块内部结构

```
modules/03-note-taking/
├── run.py                  # CLI 入口（统一协议，主进程编排）
├── __init__.py
├── lib/
│   ├── __init__.py
│   ├── stage1_worker.py    # 阶段 1 子进程：PySceneDetect + 关键帧提取
│   ├── stage2_worker.py    # 阶段 2 子进程：faster-whisper ASR / 字幕解析
│   ├── stage4_worker.py    # 阶段 4 子进程：切点合并算法
│   ├── merge.py            # 切点合并核心逻辑（被 stage4_worker 调用）
│   └── validate.py         # 门控检查 + 产出校验
├── module.yaml             # 模块元数据
└── tests/
    ├── test_stage1.py
    ├── test_stage2.py
    ├── test_merge.py
    └── test_validate.py
```

### core 库集成

| 核心功能 | 使用的 core 模块 | 说明 |
|---------|-----------------|------|
| 读取并校验 input-manifest | `core.schema.validate_manifest` | 入口校验 |
| 写入 result.json | `core.result.write_result` | 原子写入 + module-result.schema.json 校验 |
| 文件 SHA256 | `core.hashing.file_sha256` | 产物/输入指纹 |
| 统一日志 | `core.log` | 日志格式 |
| 路径约定 | `core.paths.get_run_dir` / `get_artifacts_dir` | 目录定位 |
