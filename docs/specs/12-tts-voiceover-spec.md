# ⑫ 配音合成（12-tts-voiceover）— 实现规格

> 版本: 0.2 | 状态: Oracle 审核通过（已修订） | 作者: Jimi

---

## 一、模块概要

| 项 | 说明 |
|----|------|
| 模块名 | `12-tts-voiceover` |
| 类型 | CLI 模块（外部服务调用 + FFmpeg 后处理） |
| 阶段 | P3 |
| 职责 | 接收 ⑧ 脚本段落（Script Segments），通过 TTS 引擎逐段合成语音，输出带句级时间戳的 WAV 音频文件 |
| 入口 | `modules/12-tts-voiceover/run.py` |
| 版本定位 | **v0.2（已验收基线）**：真实 Edge-TTS + 句级时间戳 + 响度标准化 + strict 可复验 |

### v0.2 当前验收状态（2026-03-08）

- strict 验证 `run_20260308_015` 中，`G-TTS` 已通过：`synthesis_rate=100.0`、`avg_wpm=156.485`、`normalized_speech_rate=156.485`
- 当前真实主线已固定走非 dummy voice，并保持句级时间戳可供 `11/14/17` 消费
- 本轮 `V0.2` 的重点不再是引入 multi-take，而是先把真实 TTS 主链、听感基线、时间戳质量和最终成片链路压实
- Oracle 结论：当前 `12` 已达到 `V0.2` 验收线，但更高阶的发音词典、MOS 选优、ASR 回环仍属于后续增强，不应冒充当前已完成能力

### v0.1 vs v1.0

| 能力 | v0.1（当前） | v1.0（完整版） |
|------|-------------|---------------|
| TTS 引擎 | Edge-TTS（单引擎） | 引擎抽象层 + F5-TTS/CosyVoice 分段接管 |
| Take 策略 | 单 take（基线参数） | 多 take + 自适应 take 数量（按风险等级） |
| 评分选优 | 不评分（直接使用） | MOS + ASR 回环 + 节奏偏离复合评分 |
| 发音控制 | 无（Edge-TTS 原生发音） | 文本别名替换 + CMUdict + g2p-en |
| 时间戳 | 句级（从 Edge-TTS WordBoundary 聚合） | 句级 + 词级可选 |
| 后处理 | FFmpeg loudnorm 响度标准化 | loudnorm + 静音检测 + 削波检测 |
| 测试 | `--voice dummy` 模式（无网络） | 完整 mock + 真实 edge-tts 回归 |

---

## 二、CLI 参数定义

严格遵循架构统一接口，**不添加模块专有 CLI 参数**：

```bash
python modules/12-tts-voiceover/run.py \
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
  "module_name": "12-tts-voiceover",
  "module_version": "0.1.0",
  "run_id": "run_20260222_001",
  "attempt": 1,
  "params": {
    "voice": "en-US-GuyNeural",
    "rate": "+0%",
    "pitch": "+0Hz",
    "volume": "+0%",
    "target_loudness_lufs": -16.0,
    "output_sample_rate": 24000,
    "output_channels": 1,
    "max_retries": 5,
    "segment_pause_ms": 600
  },
  "inputs": [
    {
      "role": "script_segments",
      "path": "artifacts/08-scriptwriting/script-segments.json",
      "sha256": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2"
    }
  ]
}
```

**必填 inputs**（按 role 查找）：
- `role: script_segments` — ⑧ 产出的 `script-segments.json`（须通过 `contracts/script-segments.schema.json` 校验）

**params 说明**：

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `voice` | string | `"en-US-GuyNeural"` | Edge-TTS 声线 ID。特殊值 `"dummy"` 启用测试模式（生成静音 WAV，不调用 Edge-TTS） |
| `rate` | string | `"+0%"` | Edge-TTS 语速（如 `"+8%"`, `"-6%"`） |
| `pitch` | string | `"+0Hz"` | Edge-TTS 音调（如 `"+2Hz"`, `"-2Hz"`） |
| `volume` | string | `"+0%"` | Edge-TTS 音量（如 `"+10%"`, `"-5%"`） |
| `target_loudness_lufs` | float | `-16.0` | 响度标准化目标（LUFS）。旁白轨通常 -16 ~ -14 |
| `output_sample_rate` | int | `24000` | 输出 WAV 采样率（Hz）。Edge-TTS 输出 24kHz，保持原采样率避免重采样 |
| `output_channels` | int | `1` | 输出声道数（1=单声道） |
| `max_retries` | int | `5` | 单段合成失败最大重试次数（含指数退避） |
| `segment_pause_ms` | int | `600` | 段间静音时长（毫秒），拼接时在相邻段落间插入 |

---

## 三、输入 / 输出 Schema 字段

### 输入

| 角色 | 查找方式 | 必填 | 说明 |
|------|---------|------|------|
| `script_segments` | 按 role 匹配 | ✅ | ⑧ 产出的 script-segments.json |

### 输入字段使用

从 `script-segments.json` 中读取以下字段：

| 字段 | 用途 |
|------|------|
| `segments[].id` | 段落唯一 ID，用作产物文件名前缀 |
| `segments[].text` | TTS 合成的输入文本 |
| `segments[].word_count` | 用于计算预期时长和 WPM |
| `segments[].emotion_label` | v0.1 仅记录，不影响合成参数（v1.0 用于调整 rate/pitch） |
| `segments[].break_points` | v0.1 仅记录，不影响合成（v1.0 用于插入 SSML 停顿） |

