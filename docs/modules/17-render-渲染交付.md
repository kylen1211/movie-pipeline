# ⑰ 渲染交付（Final Render & Delivery）

> 难度：🟡 中等 | 阶段：发布（决定触达） | 依赖：⑪⑩⑫⑬⑭ | 被依赖：⑱

## 模块定位

本模块在原始 16 模块规划中缺失，由 Oracle 评估后标记为必要模块。它是流水线中将所有制作产物汇聚为最终可交付文件的唯一出口：消费⑪的 EDL 时间线（接口契约 4.3）、⑩处理后的视频片段、⑫的音频文件、⑬的混音配置和⑭的字幕文件，通过 FFmpeg 执行最终拼接、混音和字幕烧入，输出符合 YouTube 上传规格的 MP4 文件，并执行硬性质量检查（QC，Quality Control）。没有本模块，所有上游产物都无法转化为可发布的成品。

## 输入 / 输出

| 方向 | 内容 | 格式 |
|------|------|------|
| 输入 | EDL 时间线（EDL Timeline） | JSON（来自⑪，接口契约 4.3，含素材引用/in-out/转场/旁白对齐点） |
| 输入 | 处理后视频片段 | MP4（来自⑩，按 EDL 中的素材 ID 引用） |
| 输入 | 配音音频文件 | WAV（来自⑫，旁白轨道） |
| 输入 | 音频混合配置 | JSON + WAV（来自⑬，含原声轨道和混音参数） |
| 输入 | 字幕文件 | SRT（来自⑭，用于硬字幕烧入） |
| 输出 | 最终 MP4 文件 | MP4（H.264/AAC，1080p，30fps，符合 YouTube 规格） |
| 输出 | QC 报告 | JSON（含各项检测指标的测量值和通过/失败状态） |

## 难度分层

| 层级 | 描述 | 自动化可行性 | 当前实现等级 |
|------|------|-------------|------------|
| **基础层** | FFmpeg 按 EDL 拼接视频片段、混合音频轨道、烧入字幕，输出标准 MP4 | ✅ FFmpeg 命令行流水线可完全自动化，参数固定 | ✅ 已覆盖 |
| **进阶层** | 硬件加速优化（VideoToolbox）+ 多分辨率输出（1080p/720p/480p） | ⚠️ VideoToolbox 配置需要针对 macOS 环境调优，多分辨率输出需要并行渲染管理 | ⚠️ 部分覆盖 |
| **专业层** | 专业调色（color grading）+ HDR 输出（High Dynamic Range） | ❌ v1 不需要，属于专业后期制作范畴 | ❌ 未覆盖 |

## 隐含子能力（实现时易漏）

> 来源：Oracle 评估反馈

- YouTube 规格编码参数（YouTube encoding spec）：输出文件必须严格符合 YouTube 推荐规格：视频编码 H.264（libx264 或 VideoToolbox），音频编码 AAC，分辨率 1920×1080（1080p），帧率 30fps，响度 -14 LUFS，峰值 ≤ -1dBTP，容器格式 MP4。任何参数偏差都可能导致 YouTube 后台转码质量下降或上传失败。

- 硬性 QC 检测（mandatory QC checks）：渲染完成后必须执行四项硬性检测：黑帧检测（连续黑帧 ≤ 0.5 秒）、静音检测（连续静音 ≤ 2 秒）、削波检测（音频峰值不超过 -1dBTP）、时长偏差检测（实际时长与 EDL 预期时长偏差 ≤ ±30%）。任何一项不通过都应触发告警，黑帧和静音超标属于严重问题，需要人工介入。

- 分辨率/码率/容器规范（resolution/bitrate/container spec）：MP4 容器，视频码率建议 8-12 Mbps（1080p），音频码率 192 kbps，文件大小上限 128GB（YouTube 限制）。v1 的视频码率使用固定值 8 Mbps，后续可根据内容复杂度动态调整。

- 字幕轨嵌入方式（subtitle embedding mode）：支持两种方式：硬字幕（hard subtitle，烧入视频画面，不可关闭）和软字幕（soft subtitle，独立字幕轨道，观众可选择开关）。v1 使用硬字幕（烧入），因为 YouTube 的软字幕需要单独上传 VTT 文件，⑱发布模块负责处理软字幕上传。两种方式可并行输出，互不冲突。

## v1 实现策略

