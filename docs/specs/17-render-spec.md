# ⑰ 渲染输出（17-render）— 实现规格（占位版）

> 版本: 0.3 | 状态: Sintel Fix 回写 | 作者: Jimi

---

## 一、模块概要

| 项 | 说明 |
|----|------|
| 模块名 | `17-render` |
| 类型 | CLI 模块 |
| 阶段 | P4 |
| 职责 | 将视频（proxy 或片段）+ 音频（旁白 wav）合成为可播放 MP4，执行基础 QC 检测 |
| 入口 | `modules/17-render/run.py` |
| 版本定位 | **基础版（v0.3）**：默认走 proxy 直渲，支持可选 EDL 片段拼接渲染；可接收 `subtitle_srt` 并尝试烧入（受运行环境滤镜能力影响） |

### 占位版 vs 完整版

| 能力 | 占位版（v0.1） | 完整版（v1.0） |
|------|---------------|---------------|
| 视频源 | proxy.mp4 直通（v1 路径）+ 可选 EDL 时间线片段裁切（v2 路径，缺失/解析失败自动回退 v1） | EDL 时间线拼接 + 片段裁切 + 多素材组合 |
| 音频源 | 单轨 wav 直接叠加 | 多轨混音（旁白 + 原声 + 音效） |
| 字幕 | 接收 `subtitle_srt` 路径并尝试烧入；缺少字幕滤镜时跳过并告警 | SRT/ASS 全量字幕能力（样式控制 + 稳定烧入） |
| 转场效果 | 不支持 | xfade 滤镜 |
| QC 检测 | 可播放性 + 时长偏差 + 响度 | 黑帧 + 静音 + 削波 + 响度 + 时长 |
| 多分辨率 | 不支持 | 1080p / 720p / 480p |

---

## 二、CLI 参数定义

严格遵循架构统一接口，**不添加模块专有 CLI 参数**：

```bash
python modules/17-render/run.py \
  --input-manifest <path/to/input-manifest.json> \
  --output-dir <path/to/output/> \
  --run-id <run-id> \
  [--resume]    # 从上次中断处继续（跳过已完成产物）
  [--force]     # 忽略已有产物强制重跑
```

### input-manifest 特有字段

```json
{
  "schema_version": "1.0",
  "module_name": "17-render",
  "module_version": "0.1.0",
  "run_id": "run_20260222_001",
  "attempt": 1,
  "params": {
    "output_resolution": "1080p",
    "output_fps": 30,
    "video_bitrate_kbps": 8000,
    "audio_bitrate_kbps": 192,
    "target_loudness_lufs": -14.0,
    "no_hwaccel": false
  },
  "inputs": [
    {
      "role": "proxy_video",
      "path": "artifacts/00-media-ingest/proxy.mp4"
    },
    {
      "role": "voiceover_audio",
      "path": "artifacts/12-tts-voiceover/voiceover.wav"
    }
  ]
}
```

> **路径约定**：`inputs[].path` 相对于 `runs/<run-id>/`，与 `input-manifest.schema.json` 描述一致。

**必填 inputs**（按 role 查找，顺序不作为协议）：
- `role: proxy_video` — 视频源文件路径（proxy.mp4 或其他 H.264 文件）
- `role: voiceover_audio` — 旁白音频文件路径（WAV 格式）

**可选 params（有默认值）**：
- `output_resolution`（默认 `"1080p"`，映射 `1920x1080`；也支持 `"720p"` → `1280x720`、`"source"` → 保持源分辨率）
- `allow_upscale`（默认 `true`；为 `false` 时，若源分辨率低于目标则自动降为源分辨率，并记入 metrics）
- `output_fps`（默认 30）
- `video_bitrate_kbps`（默认 8000）
- `audio_bitrate_kbps`（默认 192）
- `target_loudness_lufs`（默认 -14.0，YouTube 推荐）
- `no_hwaccel`（默认 false）

---

## 三、输入 / 输出 Schema 字段

### 输入