### 输出产物（写入 output-dir）

| 角色 | 文件名 | 格式 | 说明 |
|------|--------|------|------|
| `voiceover_audio` | `voiceover.wav` | WAV（PCM 16-bit） | 合并后的完整旁白音频（所有段落顺序拼接 + 段间静音） |
| `voiceover_timestamps` | `voiceover-timestamps.json` | JSON | 句级时间戳（全局时间线，供 ⑪⑭ 消费） |
| `synthesis_report` | `synthesis-report.json` | JSON | 每段合成详细报告（状态/WPM/review）+ 全局响度统计 |

### 每段中间产物（写入 output-dir/segments/）

| 文件 | 说明 |
|------|------|
| `{seg_id}.mp3` | Edge-TTS 原始输出（MP3 格式） |
| `{seg_id}.wav` | FFmpeg 转码后的 WAV |
| `{seg_id}.timestamps.json` | 单段 WordBoundary 时间戳 |
| `{seg_id}.meta.json` | resume 指纹信息（`params_fingerprint` + `completed_at`） |

> 中间产物保留用于调试和 resume。`result.json` 的 `outputs` 仅包含最终产物（voiceover.wav / timestamps / report），不包含 segments/ 目录。

### voiceover-timestamps.json 结构

```json
{
  "schema_version": "1.0",
  "total_segments": 6,
  "total_duration_sec": 480.5,
  "segments": [
    {
      "id": "seg_001",
      "index": 0,
      "offset_sec": 0.0,
      "duration_sec": 78.2,
      "word_count": 198,
      "wpm": 151.9,
      "sentences": [
        {
          "text": "In 1994, a quiet accountant named Andy Dufresne walked into Shawshank State Penitentiary.",
          "offset_sec": 0.0,
          "duration_sec": 5.8,
          "word_count": 14
        }
      ]
    }
  ]
}
```

### voiceover-timestamps.json 字段说明（完整）

| 字段 | 类型 | 必填 | 单位 | 含义 |
|------|------|------|------|------|
| `schema_version` | string | ✅ | - | 固定 `"1.0"` |
| `total_segments` | int | ✅ | count | 段落总数（= 输入 `segments` 长度） |
| `total_duration_sec` | float | ✅ | sec | 合并音频总时长 |
| `segments[].id` | string | ✅ | - | 与 script-segments 的 `id` 对应 |
| `segments[].index` | int | ✅ | - | 段落序号（0-based） |
| `segments[].offset_sec` | float | ✅ | sec | 段落在 `voiceover.wav` 全局时间线的起始偏移 |
| `segments[].duration_sec` | float | ✅ | sec | 段落音频时长（不含段后 pause） |
| `segments[].word_count` | int | ✅ | word | 段落词数（从 script-segments 复制） |
| `segments[].wpm` | float | ✅ | word/min | 段落实际语速：`word_count / (duration_sec / 60)` |
| `segments[].sentences[].text` | string | ✅ | - | 句子原文；保留原标点；不包含尾随换行 |
| `segments[].sentences[].offset_sec` | float | ✅ | sec | 句子在 `voiceover.wav` 全局时间线起点 |
| `segments[].sentences[].duration_sec` | float | ✅ | sec | 句子时长 |
| `segments[].sentences[].word_count` | int | ✅ | word | 句子词数 |

**时间戳规则**：
- 所有时间字段单位均为秒（float），统一四舍五入到 3 位小数（毫秒精度）
- 所有 `offset_sec` 均相对 `voiceover.wav` 全局时间线（不是段内局部时间）
- 段间 pause 不单独建条目，体现在相邻段落/句子 offset 的间隙中

### synthesis-report.json 结构

```json
{
  "schema_version": "1.0",
  "voice": "en-US-GuyNeural",
  "rate": "+0%",
  "pitch": "+0Hz",
  "total_segments": 6,
  "total_duration_sec": 480.5,
  "loudness_overall_before_lufs": -18.3,
  "loudness_overall_after_lufs": -16.0,
  "synthesis_rate_pct": 100.0,
  "needs_review_any": false,
  "segments": [
    {
      "id": "seg_001",
      "index": 0,
      "segment_status": "ok",
      "text_length_chars": 523,
      "word_count": 198,
      "audio_duration_sec": 78.2,
      "wpm": 151.9,
      "wpm_in_range": true,
      "retry_count": 0,
      "needs_review": false,
      "needs_review_reasons": [],
      "mp3_path": "segments/seg_001.mp3",
      "wav_path": "segments/seg_001.wav",
      "timestamps_path": "segments/seg_001.timestamps.json"
    }
  ]
}
```

### synthesis-report.json 字段说明（完整）

