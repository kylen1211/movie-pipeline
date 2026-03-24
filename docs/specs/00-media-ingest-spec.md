# ⓪ 素材导入（00-media-ingest）— 实现规格

> 版本: 0.2 | 状态: Oracle 审核通过（已修订） | 作者: Jimi

---

## 一、模块概要

| 项 | 说明 |
|----|------|
| 模块名 | `00-media-ingest` |
| 类型 | CLI 模块 |
| 阶段 | P0 |
| 职责 | 验证输入文件 → FFprobe 探测 → 转码代理文件 → 分离音频 → 输出元数据 JSON + result.json |
| 入口 | `modules/00-media-ingest/run.py` |

---

## 二、CLI 参数定义

严格遵循架构统一接口，**不添加模块专有 CLI 参数**：

```bash
python modules/00-media-ingest/run.py \
  --input-manifest <path/to/input-manifest.json> \
  --output-dir <path/to/output/> \
  --run-id <run-id> \
  [--resume]    # 从上次中断处继续（跳过已完成产物）
  [--force]     # 忽略已有产物强制重跑
```

> **Oracle #2 修复**：移除 `--no-hwaccel`、`--proxy-height`、`--target-fps`，全部由 input-manifest.params 传入。

### input-manifest 特有字段

```json
{
  "schema_version": "1.0",
  "module_name": "00-media-ingest",
  "module_version": "0.1.0",
  "run_id": "run_20260222_001",
  "attempt": 1,
  "params": {
    "source_type": "purchased",
    "right_basis": "fair_use_commentary",
    "source_url": null,
    "license_note": null,
    "risk_hint": null,
    "proxy_height": 720,
    "target_fps": 25,
    "max_duration_min": 40,
    "no_hwaccel": false
  },
  "inputs": [
    {
      "role": "source_video",
      "path": "/absolute/path/to/movie.mp4",
      "sha256": "a1b2c3d4..."
    }
  ]
}
```

**必填 params**：
- `source_type`（枚举：purchased / ripped / downloaded / provided）
- `right_basis`（枚举：personal_copy / fair_use_commentary / license / unknown）

**可选 params（有默认值）**：
- `proxy_height`（默认 720）
- `target_fps`（默认 25）
- `max_duration_min`（默认 40）
- `no_hwaccel`（默认 false）

**inputs 必须包含**：
- `role: source_video` — 原始电影文件**绝对路径**，sha256 可选（有则做完整性校验）

> **Oracle #3 修复**：明确 inputs[0] 必须有 path，sha256 用于完整性校验（有则校验，无则跳过）。

---

## 三、输入 / 输出 Schema 字段

### 输入

| 角色 | 字段 | 必填 | 说明 |
|------|------|------|------|
| `source_video` | inputs[0] | ✅ | 原始电影文件绝对路径 + 可选 sha256 |

### 输出产物（写入 output-dir）

| 角色 | 文件名 | 格式 | 说明 |
|------|--------|------|------|
| `proxy_video` | `proxy.mp4` | H.264, yuv420p, 720p, 25fps, CFR | 代理视频文件 |
| `source_audio` | `audio.wav` | PCM 16-bit, 44.1kHz, mono | 分离音频（无音轨时不生成） |
| `media_metadata` | `metadata.json` | JSON | 媒体元数据（详见下方） |

> **注意**：`result.json` 始终写入 output-dir，是模块输出的核心信封，必须通过 `module-result.schema.json` 校验。

### metadata.json 结构