| 角色 | 查找方式 | 必填 | 说明 |
|------|---------|------|------|
| `proxy_video` | 按 role 匹配 | ✅ | 视频源文件（H.264 MP4） |
| `voiceover_audio` | 按 role 匹配 | ✅ | 旁白音频（WAV，PCM 16-bit） |

### 输出产物（写入 output-dir）

| 角色 | 文件名 | 格式 | 说明 |
|------|--------|------|------|
| `final_video` | `final.mp4` | H.264/AAC, MP4 | 最终可播放视频文件 |
| `qc_report` | `qc-report.json` | JSON | QC 检测报告 |

> `result.json` 始终写入 output-dir，必须通过 `module-result.schema.json` 校验。

### qc-report.json 结构

```json
{
  "version": "0.1",
  "checks": {
    "playable": {
      "passed": true,
      "detail": "ffprobe reads video and audio streams"
    },
    "duration": {
      "passed": true,
      "expected_sec": 120.0,
      "actual_sec": 119.8,
      "drift_sec": -0.2,
      "threshold_pct": 30
    },
    "loudness": {
      "passed": true,
      "integrated_lufs": -14.2,
      "true_peak_dbtp": -1.5,
      "loudness_range_lu": 8.3,
      "target_lufs": -14.0,
      "acceptable_range": [-16, -12],
      "measured_by": "loudnorm@measure_only"
    },
    "ending_coverage": {
      "passed": true,
      "trailing_source_gap_sec": 18.6,
      "max_source_gap_sec": 42.8,
      "source_end_sec": 869.4,
      "max_allowed_gap_sec": 90.0,
      "detail": "ending coverage acceptable"
    },
    "clip_diversity": {
      "passed": true,
      "warn": false,
      "source_span_pct": 52.4,
      "unique_windows": 11,
      "max_window_pct": 27.8,
      "detail": "clip diversity acceptable"
    },
    "semantic_evidence": {
      "passed": true,
      "warn": false,
      "evidence_count": 0,
      "detail": "no semantic evidence warnings"
    }
  },
  "overall": "pass",
  "encoder": "h264_videotoolbox",
  "render_time_sec": 45.2
}
```

### result.json 完整示例

```json
{
  "schema_version": "1.0",
  "ok": true,
  "module_name": "17-render",
  "module_version": "0.1.0",
  "run_id": "run_20260222_001",
  "attempt": 1,
  "inputs_hash": "sha256:abc123...",
  "outputs": [
    { "role": "final_video", "path": "final.mp4", "sha256": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2" },
    { "role": "qc_report", "path": "qc-report.json", "sha256": "f6e5d4c3b2a1f6e5d4c3b2a1f6e5d4c3b2a1f6e5d4c3b2a1f6e5d4c3b2a1f6e5" }
  ],
  "metrics": {
    "input_video_duration_sec": 120.0,
    "input_audio_duration_sec": 118.5,
    "output_duration_sec": 120.0,
    "duration_drift_sec": 0.0,
    "output_resolution": "1920x1080",
    "output_fps": 30,
    "video_bitrate_kbps": 8000,
    "audio_bitrate_kbps": 192,
    "file_size_bytes": 15000000,
    "render_time_sec": 45.2,
    "hwaccel_used": true,
    "loudness_lufs": -14.2,
    "true_peak_dbtp": -1.5,
    "qc_overall": "pass"
  },
  "provenance": {
    "tool_versions": { "ffmpeg": "7.x", "ffprobe": "7.x" },
    "contracts_version": "1.0",
    "hostname": "mac-m1"
  },
  "error": null,
  "processing_time_sec": 50.0
}
```

---

## 四、文件落盘位置

```
runs/<run-id>/
├── artifacts/
│   └── 17-render/              # = output-dir
│       ├── result.json         # 模块结果信封
│       ├── final.mp4           # 最终输出视频
│       └── qc-report.json     # QC 检测报告
└── logs/
    └── 17-render/
        └── run.log             # 模块运行日志（含 FFmpeg stderr）
```

- result.json 中 outputs[].path 为**相对于 output-dir 的路径**
- 输入文件不复制到 output-dir

---

## 五、执行流程（步骤化）