| 字段 | 类型 | 必填 | 单位 | 含义 |
|------|------|------|------|------|
| `schema_version` | string | ✅ | - | 固定 `"1.0"` |
| `voice` | string | ✅ | - | 实际使用的 voice |
| `rate` | string | ✅ | - | 实际使用的 rate |
| `pitch` | string | ✅ | - | 实际使用的 pitch |
| `total_segments` | int | ✅ | count | 段落总数 |
| `total_duration_sec` | float | ✅ | sec | `voiceover.wav` 总时长 |
| `loudness_overall_before_lufs` | float | ✅ | LUFS | 最终合并音频标准化前整体响度（Pass 1） |
| `loudness_overall_after_lufs` | float | ✅ | LUFS | 最终合并音频标准化后整体响度（Pass 2 结果） |
| `synthesis_rate_pct` | float | ✅ | % | `status==\"ok\"` 段落占比：`ok_segments / total_segments * 100` |
| `needs_review_any` | bool | ✅ | - | 是否存在任一 `needs_review=true` 段落 |
| `segments[].id` | string | ✅ | - | 段落 ID |
| `segments[].index` | int | ✅ | - | 段落序号（0-based） |
| `segments[].segment_status` | enum | ✅ | - | `ok` / `placeholder` / `failed`（v0.1 正常流程不应出现 `failed`） |
| `segments[].text_length_chars` | int | ✅ | char | 文本字符数 |
| `segments[].word_count` | int | ✅ | word | 词数 |
| `segments[].audio_duration_sec` | float | ✅ | sec | 段落音频时长 |
| `segments[].wpm` | float | ✅ | word/min | 实际语速 |
| `segments[].wpm_in_range` | bool | ✅ | - | `120 <= wpm <= 190` |
| `segments[].retry_count` | int | ✅ | count | 该段重试次数 |
| `segments[].needs_review` | bool | ✅ | - | 该段是否需要人工复核 |
| `segments[].needs_review_reasons` | string[] | ✅ | - | 子集：`placeholder` / `wpm_out_of_range` / `no_word_boundaries` |
| `segments[].mp3_path` | string\|null | ✅ | - | 段 MP3 相对路径；dummy/占位可为 null |
| `segments[].wav_path` | string | ✅ | - | 段 WAV 相对路径 |
| `segments[].timestamps_path` | string | ✅ | - | 段时间戳相对路径 |

### result.json（完整结构 + 语义）

#### 字段定义

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `schema_version` | string | ✅ | 固定 `"1.0"` |
| `ok` | bool | ✅ | 模块成功标记 |
| `module_name` | string | ✅ | 固定 `"12-tts-voiceover"` |
| `module_version` | string | ✅ | 模块版本 |
| `run_id` | string | ✅ | 运行 ID |
| `attempt` | int | ✅ | 运行尝试次数 |
| `inputs_hash` | string | ✅ | 输入清单摘要（`sha256:<hex64>`） |
| `outputs` | array | ✅ | 输出列表，元素为 `{role,path,sha256}` |
| `metrics` | object | ✅ | 统计指标（见下） |
| `provenance` | object | ✅ | 运行来源信息（见下） |
| `error` | object\|null | ✅ | 成功为 null；失败为结构化错误信封 |
| `processing_time_sec` | float | ✅ | 模块总耗时（秒） |

#### metrics 字段（TTS v0.2）

| 字段 | 类型 | 必填 | 单位 | 说明 |
|------|------|------|------|------|
| `total_segments` | int | ✅ | count | 输入总段数 |
| `segments_synthesized_ok` | int | ✅ | count | `segment_status==ok` 的段数 |
| `segments_placeholder` | int | ✅ | count | `segment_status==placeholder` 的段数 |
| `segments_failed` | int | ✅ | count | `segment_status==failed` 的段数 |
| `synthesis_rate_pct` | float | ✅ | % | `segments_synthesized_ok / total_segments * 100` |
| `total_duration_sec` | float | ✅ | sec | 最终音频总时长 |
| `avg_wpm` | float | ✅ | word/min | 全段平均 WPM |
| `wpm_out_of_range_count` | int | ✅ | count | `wpm` 不在 120-190 的段数 |
| `segments_no_word_boundaries` | int | ✅ | count | 无 WordBoundary 的段数 |
| `total_retries` | int | ✅ | count | 全段累计重试次数 |
| `segments_needs_review` | int | ✅ | count | `needs_review=true` 段数 |
| `voice` | string | ✅ | - | voice 参数 |
| `target_loudness_lufs` | float | ✅ | LUFS | 目标响度 |
| `loudness_overall_before_lufs` | float | ✅ | LUFS | 最终音频标准化前整体响度 |
| `loudness_overall_after_lufs` | float | ✅ | LUFS | 最终音频标准化后整体响度 |
| `processing_time_sec` | float | ✅ | sec | 指标层耗时镜像 |

#### provenance 字段

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `tool_versions.edge_tts` | string | ✅ | edge-tts 版本 |
| `tool_versions.ffmpeg` | string | ✅ | ffmpeg 版本 |
| `tool_versions.ffprobe` | string | ✅ | ffprobe 版本 |
| `contracts_version` | string | ✅ | contracts 版本 |
| `hostname` | string | ✅ | 运行主机名 |

#### 退出码与 result.json 落盘规则

- `exit 0`：`ok=true`，`error=null`
- `exit 20`（`TTS_MAJORITY_FAILED`）：必须写 `result.json`，`ok=false`，并保留全部最终产物与可用中间产物
- `exit 30`（如 `TTS_ALL_SEGMENTS_FAILED` / 输入不可恢复错误）：必须写 `result.json`，`ok=false`，允许仅有部分产物或无最终产物（`outputs` 可为空或仅包含已生成文件）

### result.json 完整示例（成功）