```json
{
  "source": {
    "path": "/path/to/movie.mp4",
    "sha256": "abc123...",
    "container": "matroska",
    "duration_sec": 5400.0,
    "file_size_bytes": 4294967296
  },
  "video": {
    "codec": "hevc",
    "width": 1920,
    "height": 1080,
    "fps": 23.976,
    "fps_mode": "vfr",
    "color_space": "bt709",
    "color_primaries": "bt709",
    "color_transfer": "bt709",
    "bit_depth": 8,
    "hdr": false,
    "hdr_format": null
  },
  "audio": {
    "tracks": [
      {
        "index": 0,
        "codec": "aac",
        "language": "eng",
        "channels": 6,
        "sample_rate": 48000,
        "is_default": true,
        "is_commentary": false
      }
    ],
    "selected_track": 0,
    "selection_reason": "default disposition, non-commentary, eng"
  },
  "proxy": {
    "path": "proxy.mp4",
    "sha256": "def456...",
    "width": 1280,
    "height": 720,
    "fps": 25,
    "fps_mode": "cfr",
    "duration_sec": 5400.1,
    "duration_drift_sec": 0.1,
    "codec": "h264",
    "pix_fmt": "yuv420p",
    "hwaccel_used": true
  },
  "audio_extracted": {
    "path": "audio.wav",
    "sha256": "ghi789...",
    "duration_sec": 5400.0,
    "sample_rate": 44100,
    "channels": 1,
    "bit_depth": 16
  },
  "rights": {
    "source_type": "purchased",
    "right_basis": "fair_use_commentary",
    "source_url": null,
    "license_note": null,
    "risk_hint": null
  },
  "quality_flags": {
    "low_res": false,
    "vfr_source": true,
    "audio_available": true,
    "hdr_source": false
  }
}
```

> 无音轨时 `audio_extracted` 为 `null`。

### result.json 完整示例

```json
{
  "schema_version": "1.0",
  "ok": true,
  "module_name": "00-media-ingest",
  "module_version": "0.1.0",
  "run_id": "run_20260222_001",
  "attempt": 1,
  "inputs_hash": "sha256:abc123...",
  "outputs": [
    { "role": "proxy_video", "path": "proxy.mp4", "sha256": "..." },
    { "role": "source_audio", "path": "audio.wav", "sha256": "..." },
    { "role": "media_metadata", "path": "metadata.json", "sha256": "..." }
  ],
  "metrics": {
    "source_duration_sec": 5400.0,
    "proxy_duration_sec": 5400.1,
    "duration_drift_sec": 0.1,
    "source_resolution": "1920x1080",
    "proxy_resolution": "1280x720",
    "transcode_time_sec": 120.5,
    "hwaccel_used": true,
    "audio_track_count": 1,
    "selected_audio_track": 0,
    "vfr_detected": true
  },
  "provenance": {
    "tool_versions": { "ffmpeg": "7.x", "ffprobe": "7.x" },
    "contracts_version": "1.0",
    "hostname": "mac-m1"
  },
  "error": null,
  "processing_time_sec": 120.5
}
```

> 无音轨时 outputs 不含 `source_audio` 条目。

---

## 四、文件落盘位置

```
runs/<run-id>/
├── artifacts/
│   └── 00-media-ingest/          # = output-dir
│       ├── result.json           # 模块结果信封（核心，必须通过 schema 校验）
│       ├── proxy.mp4             # 代理视频
│       ├── audio.wav             # 分离音频（无音轨时不生成）
│       └── metadata.json         # 媒体元数据
└── logs/
    └── 00-media-ingest/
        └── run.log               # 模块运行日志（含 FFmpeg stderr）
```

- result.json 中的 outputs[].path 为**相对于 output-dir 的路径**（即 `proxy.mp4` 而非完整路径）
- 原始视频不复制，仅在 metadata.json 中记录绝对路径 + sha256

---

## 五、执行流程（步骤化）