```
Step 1: 校验 input-manifest
  - schema 校验（validate_manifest）
  - 校验 module_name == "17-render"
  - 校验 inputs 包含 role=proxy_video 和 role=voiceover_audio
  - 校验两个输入文件存在
Step 2: 磁盘空间预检
  - 剩余 ≥ (video_size + audio_size) × 3
Step 3: FFprobe 探测输入文件
  - 视频：编码、分辨率、帧率、时长
  - 音频：编码、时长、采样率、声道数
Step 4: 计算输出参数
  - 解析 output_resolution → 宽×高（"1080p" → 1920x1080）
  - 若 allow_upscale=false 且源分辨率 < 目标 → 使用源分辨率，记录 metrics.upscaled=false
  - 若 allow_upscale=true（默认）→ 始终缩放到目标分辨率，记录 metrics.upscaled=(源<目标)
  - 确定 video_bitrate、audio_bitrate
Step 5: FFmpeg 渲染
  - 合成视频 + 音频为单一 MP4
  - 视频：缩放到目标分辨率 + 目标帧率 + -fps_mode cfr
  - 音频：wav → AAC 编码
  - 音频时长适配：
    - 若 audio 短于 video → pad 静音到视频时长
    - 若 audio 长于 video → 截断到视频时长
  - EDL 模式下（有 `edl_timeline` 输入）使用 trim + setpts + concat 拼接视频
    - 读取 EDL 中 `transition.type`（如 dissolve/fade）但当前不执行特效滤镜
    - 所有片段按 concat 直拼，等效为 cut
  - 硬件加速尝试 → 失败回退 libx264
Step 6: 响度标准化（可选但建议）
  - 若 FFmpeg 的 loudnorm 滤镜可用，在渲染时做一遍标准化
  - 占位版简化：先渲染，QC 阶段测量响度，不做自动修正
Step 7: QC 检测
  - 可播放性：FFprobe 能读取视频流和音频流
  - 时长偏差：|output_duration - input_video_duration| ≤ input_video_duration × 30%
  - 响度测量：loudnorm 滤镜（measure-only 模式）读取 integrated LUFS / true peak dBTP / LRA
  - EDL 可用时追加 clip diversity 检测（WARN-only，不影响 overall pass/fail）
  - 判定：所有检测通过 → "pass"；有失败 → "fail" + 详情
Step 8: 写入 qc-report.json
Step 9: 计算所有产物 sha256
Step 10: 写入 result.json（通过 core.result.write_result 原子写入 + schema 校验）
```

### 音频时长适配策略

**核心原则：输出时长始终以视频为准**（不使用 `-shortest`，避免截断视频）。

| 场景 | 处理 |
|------|------|
| audio ≤ video | 用 `-af "apad=whole_dur={video_duration}"` 补静音到视频时长 |
| audio > video | 用 `-af "atrim=end={video_duration}"` 截断到视频时长 |

> 占位版统一用 `-t {video_duration}` 限制输出总时长 = 视频时长，配合 `apad`/`atrim` 保证音视频同步。
> 完整版中时长适配由 EDL 时间线精确控制。

### 幂等 / resume 策略

| 场景 | 行为 |
|------|------|
| 首次运行 | 正常执行全部步骤 |
| `--resume` | 检查 final.mp4 是否存在且 FFprobe 可读 → 存在则仅重跑 QC |
| `--force` | 删除 output-dir 下已有产物，重新执行全部步骤 |
| attempt > 1 | 由 jobctl 指定不同 `--output-dir`（含 attempt 标识），模块本身不感知 attempt 目录策略 |

---

## 六、失败分类与返回码