```json
{
  "schema_version": "1.0",
  "ok": true,
  "module_name": "12-tts-voiceover",
  "module_version": "0.1.0",
  "run_id": "run_20260222_001",
  "attempt": 1,
  "inputs_hash": "sha256:a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
  "outputs": [
    { "role": "voiceover_audio", "path": "voiceover.wav", "sha256": "b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3" },
    { "role": "voiceover_timestamps", "path": "voiceover-timestamps.json", "sha256": "c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4" },
    { "role": "synthesis_report", "path": "synthesis-report.json", "sha256": "d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5" }
  ],
  "metrics": {
    "total_segments": 6,
    "segments_synthesized_ok": 6,
    "segments_placeholder": 0,
    "segments_failed": 0,
    "synthesis_rate_pct": 100.0,
    "total_duration_sec": 480.5,
    "avg_wpm": 150.2,
    "wpm_out_of_range_count": 0,
    "segments_no_word_boundaries": 0,
    "total_retries": 0,
    "segments_needs_review": 0,
    "voice": "en-US-GuyNeural",
    "target_loudness_lufs": -16.0,
    "loudness_overall_before_lufs": -18.3,
    "loudness_overall_after_lufs": -16.0,
    "processing_time_sec": 120.5
  },
  "provenance": {
    "tool_versions": {
      "edge_tts": "6.x",
      "ffmpeg": "7.x",
      "ffprobe": "7.x"
    },
    "contracts_version": "1.0",
    "hostname": "mac-m1"
  },
  "error": null,
  "processing_time_sec": 120.5
}
```

---

## 四、文件落盘位置

```
runs/<run-id>/
├── artifacts/
│   └── 12-tts-voiceover/           # = output-dir
│       ├── result.json              # 模块结果信封
│       ├── voiceover.wav            # 合并后完整旁白（最终产物）
│       ├── voiceover-timestamps.json # 句级时间戳（最终产物）
│       ├── synthesis-report.json    # 合成报告（最终产物）
│       └── segments/                # 每段中间产物
│           ├── seg_001.mp3          # Edge-TTS 原始 MP3
│           ├── seg_001.wav          # 转码后 WAV
│           ├── seg_001.timestamps.json  # 单段时间戳
│           ├── seg_001.meta.json    # resume 指纹（params_fingerprint）
│           ├── seg_002.mp3
│           ├── seg_002.wav
│           ├── seg_002.timestamps.json
│           ├── seg_002.meta.json
│           └── ...
└── logs/
    └── 12-tts-voiceover/
        └── run.log
```

- `output-dir` 下的 3 个最终产物在 `result.json.outputs` 中引用
- `segments/` 为中间产物，不在 `result.json.outputs` 中，但保留用于 resume 和调试
- result.json 中 `outputs[].path` 为相对于 output-dir 的路径

---

## 五、执行流程（步骤化）

```
Step 1: 校验 input-manifest
  - schema 校验（validate_manifest）
  - 校验 module_name == "12-tts-voiceover"
  - 校验 inputs 包含 role=script_segments
  - 校验 script_segments 文件存在
  - 若 sha256 存在 → 校验匹配

Step 2: 读取 script-segments.json
  - 用 contracts/script-segments.schema.json 校验
  - 提取 segments 列表
  - 计算 total_words（求和所有 segment.word_count）

Step 3: 初始化 TTS 引擎
  - voice == "dummy" → 使用 DummySynthesizer（生成静音 WAV + 模拟时间戳）
  - voice != "dummy" → 使用 EdgeTTSSynthesizer（真实合成）
  - 验证 voice ID 有效性（edge-tts 可用声线列表检查，dummy 模式跳过）

Step 4: 创建 segments/ 目录

Step 5: 段落级 resume 检查（--resume 模式）
  - 扫描 segments/{seg_id}.wav、segments/{seg_id}.timestamps.json、segments/{seg_id}.meta.json
  - 三者都存在 + wav 可被 FFprobe 读取 + meta.params_fingerprint 匹配当前参数 → 加入已完成列表
  - 任一缺失或 params_fingerprint 不一致 → 该段重新合成
  - 已完成段落直接用于最终拼接，跳过合成

Step 6: 逐段合成（核心循环）
  - 对每个未完成段落:
    a. 调用 synthesizer.synthesize(text, voice, rate, pitch, volume)
       → 返回 (audio_bytes: MP3, word_boundaries: list)
    b. 保存 MP3 → segments/{seg_id}.mp3
    c. 提取 WordBoundary 事件 → 聚合为句级时间戳
    d. 保存时间戳 → segments/{seg_id}.timestamps.json
    e. FFmpeg MP3→WAV 转码 → segments/{seg_id}.wav
    f. 用 FFprobe 验证 WAV 可播放性 + 读取实际时长
    g. 计算 WPM = word_count / (duration_sec / 60)
    h. 计算 `wpm_in_range = 120 <= wpm <= 190`
    i. 保存 segments/{seg_id}.meta.json（params_fingerprint + completed_at）
    j. 记录到 synthesis-report（含 segment_status / needs_review / reasons）
  - 失败处理:
    a. 网络/websocket 错误 → 重试（指数退避: sleep(2^retry)，上限 max_retries）
    b. 重试耗尽 → 生成静音 WAV 占位（时长 = word_count / 150 * 60），segment_status=placeholder
    c. placeholder 段默认 `needs_review=true`，`needs_review_reasons` 包含 `placeholder`
    d. 若 WordBoundary 为空，`needs_review_reasons` 追加 `no_word_boundaries`
    e. 若 WPM 超出 120-190，`needs_review_reasons` 追加 `wpm_out_of_range`

Step 7: 拼接合并
  - 按 segment index 顺序，将所有段落 WAV 拼接为 voiceover.wav
  - 段间插入 segment_pause_ms 毫秒静音
  - 使用 FFmpeg concat demuxer（file list 方式，WAV 参数一致时 `-c copy`）+ 静音 WAV 交叉
  - 具体方案: 生成静音段 → 构建 concat 文件列表（seg_001.wav, pause.wav, seg_002.wav, ...）→ ffmpeg -f concat

Step 8: 对最终 voiceover.wav 做整体 loudnorm（双遍）
  - Pass 1 测量整体响度，提取 measured_I/TP/LRA/thresh
  - Pass 2 输出 voiceover.normalized.wav，再原子替换为 voiceover.wav
  - 将前后值写入 synthesis-report: loudness_overall_before_lufs / loudness_overall_after_lufs

Step 9: 组装全局时间戳
  - 根据每段时长 + 段间静音，计算每段在合并音频中的全局 offset_sec
  - 将每段的句级时间戳重映射到全局时间线
  - 输出 voiceover-timestamps.json

Step 10: 计算 synthesis_rate_pct 与模块级状态
  - synthesis_rate_pct = ok_segments / total_segments * 100
  - all placeholder（ok_segments=0）→ `TTS_ALL_SEGMENTS_FAILED`（exit 30）
  - needs_review 段占比 ≥50% → `TTS_MAJORITY_FAILED`（exit 20）

Step 11: 最终验证
  - FFprobe 验证 voiceover.wav 可播放、时长 > 0
  - 校验 voiceover-timestamps.json 中段落数 == 输入段落数
  - 校验每段在时间戳中有对应记录

Step 12: 计算所有产物 sha256

Step 13: 写入 result.json（core.result.write_result 原子写入 + schema 校验）
```