```
Step 1: 校验 input-manifest
  - schema 校验（validate_manifest）
  - inputs[0].role == "source_video"
  - inputs[0].path 文件存在性
  - 若 inputs[0].sha256 存在 → 校验匹配
Step 2: 磁盘空间预检
  - 剩余 ≥ 源文件大小 × 3
Step 3: FFprobe 探测源文件
  - 容器/编码/帧率/fps_mode/音轨/色彩空间/HDR标记
Step 4: 门控预检（基于源文件属性）
  - 文件完整性（FFprobe 无 error/corrupt 字样）
  - 源文件时长 ≤ max_duration_min（基于源，非代理）
  - 源文件分辨率 ≥ 480p（基于源高度，≥ 480px）
    → 低于则设 quality_flags.low_res = true，exit 0 继续
Step 5: 转码代理文件
  - 若 no_hwaccel=false → 先尝试 VideoToolbox / VAAPI
  - 硬件加速失败 → 静默回退 libx264
  - 显式指定 -fps_mode cfr 保证 CFR 输出
Step 6: 分离音频
  - 音轨选择算法（见下方）
  - 无音频流 → 设 quality_flags.audio_available = false，跳过本步，exit 0
Step 7: 校验产出
  - 代理文件 FFprobe 可解码
  - 代理时长 vs 源时长偏差 ≤ 0.5s（基于 FFprobe duration 对比）
Step 8: 写入 metadata.json
Step 9: 计算所有产物 sha256
Step 10: 写入 result.json（通过 core.result.write_result 原子写入 + schema 校验）
```

> **Oracle #5 修复**：门控预检明确标注"基于源文件属性"而非代理文件。

### 音轨选择算法

> **Oracle 开放问题 #2 采纳**

优先级排序（从高到低）：
1. `disposition.default == 1` 且非评论轨
2. 声道数最多的非评论轨
3. 若全部为评论轨 → 取 index 最小的 + 输出 warning
4. 若无任何音轨 → 跳过音频分离，设 `audio_available: false`

在 metadata.json 中记录 `selected_track` 和 `selection_reason`。

### 幂等 / resume 策略

> **Oracle #9 修复**：v1 简化为"产物存在性 + FFprobe 可读"，不引入 `.progress.json`。

| 场景 | 行为 |
|------|------|
| 首次运行 | 正常执行全部步骤 |
| `--resume` | 检查各产物文件是否存在且 FFprobe 可读 → 存在则跳过对应步骤 |
| `--force` | 删除 output-dir 下已有产物，重新执行全部步骤 |
| `inputs_hash` 匹配 | 编排层判断可复用（模块本身不判断） |
| attempt > 1 | 产物覆盖写入同一目录（v1 简化） |

**幂等保证**：同一输入 + 同一参数 → 同一产出。FFmpeg 转码结果由参数决定，天然幂等。

---

## 六、失败分类与返回码

| 错误场景 | error.code | error.tier | 退出码 | 处理 |
|---------|------------|------------|--------|------|
| 输入文件不存在 | `INGEST_FILE_NOT_FOUND` | unrecoverable | 30 | 终止 |
| 文件损坏（FFprobe 报错） | `INGEST_FILE_CORRUPT` | unrecoverable | 30 | 终止 |
| SHA256 不匹配 | `INGEST_HASH_MISMATCH` | unrecoverable | 30 | 终止 |
| 时长超限 | `INGEST_DURATION_EXCEEDED` | unrecoverable | 30 | 终止，提示裁剪 |
| 磁盘空间不足 | `INGEST_DISK_FULL` | retryable | 10 | 重试（用户释放空间后），error.details 含 required/available |
| 转码失败（FFmpeg 非零退出） | `INGEST_TRANSCODE_FAILED` | retryable | 10 | 重试（回退软编码） |
| 代理时长偏差 > 0.5s | `INGEST_DURATION_DRIFT` | retryable | 10 | 以 sw + `-fps_mode cfr` 重试一次，仍失败则 30 |
| Schema 校验失败（输入） | `INGEST_INVALID_MANIFEST` | unrecoverable | 30 | 终止 |
| **不报错的降级场景** | | | **退出码 0** | |
| 硬件加速不可用 | — | — | 0 | 静默回退 libx264，记入 metrics.hwaccel_used |
| 源分辨率低于 480p | — | — | 0 | 设 quality_flags.low_res = true，记入 metrics |
| 无音频流 | — | — | 0 | 设 quality_flags.audio_available = false，outputs 不含 audio |
| HDR 源 | — | — | 0 | 设 quality_flags.hdr_source = true，记入 metadata |