| 错误场景 | error.code | error.tier | 退出码 | 处理 |
|---------|------------|------------|--------|------|
| 输入文件不存在 | `RENDER_INPUT_NOT_FOUND` | unrecoverable | 30 | 终止 |
| 输入文件不可读/损坏 | `RENDER_INPUT_CORRUPT` | unrecoverable | 30 | 终止 |
| 磁盘空间不足 | `RENDER_DISK_FULL` | retryable | 10 | 重试（用户释放空间后） |
| FFmpeg 渲染失败 | `RENDER_FFMPEG_FAILED` | retryable | 10 | 重试（回退软编码） |
| QC 不通过 | `RENDER_QC_FAILED` | unrecoverable | 30 | result.ok=false，记录 QC 详情，需人工检查/改参后重跑 |
| Schema 校验失败（输入） | `RENDER_INVALID_MANIFEST` | unrecoverable | 30 | 终止 |
| **不报错的降级场景** | | | **退出码 0** | |
| 硬件加速不可用 | — | — | 0 | 静默回退 libx264，记入 metrics.hwaccel_used |
| 源分辨率低于目标 + allow_upscale=false | — | — | 0 | 使用源分辨率，记入 metrics.upscaled=false |

### 错误信封详情规范

每个错误码必须写入 `result.json.error`，且 `exit code 与 error.tier 一致`（10=retryable, 30=unrecoverable）：

| error.code | error.message 模板 | error.details 必含字段 |
|------------|-------------------|----------------------|
| `RENDER_INPUT_NOT_FOUND` | `"Input file not found: {path}"` | `{"role": "...", "path": "..."}` |
| `RENDER_INPUT_CORRUPT` | `"Input file corrupt or unreadable: {path}"` | `{"role": "...", "stderr": "..."}` |
| `RENDER_DISK_FULL` | `"Insufficient disk space"` | `{"required_mb": N, "available_mb": N}` |
| `RENDER_FFMPEG_FAILED` | `"FFmpeg render failed (exit {code})"` | `{"return_code": N, "stderr": "...", "ffmpeg_cmd": "..."}` |
| `RENDER_QC_FAILED` | `"QC checks failed: {failed_items}"` | `{"qc_report_path": "qc-report.json", "failed_checks": ["loudness", ...]}` |
| `RENDER_INVALID_MANIFEST` | `"Manifest validation failed: {reason}"` | `{"validation_error": "..."}` |

### QC 失败的特殊处理

QC 不通过时，`result.json` 依然生成，但 `ok: false`，错误信封包含 QC 详情。
最终视频 `final.mp4` 保留（不删除），允许人工检查。
Gate G-Render 读取 QC 结果决定是否放行。

---

## 七、FFmpeg 命令模板

### 渲染（Mac，硬件加速）

```bash
ffmpeg -i <proxy_video> -i <voiceover_audio> \
  -map 0:v:0 -map 1:a:0 \
  -vf "scale={width}:{height}:flags=lanczos" \
  -af "{apad_or_atrim}" \
  -r {output_fps} -fps_mode cfr \
  -t {video_duration} \
  -c:v h264_videotoolbox -b:v {video_bitrate}k \
  -pix_fmt yuv420p \
  -c:a aac -b:a {audio_bitrate}k -ar 48000 -ac 2 \
  -movflags +faststart \
  -y <output_dir>/final.mp4
```

> `-af` 动态选择：audio ≤ video → `apad=whole_dur={video_duration}`；audio > video → `atrim=end={video_duration}`
> `-t {video_duration}` 保证输出时长 = 视频时长
> `-ar 48000` 对齐 YouTube 推荐采样率

### 渲染（回退，软编码）

```bash
ffmpeg -i <proxy_video> -i <voiceover_audio> \
  -map 0:v:0 -map 1:a:0 \
  -vf "scale={width}:{height}:flags=lanczos" \
  -af "{apad_or_atrim}" \
  -r {output_fps} -fps_mode cfr \
  -t {video_duration} \
  -c:v libx264 -preset medium -b:v {video_bitrate}k \
  -pix_fmt yuv420p \
  -c:a aac -b:a {audio_bitrate}k -ar 48000 -ac 2 \
  -movflags +faststart \
  -y <output_dir>/final.mp4
```

### 响度测量（loudnorm measure-only 模式）

```bash
ffmpeg -i <final.mp4> \
  -af "loudnorm=I=-14:TP=-1:LRA=11:print_format=json" \
  -f null - 2>&1
```

解析 stderr 末尾的 JSON 块，提取 `input_i`（integrated LUFS）、`input_tp`（true peak dBTP）、`input_lra`（LRA）。