### 5.1 Edge-TTS 调用方式

```python
import edge_tts

async def synthesize_segment(text: str, voice: str, rate: str, pitch: str, volume: str):
    """合成单段文本，返回 MP3 bytes + WordBoundary 列表"""
    communicate = edge_tts.Communicate(text, voice=voice, rate=rate, pitch=pitch, volume=volume)
    
    audio_chunks = []
    word_boundaries = []
    
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio_chunks.append(chunk["data"])
        elif chunk["type"] == "WordBoundary":
            word_boundaries.append({
                "text": chunk["text"],
                "offset_ms": chunk["offset"] / 10000,  # 100ns → ms
                "duration_ms": chunk["duration"] / 10000
            })
    
    audio_bytes = b"".join(audio_chunks)
    return audio_bytes, word_boundaries
```

> Edge-TTS 的 `chunk["offset"]` 和 `chunk["duration"]` 单位是 **100 纳秒**（ticks），需除以 10000 转换为毫秒。

### 5.2 WordBoundary → 句级时间戳聚合

与 `08-scriptwriting/lib/voiceability.py` 对齐，算法固定如下：

1. **分句**：`re.split(r'(?<=[.!?])\s+', text)`
2. **句内分词**：`sentence_words = sentence_text.split()`（按空白切分，保留附着标点）
3. **顺序贪心对齐**：
   - 维护 `boundary_cursor`，从上一次匹配位置继续向后找
   - 每个词与 `WordBoundary.text` 比较时，双方都先做：`lower()` + 去尾部标点（如 `.,!?;:`）
   - 若当前 boundary 不匹配，继续向后扫描（容忍 Edge-TTS 合并/拆分 token）
4. **句子起止**：
   - 至少匹配到 1 个 boundary：
     - `offset_sec = first_match.offset_sec`
     - `duration_sec = last_match.offset_sec + last_match.duration_sec - offset_sec`
   - 句子 0 匹配：
     - `offset_sec = prev_sentence_end_sec`（首句则取段落起点）
     - `duration_sec` 按该句 `word_count` 占段落总词数比例估算
5. **整段无边界事件**：
   - 使用 FFprobe 实测段落时长做均匀分配
   - 该段标记 `needs_review=true`
   - `needs_review_reasons` 至少包含 `no_word_boundaries`

所有中间毫秒值最终转换为秒并四舍五入到 3 位小数。

### 5.3 Dummy 模式

`--voice dummy` 或 `params.voice == "dummy"` 时：

- **不调用 Edge-TTS**（不需要网络、不需要 edge-tts 包安装）
- 每段生成一个静音 WAV：时长 = `word_count / 150 * 60` 秒（按 150 WPM 估算）
- 每段生成模拟时间戳：均匀分配到每个句子
- FFmpeg 生成静音 WAV: `ffmpeg -f lavfi -i anullsrc=r=24000:cl=mono -t {duration} -f wav {output}`
- **用途**：E2E 测试 + CI/CD 无网络环境

### 5.4 段间静音与全局时间线规则

- 仅在段与段之间插入 pause：`seg[0]` 后、`seg[1]` 后 ... `seg[N-2]` 后；最后一段后不插入
- 段数为 `N` 时，pause 数量固定为 `N-1`
- 设 `pause_sec = segment_pause_ms / 1000`，第 `i` 段（0-based）全局起点：
  - `offset[0] = 0`
  - `offset[i] = sum(duration[0..i-1]) + (i * pause_sec)`（`i > 0`）