> **Oracle #4 修复**：低分辨率/无音频是 exit 0 + quality_flags 标记（非 exit 20）。Gate G-Ingest 读 quality_flags 决定降级。
> **Oracle #8 修复**：INGEST_DISK_FULL 改为 retryable (exit 10)，附带空间信息。

---

## 七、FFmpeg 命令模板

### 探测

```bash
ffprobe -v quiet -print_format json -show_format -show_streams <input>
```

### 转码代理文件（Mac，硬件加速）

```bash
ffmpeg -i <input> \
  -map 0:v:0 \
  -vf "scale=-2:{proxy_height}" \
  -r {target_fps} -fps_mode cfr \
  -c:v h264_videotoolbox -b:v 2000k \
  -pix_fmt yuv420p \
  -movflags +faststart \
  -y <output_dir>/proxy.mp4
```

### 转码代理文件（回退，软编码）

```bash
ffmpeg -i <input> \
  -map 0:v:0 \
  -vf "scale=-2:{proxy_height}" \
  -r {target_fps} -fps_mode cfr \
  -c:v libx264 -preset medium -crf 23 \
  -pix_fmt yuv420p \
  -movflags +faststart \
  -y <output_dir>/proxy.mp4
```

### 音频分离

```bash
ffmpeg -i <input> \
  -map 0:a:{selected_track_index} \
  -c:a pcm_s16le -ar 44100 -ac 1 \
  -y <output_dir>/audio.wav
```

> **Oracle #6 修复**：
> - 添加 `-fps_mode cfr` 显式保证 CFR 输出
> - 添加 `-pix_fmt yuv420p` 保证兼容性
> - 添加 `-map 0:v:0` 明确选取第一条视频流
> - **移除** `-colorspace/-color_primaries/-color_trc bt709` 硬编码（v1 不强制覆盖色彩元数据）

---

## 八、HDR 处理策略（v1）

> **Oracle 开放问题 #1 采纳**

- **检测**：通过 FFprobe 的 `color_transfer`（`smpte2084` / `arib-std-b67`）和 `color_primaries`（`bt2020`）判断
- **不做 tone-mapping**：v1 不引入 zscale/tonemap 滤镜
- **不强制写 bt709 元数据**：避免 SDR 显示器上的色彩异常
- **标记**：`quality_flags.hdr_source = true`，`metadata.video.hdr = true`，`metadata.video.hdr_format = "HDR10" | "HLG" | null`
- **下游通知**：门禁报告中高亮 HDR 标记，用户在 APPROVE 时决定是否继续

---

## 九、VFR 处理策略（v1）

> **Oracle 开放问题 #3 采纳**

- 转码命令始终使用 `-fps_mode cfr`（不仅仅是 `-r 25`）
- 校验：`abs(proxy_duration - source_duration) ≤ 0.5s`
- 超阈值处理流程：
  1. 首次转码超阈值 → 改用 sw 编码 + `-fps_mode cfr` 重试（exit 10）
  2. 重试仍超阈值 → exit 30（unrecoverable），记录两次的偏差值

---

## 十、模块内部结构

```
modules/00-media-ingest/
├── run.py              # CLI 入口（统一协议）
├── __init__.py
├── lib/
│   ├── __init__.py
│   ├── probe.py        # FFprobe 封装（探测 + 解析 + HDR/VFR 检测）
│   ├── transcode.py    # FFmpeg 转码封装（代理 + 音频分离 + 硬件回退）
│   ├── validate.py     # 门控预检 + 产出校验
│   └── metadata.py     # metadata.json 构建
├── module.yaml         # 模块元数据
└── tests/
    ├── test_probe.py
    ├── test_transcode.py
    └── test_validate.py
```

### module.yaml