> **Oracle #2 修复**：使用 `loudnorm` 而非 `ebur128`，确保 true peak 测量口径与门禁阈值（dBTP）一致。

### 可播放性检测

```bash
ffprobe -v quiet -print_format json -show_streams <final.mp4>
```

验证返回的 streams 中至少包含一条 video 和一条 audio。

---

## 八、模块内部结构

```
modules/17-render/
├── run.py              # CLI 入口（统一协议）
├── __init__.py
├── lib/
│   ├── __init__.py
│   ├── probe.py        # FFprobe 输入探测（复用通用逻辑，但不依赖 ingest 的 probe）
│   ├── compose.py      # FFmpeg 渲染命令构建与执行
│   └── qc.py           # QC 检测（可播放性 / 时长 / 响度）
├── module.yaml         # 模块元数据
└── tests/
    ├── test_compose.py
    └── test_qc.py
```

### module.yaml

```yaml
name: 17-render
version: 0.1.0
stage: P4
type: cli
description: 渲染输出（占位版：proxy + wav → final.mp4）
runtime: local
dependencies:
  external:
    - ffmpeg >= 6.0
    - ffprobe >= 6.0
  python: []
inputs:
  - role: proxy_video
  - role: voiceover_audio
outputs:
  - role: final_video
  - role: qc_report
```

---

## 九、core 库集成

| 核心功能 | 使用的 core 模块 | 说明 |
|---------|-----------------|------|
| 读取并校验 input-manifest | `core.schema.validate_manifest` | 入口校验 |
| 写入 result.json | `core.result.write_result` | 原子写入 + schema 校验 |
| 文件 SHA256 | `core.hashing.file_sha256` | 产物指纹 |
| 统一日志 | `core.log` | 日志格式 |
| 路径约定 | `core.paths.get_run_dir` / `get_artifacts_dir` | 目录定位 |

**不使用**: `core.job` — 模块不读写 job.json（单点写入原则）

---

## 十、测试策略

### 集成测试（需要 FFmpeg）

| 测试 | 覆盖 |
|------|------|
| proxy.mp4 + sine wav → final.mp4 + qc-report.json | 黄金路径 |
| 音频短于视频 → pad 静音 | 时长适配 |
| 音频长于视频 → 截断 | 时长适配 |
| 低分辨率源 + allow_upscale=false → 使用源分辨率 | 降级路径 |
| 低分辨率源 + allow_upscale=true → upscale 到目标 | 默认行为 |
| 损坏输入文件 → exit 30 + 错误信封 | 错误路径 |
| `--resume` 已有 final.mp4 → 仅重跑 QC | 幂等性 |
| `--force` → 全部重新渲染 | 幂等性 |
| QC 响度不达标 → ok=false + qc 详情 | QC 失败 |

### jobctl 集成测试

```
jobctl init → 00-media-ingest → merge-result → checkpoint G-Ingest
  → (mock script + tts)
  → 17-render → merge-result → validate → checkpoint G-Render
```

---

## 十一、与完整版的演进路径

占位版完成后，完整版（v1.0）需增加：

1. **EDL 输入**：接收 ⑪ 的 EDL JSON，按时间线裁切拼接视频片段
2. **多轨混音**：旁白 + 原声 + 音效，按 ⑬ 的混音配置做 ducking
3. **字幕烧入**：SRT → FFmpeg subtitles 滤镜
4. **转场效果**：xfade 滤镜（v2 考虑分段渲染）
5. **完整 QC**：黑帧检测（blackdetect）+ 静音检测（silencedetect）+ 削波检测
6. **响度标准化**：双遍 loudnorm（first pass 测量 + second pass 标准化）
7. **多分辨率输出**：1080p / 720p / 480p 并行渲染

占位版的 `lib/compose.py` 接口设计应预留扩展点（如 `build_filter_graph()` 返回滤镜链列表），便于完整版扩展而不重写。

---

## 十二、Oracle 审核记录