- `total_duration_sec = sum(duration[0..N-1]) + (N-1) * pause_sec`
- pause 不写入 `voiceover-timestamps.json` 的独立 entry，仅体现为 offset 间隙

**3 段示例**（`pause_sec=0.6`，段时长依次为 `10.0, 8.5, 12.2`）：
- `offset[0] = 0.0`
- `offset[1] = 10.0 + 1*0.6 = 10.6`
- `offset[2] = (10.0+8.5) + 2*0.6 = 19.7`
- `total_duration_sec = (10.0+8.5+12.2) + 2*0.6 = 31.9`

---

## 六、FFmpeg 命令模板

### MP3 → WAV 转码

```bash
ffmpeg -i {input} -acodec pcm_s16le -ar {sr} -ac {ch} -y {output}
```

### 最终音频响度测量（loudnorm Pass 1）

```bash
ffmpeg -i voiceover.wav -af "loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json" -f null - 2>&1
```

解析 stderr 末尾 JSON，提取 `input_i` / `input_tp` / `input_lra` / `input_thresh`。

### 最终音频响度标准化（loudnorm Pass 2）

```bash
ffmpeg -i voiceover.wav -af "loudnorm=I={target}:TP=-1.5:LRA=11:measured_I={i}:measured_TP={tp}:measured_LRA={lra}:measured_thresh={thresh}:linear=true" -acodec pcm_s16le -ar {sr} -ac {ch} -y voiceover.normalized.wav
```

> Pass 2 成功后将 `voiceover.normalized.wav` 原子替换为 `voiceover.wav`。v0.1 仅对最终合并音频做 loudnorm，不对单段做。

### 生成段间静音

```bash
ffmpeg -f lavfi -i "anullsrc=r={sr}:cl=mono" -t {pause_sec} -acodec pcm_s16le -y {output}
```

### 拼接合并（concat demuxer）

```bash
# 先生成 concat.txt:
# file 'segments/seg_001.wav'
# file 'segments/_pause.wav'
# file 'segments/seg_002.wav'
# file 'segments/_pause.wav'
# ...（最后一段后无 pause）

ffmpeg -f concat -safe 0 -i concat.txt -c copy -y voiceover.wav
```

> 使用 `-c copy` 的前提：concat 列表内所有 WAV 均为同一编码参数（`pcm_s16le` + 相同 `sr/ch`）。

### WAV 可播放性检测

```bash
ffprobe -v quiet -print_format json -show_streams {file}
```

验证返回的 streams 中有 audio stream。

---

## 七、TTS 引擎抽象层

v0.1 实现两个引擎，通过工厂函数选择：

```python
# lib/synthesizer.py

class SynthesizerBase(ABC):
    """TTS 引擎抽象基类"""
    
    @abstractmethod
    async def synthesize(self, text: str, voice: str, rate: str, pitch: str, volume: str
    ) -> tuple[bytes, list[dict]]:
        """返回 (audio_mp3_bytes, word_boundaries)"""
        ...

class EdgeTTSSynthesizer(SynthesizerBase):
    """真实 Edge-TTS 引擎"""
    ...

class DummySynthesizer(SynthesizerBase):
    """测试用静音引擎"""
    ...

def create_synthesizer(voice: str) -> SynthesizerBase:
    if voice == "dummy":
        return DummySynthesizer()
    return EdgeTTSSynthesizer()
```

> v1.0 扩展时新增 `F5TTSSynthesizer` / `CosyVoiceSynthesizer`，上层代码不变。

### DummySynthesizer 行为

- `synthesize()` 返回空 bytes（不生成 MP3）和模拟 word_boundaries
- 由 run.py 直接生成静音 WAV（不经 MP3 中间步骤）
- 时间戳按均匀分配生成

---

## 八、失败分类与返回码

### segment_status 枚举

| 值 | 含义 |
|----|------|
| `ok` | 真实 TTS 合成成功（非占位） |
| `placeholder` | 真实合成失败后使用静音 WAV 占位 |
| `failed` | 未产出 WAV（理论上不应出现；v0.1 正常路径总会 fallback 为 placeholder） |

### 终止场景

| 错误场景 | error.code | error.tier | 退出码 |
|---------|------------|------------|--------|
| 输入文件不存在 | `TTS_FILE_NOT_FOUND` | unrecoverable | 30 |
| script-segments schema 校验失败 | `TTS_INVALID_INPUT` | unrecoverable | 30 |
| input-manifest schema 校验失败 | `TTS_INVALID_MANIFEST` | unrecoverable | 30 |
| 所有段落均为 placeholder（`segment_status==ok` 数量为 0） | `TTS_ALL_SEGMENTS_FAILED` | unrecoverable | 30 |
| ≥50% 段落 needs_review | `TTS_MAJORITY_FAILED` | degradable | 20 |
| voice ID 无效（非 dummy 且不在可用列表中） | `TTS_INVALID_VOICE` | unrecoverable | 30 |
| FFmpeg 不可用 | `TTS_FFMPEG_NOT_FOUND` | unrecoverable | 30 |

> `exit 10` 在本模块**不使用**：Edge-TTS 网络/服务错误由段内重试吸收；重试耗尽后降级为 `placeholder`，不升级为模块级 retryable 失败。

### 成功场景（exit 0，ok=true）