```yaml
name: 00-media-ingest
version: 0.1.0
stage: P0
type: cli
description: 素材导入与标准化
runtime: local
dependencies:
  external:
    - ffmpeg >= 6.0
    - ffprobe >= 6.0
  python: []
inputs:
  - role: source_video
outputs:
  - role: proxy_video
  - role: source_audio
  - role: media_metadata
```

---

## 十一、core 库集成

| 核心功能 | 使用的 core 模块 | 说明 |
|---------|-----------------|------|
| 读取并校验 input-manifest | `core.schema.validate_manifest` | 入口校验 |
| 写入 result.json | `core.result.write_result` | 原子写入 + module-result.schema.json 校验 |
| 文件 SHA256 | `core.hashing.file_sha256` | 产物/输入指纹 |
| 统一日志 | `core.log` | 日志格式 |
| 路径约定 | `core.paths.get_run_dir` / `get_artifacts_dir` | 目录定位 |

**不使用**: `core.job` — 模块不读写 job.json（单点写入原则）

---

## 十二、测试策略

### 单元测试

| 测试 | 覆盖 |
|------|------|
| `test_probe.py` | FFprobe JSON 解析、VFR 检测、HDR 检测、音轨选择算法 |
| `test_transcode.py` | FFmpeg 命令构建（hw/sw）、参数组装、-fps_mode cfr 确认 |
| `test_validate.py` | 门控检查（时长/分辨率/磁盘/时长偏差）、源 vs 代理区分 |

### 集成测试（需要 FFmpeg）

| 测试 | 覆盖 |
|------|------|
| 正常 MP4 → proxy + audio + metadata + result.json | 黄金路径 |
| 无音频流 → 跳过 audio，quality_flags.audio_available=false | 降级路径 |
| 低分辨率（240p）→ quality_flags.low_res=true | 降级路径 |
| 损坏文件 → exit 30 + 错误信封 | 错误路径 |
| `--resume` 已有产物时跳过 | 幂等性 |
| `--force` 清除已有产物重新执行 | 幂等性 |

---

## 十三、Oracle 审核记录

| # | 严重度 | 问题 | 处理 |
|---|--------|------|------|
| 1 | CRITICAL | result.json 与 schema 校验路径缺失 | ✅ 补充完整 result.json 示例 + 校验说明 |
| 2 | CRITICAL | CLI 新增参数破坏统一接口 | ✅ 移除，全部改为 manifest.params |
| 3 | CRITICAL | input-manifest 源文件路径不明确 | ✅ 明确 inputs[0] 必须有 path + 可选 sha256 |
| 4 | MAJOR | 退出码 20 与降级语义冲突 | ✅ 明确 low_res/no_audio 是 exit 0 + flags |
| 5 | MAJOR | Gate 检查基于源还是代理不清 | ✅ 明确"基于源文件属性" |
| 6 | MAJOR | FFmpeg 缺 -fps_mode cfr | ✅ 所有转码命令补充 |
| 7 | MAJOR | 音轨选择逻辑不确定 | ✅ 定义优先级排序算法 |
| 8 | MINOR | DISK_FULL 应为 retryable | ✅ 改为 exit 10 |
| 9 | MINOR | .progress.json 对 v1 过重 | ✅ 简化为产物存在性检查 |

### 采纳的建议
- 补充 `-pix_fmt yuv420p` 和 `-movflags +faststart`
- 补充 `-map 0:v:0` 明确视频流选取
- metadata.json 补充色彩三元组 + HDR format 字段
- result.json metrics 补充 selected_audio_track

### 开放问题决议
1. **HDR**：检测 + 标记，不 tone-map，不强写 bt709 → ✅
2. **多音轨**：disposition.default → 声道数最多 → index 最小 → warning → ✅
3. **VFR**：`-fps_mode cfr` + ≤0.5s + sw 重试 + 30 → ✅
4. **source_type/right_basis**：input-manifest.params，模块透传到 metadata → ✅