| # | 严重度 | 问题 | 处理 |
|---|--------|------|------|
| 1 | CRITICAL | QC 失败定为 retryable，占位版无自动修复会无效重试 | ✅ 改为 unrecoverable + exit 30 |
| 2 | MAJOR | 响度测量用 ebur128 的 Peak 不可靠（非 dBTP） | ✅ 改为 loudnorm measure-only 模式，标注 measured_by |
| 3 | MAJOR | `-shortest` 会截断视频 | ✅ 去掉 `-shortest`，改为 apad/atrim + `-t {video_duration}` |
| 4 | MAJOR | inputs path 与 schema 约定不一致 | ✅ 统一为相对 `runs/<run-id>/` |
| 5 | MAJOR | attempt>1 覆盖写入与审计需求冲突 | ✅ 改为由 jobctl 指定不同 output-dir |
| 6 | MAJOR | output_resolution 自动降级语义不清 | ✅ 新增 allow_upscale 参数，默认 true |
| 7 | MAJOR | 错误码缺少 error.message/details 模板 | ✅ 补充完整错误信封详情表 |
| 8 | MINOR | inputs 按 index 查找不稳健 | ✅ 改为按 role 查找 |
| 9 | MINOR | sha256 示例用 `...` 不符合 schema pattern | ✅ 改为 64 位 hex 示例 |

### 采纳的额外建议
- qc-report.json 增加 `measured_by` 字段标注测量方法
- 音频输出采样率改为 48kHz（YouTube 推荐）

---

## 附录 十三: Sintel 出片修复记录

### Fix C: 增加片段多样性告警质检
**问题背景**: Sintel 出片出现镜头窗口过于集中的问题，基础 QC 全绿但画面重复感明显，缺少可观测指标。
**修复方案**: 新增 `_check_clip_diversity`，基于 EDL video 轨计算 `source_span_pct`、`unique_windows`、`max_window_pct`，并以 WARN-only 形式写入 `qc-report.json`。
**影响文件**: `lib/qc.py` - `_check_clip_diversity()`、`run_qc()`
**行为变更**:
- 之前: QC 仅覆盖 playable/duration/loudness，无法量化素材分布, 之后: 增加 clip_diversity 指标用于监测画面重复风险
- 之前: 缺少 EDL 维度的质检输出, 之后: `run_qc(edl_data=...)` 时自动附加多样性检查结果
- 之前: 这类问题只能人工主观发现, 之后: 先以告警方式暴露，不阻断渲染

### Fix D: 增加结尾覆盖硬质检
**问题背景**: Render 的时长质检以 EDL 时长为参照时，若 EDL 自身已经截断尾段，渲染仍可能“技术全绿但故事没讲完”。
**修复方案**: 新增 `_check_ending_coverage`，直接读取 EDL validation 中的 `trailing_source_gap_sec` / `max_source_gap_sec` / `source_end_sec`，当尾段缺失或全局 source gap 过大时直接判失败。
**影响文件**: `lib/qc.py` - `_check_ending_coverage()`、`run_qc()`
**行为变更**:
- 之前: Render 只能证明“按照当前 EDL 渲染成功”, 之后: Render 还能阻断“EDL 本身漏了尾段”的假通过
- 之前: 结尾缺失依赖人工看片发现, 之后: QC 报告直接暴露并阻断 gate

### Fix E: EDL 转场统一降级为切
**问题背景**: Sintel 渲染链路中，EDL 存在 dissolve/fade 标记，但当前渲染实现未具备稳定特效拼接，导致行为预期不一致。
**修复方案**: 在 EDL 渲染路径中仅保留剪裁与拼接，读取转场字段但不应用转场效果，统一按 concat cut 输出。
**影响文件**: `lib/compose.py` - `load_edl_clips()`、`render_video_edl()`
**行为变更**:
- 之前: 规格语义容易被理解为 EDL 转场会被执行, 之后: 明确转场字段当前仅被读取，渲染时不生效
- 之前: dissolve/fade 可能被误判为已实现, 之后: 输出结果稳定为 cut 拼接行为
- 之前: 转场能力边界不清, 之后: 将过渡效果实现责任显式留在后续版本