| 场景 | 行为 |
|------|------|
| 全部段落合成成功 | needs_review_any=false |
| <50% 段落 needs_review | needs_review_any=true，对应段落标注 |
| WPM 超出 120-190 范围 | warning 日志 + metrics（不阻塞，由 G-TTS 门禁决定） |
| 响度标准化后仍偏离目标 | warning 日志 + metrics（不阻塞） |

### 可重试场景

| 场景 | 行为 |
|------|------|
| Edge-TTS 网络超时/403 | 指数退避重试（2^retry 秒，上限 max_retries） |
| websocket 连接断开 | 重试 |
| MP3→WAV 转码失败 | 重试一次 |

### 错误信封详情规范

| error.code | error.message 模板 | error.details 必含字段 |
|------------|-------------------|----------------------|
| `TTS_FILE_NOT_FOUND` | `"Input file not found: {path}"` | `{"role": "...", "path": "..."}` |
| `TTS_INVALID_INPUT` | `"Script segments validation failed: {reason}"` | `{"validation_error": "..."}` |
| `TTS_INVALID_MANIFEST` | `"Manifest validation failed: {reason}"` | `{"validation_error": "..."}` |
| `TTS_ALL_SEGMENTS_FAILED` | `"All {N} segments are placeholders (no real synthesis)"` | `{"placeholder_segments": ["seg_001", ...], "ok_segments": 0}` |
| `TTS_MAJORITY_FAILED` | `"{N}/{total} segments need review (≥50%)"` | `{"needs_review_segments": [...], "total": total}` |
| `TTS_INVALID_VOICE` | `"Voice '{voice}' not found in available voices"` | `{"voice": "...", "available_sample": [...]}` |
| `TTS_FFMPEG_NOT_FOUND` | `"FFmpeg not found in PATH"` | `{}` |

### needs_review 判定规则

- `needs_review` 由以下任一条件触发：
  - `segment_status == "placeholder"`
  - `wpm` 不在 `120-190`
  - 未收到 WordBoundary 事件
- `needs_review_reasons` 为数组，取值子集：`placeholder` / `wpm_out_of_range` / `no_word_boundaries`（可多选）

---

## 九、幂等 / resume / 缓存

### params_fingerprint

为保证 resume 参数一致性，定义：

```
params_fingerprint = sha256(
  voice + rate + pitch + volume +
  target_loudness_lufs + output_sample_rate + output_channels
)
```

每段成功落盘时写入 `segments/{seg_id}.meta.json`：

```json
{
  "params_fingerprint": "sha256:...",
  "completed_at": "2026-02-23T10:20:30Z"
}
```

### resume

| 场景 | 行为 |
|------|------|
| `--resume` | 仅当 `.wav + .timestamps.json + .meta.json` 均存在，且 `meta.params_fingerprint` 与当前参数一致时跳过该段 |
| `--force` | 仅删除 `output-dir` 内产物（含 `segments/` 与最终产物）；绝不删除 output-dir 之外路径 |
| attempt > 1 | 编排层传新 output-dir |

### 判定已完成的条件

段落 `seg_id` 被视为已完成，当且仅当：
1. `segments/{seg_id}.wav` 存在
2. `segments/{seg_id}.timestamps.json` 存在
3. `segments/{seg_id}.meta.json` 存在且 `params_fingerprint` 匹配
4. FFprobe 能读取 `{seg_id}.wav` 的 audio stream

> 不校验 `.mp3` 是否存在（中间产物可选）。

---

## 十、模块内部结构

```
modules/12-tts-voiceover/
├── run.py              # CLI 入口（统一协议）
├── __init__.py
├── lib/
│   ├── __init__.py
│   ├── synthesizer.py  # TTS 引擎抽象层（EdgeTTS + Dummy）
│   ├── normalizer.py   # FFmpeg 响度标准化（双遍 loudnorm）
│   └── timestamps.py   # WordBoundary → 句级时间戳聚合 + 全局重映射
├── module.yaml
└── tests/
    └── test_timestamps.py
```

### module.yaml

```yaml
name: 12-tts-voiceover
version: 0.1.0
stage: P3
type: cli
description: TTS 配音合成（Edge-TTS 单 take + FFmpeg loudnorm）
runtime: local
dependencies:
  external:
    - ffmpeg >= 6.0
    - ffprobe >= 6.0
  python:
    - edge-tts >= 6.0
inputs:
  - role: script_segments
outputs:
  - role: voiceover_audio
  - role: voiceover_timestamps
  - role: synthesis_report
```

---

## 十一、core 库集成

| 核心功能 | 使用的 core 模块 | 说明 |
|---------|-----------------|------|
| 读取并校验 input-manifest | `core.schema.validate_manifest` | 入口校验 |
| 写入 result.json | `core.result.write_result` | 原子写入 + schema 校验 |
| 文件 SHA256 | `core.hashing.file_sha256` | 产物指纹 |
| 统一日志 | `core.log` | 日志格式 |
| 路径约定 | `core.paths` | 目录定位 |

**不使用**: `core.job` — 模块不读写 job.json（单点写入原则）

---

## 十二、测试策略

### 单元测试

| 测试 | 覆盖 |
|------|------|
| `test_timestamps.py` | WordBoundary→句级聚合、全局偏移重映射、边界情况（空事件、词数不匹配） |

### 集成测试（Dummy 模式，无网络）