读取⑪的 EDL JSON（接口契约 4.3），按时间线顺序构建 FFmpeg 的 `concat` 滤镜输入列表，将⑩的视频片段按 in-out 时间码裁切后拼接。同时构建音频混合滤镜图：将⑫旁白轨和⑬处理后的原声轨按⑬混音配置中的音量曲线混合，应用 ducking 效果。

字幕烧入使用 FFmpeg 的 `subtitles` 滤镜，将⑭的 SRT 文件烧入视频画面，字体和样式从风格配置文件读取。启用 VideoToolbox 硬件加速（macOS 环境）以缩短渲染时间，回退方案为 libx264 软件编码。

渲染完成后执行四项 QC 检测：使用 FFmpeg 的 `blackdetect` 滤镜检测黑帧，`silencedetect` 滤镜检测静音，`ebur128` 滤镜测量响度，`ffprobe` 读取时长信息。所有检测结果写入 QC 报告 JSON。

## 门控与验收

| 检查项 | 阈值 | 失败处理 |
|--------|------|---------|
| 文件可播放性 | FFprobe 可正常读取视频流和音频流 | 重新渲染，仍失败则终止流水线 |
| 时长偏差 | 实际时长与 EDL 预期时长偏差 ≤ ±30% | 检查 EDL 时间线是否有缺失片段，人工介入 |
| 响度达标 | -16 ~ -12 LUFS（YouTube 可接受范围） | 执行响度标准化后重新渲染音频轨道 |
| 黑帧检测 | 无连续黑帧超过 0.5 秒 | 检查对应时间码的 EDL 条目，人工介入 |
| 静音检测 | 无连续静音超过 2 秒 | 检查音频混合配置，确认旁白轨和原声轨均正常 |
| 削波检测 | 音频峰值 ≤ -1dBTP | 执行限幅（limiter）处理后重新渲染 |
| 分辨率 | 1920×1080 像素 | 重新渲染，检查 FFmpeg 缩放参数 |

## BS.1770 音频质检标准化（P1 — 开发中应完成）

> ⚠️ 来源：外部深度审查报告一致建议音频 QC 对标 ITU-R BS.1770 标准。

**要求**：渲染完成后的 QC 检测必须包含 BS.1770 标准测量，结果写入 QC Report Schema（接口契约 4.7）。

**测量项**：

| 指标 | 工具 | 写入字段 | 门控阈值 |
|------|------|---------|---------|
| 集成响度（Integrated Loudness） | FFmpeg `ebur128` 滤镜 | `loudness_lufs` | -16 ~ -12 LUFS |
| 真峰值（True Peak） | FFmpeg `ebur128` 滤镜 | `true_peak_dbtp` | ≤ -1 dBTP |
| 响度范围（Loudness Range, LRA） | FFmpeg `ebur128` 滤镜 | `loudness_range_lu`（新增） | ≤ 15 LU（建议，非硬门控） |

**与⑬音频模块的联动**：⑬的混音目标（-14 LUFS / ≤ -1 dBTP）应在⑰渲染后通过 BS.1770 测量验证，确保混音后经过视频编码仍达标。

## 降级方案

- VideoToolbox 硬件加速不可用：自动回退到 libx264 软件编码，渲染时间增加约 3-5 倍，但输出质量一致，在 QC 报告中标注 `encoder: libx264_fallback`。
- 黑帧检测超标（某片段存在黑帧）：在 QC 报告中标注具体时间码和时长，触发人工审核告警，不自动修复（黑帧可能是内容问题，也可能是渲染问题，需要人工判断）。
- 响度标准化后仍不达标：使用当前最优响度值输出，在 QC 报告中标注 `loudness_out_of_range: true`，触发人工审核告警，流水线继续运行。
- 渲染超时（超过 30 分钟）：记录超时日志，终止当前渲染进程，提示用户检查系统资源（CPU/内存/磁盘）后重试。

## 已知问题与攻克方向

当前 EDL 时间线的转场效果（淡入淡出、叠化）在 FFmpeg 中通过 `xfade` 滤镜实现，但 `xfade` 与 `concat` 滤镜的组合在处理大量片段时存在内存占用过高的问题。v2 计划改用分段渲染（segment rendering）策略：先渲染每个片段，再拼接，减少单次 FFmpeg 进程的内存压力。

字幕烧入目前使用 FFmpeg 的 `subtitles` 滤镜，该滤镜在处理中文字体时存在字体渲染质量问题（锯齿感明显）。v2 计划改用 `ass` 滤镜（Advanced SubStation Alpha 格式），支持更精细的字体渲染控制。