| 测试 | 覆盖 |
|------|------|
| dummy → 全段成功 → voiceover.wav + timestamps + report | 黄金路径 |
| dummy → `--resume` 跳过已完成段落 | resume 路径 |
| dummy → `--force` 全部重新合成 | force 路径 |
| dummy → 空 segments 数组 → exit 30 | 边界: 空输入 |
| dummy → 输入 script-segments 校验失败 → exit 30 | 校验失败 |
| dummy → voiceover-timestamps.json 段落数匹配 | 完整性 |
| dummy → 段间静音时长正确 | 拼接正确性 |

### 集成测试（Mock Edge-TTS，需 edge-tts 包但不需网络）

| 测试 | 覆盖 |
|------|------|
| mock synthesize → 返回固定 MP3 bytes + boundaries → 全流程 | E2E 黄金路径 |
| mock synthesize → 抛出异常 → 重试 → 成功 | 重试路径 |
| mock synthesize → 全部抛出异常 → exit 30 | 全失败路径 |
| mock synthesize → 部分失败 ≥50% → exit 20 | 多段失败 |

### jobctl 集成测试

```
jobctl init → 00-media-ingest → merge-result → checkpoint G-Ingest
  → 08-scriptwriting → merge-result → checkpoint G-Script
  → 12-tts-voiceover → merge-result → validate → checkpoint G-TTS
```

---

## 十三、接口关系

### 上游

| 来源 | 角色 | 用途 |
|------|------|------|
| 08-scriptwriting | script_segments | 分段脚本文本 + 情绪标签 + 断句点 |

### 下游

| 消费 | 角色 | 用途 |
|------|------|------|
| ⑪ 剪辑节奏 | voiceover_audio + voiceover_timestamps | 音画对齐 |
| ⑭ 字幕质检 | voiceover_timestamps | 字幕时间码对齐 |
| ⑰ 渲染输出 | voiceover_audio | 音频轨叠加 |
| G-TTS 门禁 | synthesis_report | synthesis_rate / WPM / needs_review |

---

## 十四、异步处理

Edge-TTS 是异步 API（`async for chunk in communicate.stream()`）。模块的异步策略：

- `run.py` 使用 `asyncio.run()` 作为唯一入口
- 逐段**串行**合成（不并发），避免 Edge-TTS throttling
- 每段合成完成后同步执行 FFmpeg 后处理
- 段间无额外延迟（指数退避仅在重试时使用）

> v1.0 可考虑有限并发（如 3 路），但需实测 Edge-TTS 的 throttling 阈值。

---

## 十五、与完整版的演进路径

v0.1 完成后，v1.0 需增加：

1. **多 Take 生成**：按风险等级（低/中/高）生成 1/3/5 个 take，参数候选集（rate/pitch 变体）
2. **MOS 评分选优**：UTMOS22 strong (SpeechMOS) 逐 take 评分，复合评分选优
3. **ASR 回环验证**：Whisper-large-v3 转写 → WER 计算 → 实体级校验
4. **发音词典**：CMUdict + g2p-en + 项目级人工校对 → 文本别名替换（可逆映射）
5. **情绪参数映射**：`emotion_label` → rate/pitch 微调（tension→慢压、joy→快精神）
6. **F5-TTS 分段接管**：高风险段落用 F5-TTS（参考音频驱动风格迁移）
7. **静音检测**：检测合成音频中的异常长静音（> 2s）
8. **削波检测**：检测峰值超过 0dBFS 的样本

v0.1 的引擎抽象层（`SynthesizerBase`）和段落级 resume 设计使这些扩展不影响主流程结构。

---

## 十六、Oracle 审核记录

| # | 严重度 | 问题 | 处理 |
|---|--------|------|------|
| 1 | CRITICAL | result.json 结构未完整定义 | ✅ 补全字段定义（schema_version/ok/module_name/module_version/run_id/attempt/inputs_hash/outputs/metrics/provenance/error/processing_time_sec）并明确 exit 20/30 落盘语义 |
| 2 | MAJOR | loudnorm 顺序歧义 | ✅ 改为仅对最终 `voiceover.wav` 做双遍 loudnorm，移除单段 loudnorm |
| 3 | MAJOR | FFmpeg 命令缺少可直接执行模板 | ✅ 增加 MP3→WAV / loudnorm 双遍 / 静音 / concat demuxer 完整模板 |
| 4 | MAJOR | timestamps/report 缺正式 schema 表 | ✅ 为 `voiceover-timestamps.json` 与 `synthesis-report.json` 增加完整字段表（类型/必填/单位/含义） |
| 5 | MAJOR | WordBoundary 聚合算法不明确 | ✅ 固化 regex 分句、`split()` 分词、顺序贪心对齐、0 边界降级策略 |
| 6 | MAJOR | 退出码与段状态语义不清 | ✅ 新增 `segment_status` 枚举；明确 exit 10 不使用、exit 20/30 触发条件 |
| 7 | MAJOR | resume 未校验参数一致性 | ✅ 新增 `params_fingerprint` 与 `segments/{seg_id}.meta.json`，resume 必须校验指纹 |
| 8 | MAJOR | 段间 pause 与全局时间线缺明确公式 | ✅ 增加 pause 规则、offset/total_duration 公式及 3 段示例 |
| 9 | MINOR | WPM 与 needs_review 规则不完整 | ✅ 更新阈值为 120-190，定义 `wpm_in_range`/`synthesis_rate_pct`/`needs_review_reasons` |