QC 检测目前在渲染完成后执行，若检测不通过需要重新渲染，耗时较长。v2 计划引入渲染中间检查点（render checkpoint），在渲染过程中实时检测黑帧和静音，发现问题立即中止渲染，减少无效等待时间。

## v1 实现状态（2026-03-03）

> ⚠️ 本节记录 v1 实际实现与上方设计文档的差异。设计文档保留完整愿景，本节说明当前落地情况。

### 已实现

| 能力 | 状态 | 说明 |
|------|------|------|
| **FFmpeg 拼接渲染** | ✅ 已实现 | 按 EDL 时间线拼接视频片段 + 混合音频 + 烧入字幕 |
| **字幕烧入** | ✅ 已实现 | FFmpeg subtitles 滤镜烧入字幕，ASS 优先（含 original_size=1920x1080）+ SRT 回退 |
| **QC 检测** | ✅ 已实现 | 黑帧/静音/削波/时长/响度/stream_sync/ending_coverage/clip_diversity 检测 |
| **Gap 填充** | ✅ 已实现 | tpad 滤镜填充片段间空隙，避免黑帧 |
| **Gate 门控** | ✅ 已实现 | G-Render.yaml 全量 QC 检查，stream_sync / ending_coverage 为 hard check |

### 2026-03-11 最新状态补充

- `17` 的职责继续保持为“最终交付与成片级 QC”，不承担上游叙事修复职责。
- 已完成的关键修复：
  - 坏 EDL（如 `source_overlaps > 0`、`needs_review=true`）在渲染前 fail-fast；
  - `ending_coverage` 已修正为只表示尾段覆盖，不再把内部 `max_source_gap` 误归因到结尾失败。
- 当前验收成片为：`runs/run_20260309_003/artifacts/17-render-acceptance/final.mp4`。
- 下一阶段（`V0.2.1`）如要增加 semantic / continuity 观测，应以 warning-only evidence 为主，不把 `17` 变成 continuity 的主真相源。

### Q13 第一阶段补充

- `17-render` 已新增 `semantic_evidence` warning-only check：
  - 汇总 leading/trailing source gap 的语义风险信号；
  - 汇总 chapter 平均镜头时长缺失等成片出口异常。
- 该 evidence 只写入 `qc-report.json.checks.semantic_evidence`，不进入 `failed_checks`，不改变 `overall` 判定。
- `17` 继续保持“成片出口 QC / 证据层”定位，不承担上游 semantic root cause 主裁决职责。

### 与设计的差异

| 维度 | 设计 | 实际 v1 | 原因 |
|------|------|---------|------|
| **视频片段来源** | 消费⑩处理后的视频片段 | **直接从 proxy 代理文件 trim** | ⑩仅做基础 clip cutting，v1 渲染直接从源 proxy trim 更高效 |
| **输出分辨率** | 1920×1080（1080p） | **1280×720（720p）** | v1 使用 720p 代理文件，输出与输入同分辨率 |
| **视频码率** | 8-12 Mbps（1080p） | 适配 720p 的码率 | 与分辨率一致 |
| **硬件加速** | VideoToolbox 优先 + libx264 回退 | libx264 软件编码 | v1 未启用 VideoToolbox |
| **QC 范围** | 设计 4 项（黑帧/静音/削波/时长） | **实际 7+ 项**（新增 stream_sync、ending_coverage、clip_diversity） | v1 QC 比设计**更全面** |
| **BS.1770 音频测量** | ebur128 标准测量写入 QC Report | ❌ 未实现完整报告 | 基础响度检测已有，标准化报告格式延后 |
| **多分辨率输出** | 1080p/720p/480p 并行输出 | 仅 720p | v1 单分辨率输出 |
| **转场效果渲染** | xfade 滤镜（dissolve/fade） | 仅硬切 | 与⑪一致，转场效果延后 |
| **字幕输入** | 消费⑭的 SRT 文件 | ASS 优先 + SRT 回退（`subtitles_ass` > `subtitles_srt` > `subtitle_srt`） | 多语言双语字幕需要 ASS 格式支持位置控制 |

### 延后至 v2

- **1080p 输出**：使用高分辨率源素材 + 对应码率
- **VideoToolbox 硬件加速**：缩短渲染时间
- **多分辨率并行输出**：1080p/720p/480p
- **xfade 转场渲染**：dissolve/fade 等转场效果
- **BS.1770 完整报告**：标准化音频测量结果写入 QC Report Schema
- **渲染中间检查点**：实时检测黑帧/静音，提前中止问题渲染

## 参考资料

→ 见 [参考资料索引](../references/index.md#⑰)
