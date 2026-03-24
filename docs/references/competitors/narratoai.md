# NarratoAI 技术架构分析

> 更新: 2026-03-14 | 维护者: Jimi
>
> 来源: https://github.com/linyqh/NarratoAI (8.3k stars, MIT)
> 本地克隆: ~/git/project/NarratoAI/

---

## 定位

一站式 AI 影视解说+自动化剪辑工具。输入原始视频，输出带旁白、字幕的解说视频。赛道上与我们最接近的开源项目。

**架构评估**：NarratoAI 采用单体编排 + 步骤式流水线，架构模式与我们早期的 `video-factory`（`~/git/project/video-factory/`）几乎一致。video-factory 正是因为单体编排扩展性差（加新功能要改编排器、模块间强耦合、无法独立测试/重试）而被废弃，随后重新设计了 movie-pipeline 的契约驱动分层架构。NarratoAI 8.3k stars 说明市场需求真实存在，但其工程架构仍停留在我们已走过并放弃的阶段。

## 核心流水线

```
原始视频
  │
  v
[前置] 脚本生成 (generate_script_docu.py)
  ├─ 按固定间隔提取关键帧
  ├─ Vision LLM 批量分析帧 (Gemini/Qwen2-VL)
  ├─ 帧分析结果转 Markdown
  ├─ Text LLM 生成解说文案
  └─ 输出: JSON [{_id, timestamp, narration, OST}]
  │
  v
[task.py: start_subclip() 主流水线]
  │
  ├─ STEP 1: 加载 JSON 脚本
  ├─ STEP 2: TTS 生成 (仅 OST∈{0,2} 的片段)
  ├─ STEP 3: 统一视频裁剪 (clip_video_unified)
  ├─ STEP 3.5: 脚本元数据回写 (duration/editedTimeRange)
  ├─ STEP 4: 音频+字幕合并
  ├─ STEP 5: 视频片段拼接 (FFmpeg concat)
  └─ STEP 6: 最终合成 (视频+TTS+BGM+字幕)
```

## OST 三模式（核心设计）

NarratoAI 的核心创新是 **OST 三模式**，逐片段控制音视频关系：

| 模式 | 含义 | 视频时长由谁决定 | 音频处理 |
|------|------|----------------|---------|
| OST=0 | 纯 TTS，移除原声 | **TTS 实际时长** | FFmpeg `-an` 静音 |
| OST=1 | 纯原声，无 TTS | 脚本 timestamp | 保持原声 |
| OST=2 | TTS + 原声混合 | **TTS 实际时长** | 原声被截断到 TTS 时长 |

**关键设计**：OST=0/2 模式下，脚本 timestamp 的 end 被丢弃，**以 TTS 时长反向决定视频裁剪区间**（视频服从音频）。

## 时长决策链

```
TTS 引擎 → 产出 audio.duration
  │
  v
clip_video.py: 用 timestamp.start + TTS.duration 计算裁剪区间
  │
  v
update_script.py: 从裁剪后文件解析实际 duration
  │
  v
audio_merger.py: total_duration = sum(所有片段 duration)
  │                创建 total_duration 长度的静音底轨
  │                按序 overlay 每段 TTS
  v
merger_video.py: FFmpeg concat 所有视频片段
  │
  v
generate_video.py: MoviePy 混音 (视频+TTS+BGM+字幕)
  └─ 最终视频时长 = 视频拼接总时长 ≈ TTS 总时长
```

## 场景匹配算法

1. **关键帧提取**: 按固定间隔从视频提取帧
2. **Vision LLM 分析**: 批量发送帧图片，返回 `{frame_observations, overall_activity_summary}`
3. **时间戳绑定**: 帧的时间戳从文件名解析 (`keyframe_帧序号_HHMMSSmmm.jpg`)
4. **文案生成**: Text LLM 根据帧分析 Markdown 生成解说，每段附带 timestamp
5. **匹配方式**: 基于时间戳的 1:1 映射，非语义检索

## 音视频时长不匹配处理

**NarratoAI 没有冻帧机制。** 没有 `tpad`，没有 freeze frame，没有循环。

- TTS < 场景：视频提前结束（无兜底）
- TTS > 场景：视频裁剪超出该场景，借用下一场景画面（跨场景溢出）
- 无显式校验步骤验证音视频对齐

## 关键模块 Input → Output

| 模块 | 输入 | 输出 |
|------|------|------|
| `generate_script_docu.py` | 原始视频 + LLM 配置 | JSON 脚本 `[{_id, timestamp, narration, OST}]` |
| `voice.tts_multiple()` | OST∈{0,2} 的片段列表 | `[{audio_file, subtitle_file, duration}]` |
| `clip_video.clip_video_unified()` | 原视频 + 脚本 + TTS 结果 | `{_id: clipped_video_path}` |
| `audio_merger.merge_audio_files()` | total_duration + 脚本列表 | `merger_audio.mp3` |
| `merger_video.combine_clip_videos()` | 视频片段路径列表 | `merger.mp4` |
| `generate_video.merge_materials()` | 视频 + 音频 + 字幕 + BGM | `combined.mp4` |

## 架构定位

**NarratoAI 的架构本质是"单体编排 + 步骤式流水线"**，与我们的 `video-factory`（`~/git/project/video-factory/`）非常相似，而**远不如 movie-pipeline 的分层契约架构**。

### NarratoAI vs video-factory vs movie-pipeline

| 维度 | NarratoAI | video-factory | **movie-pipeline** |
|------|-----------|---------------|-------------------|
| 编排方式 | `task.py` 单函数 530 行 | `pipeline/*.py` 步骤式 | 19 独立模块 + jobctl 状态机 |
| 数据通信 | 函数内变量传递 | `job.json` 单文件 | JSON Schema 契约 + `result.json` |
| 质量门禁 | 无 | G1/G2 简单 gate | 28 gate checks (YAML 驱动) |
| 失败处理 | 片段级跳过，>50% 告警 | `error_codes.py` 分级 | exit code 0/10/20/30 + 重试/降级 |
| 分层 | services 平铺 | core/ops/detect/enhance/pipeline 5 层 | observation/creation/execution 3 层 |
| 创作控制 | 无导演概念 | Skill 层（Agent）驱动 | Module 08 导演模式 |
| 断点续跑 | 无 | 有（job.json stages） | 有（jobctl resume） |
| 模块独立性 | 强耦合 | 中等 | 强独立（CLI + manifest） |

**结论**：NarratoAI 的架构成熟度约等于我们早期废弃的 video-factory。video-factory 正是因为单体编排太单调、不好拓展，才重新设计了 movie-pipeline 的契约驱动分层架构。NarratoAI 仍停留在我们已经走过并放弃的阶段。

### NarratoAI 与 video-factory 的相似点

1. **单文件编排器**: NarratoAI `task.py` ≈ video-factory `pipeline/produce.py`
2. **步骤式执行**: 都是 Step1→Step2→...→StepN 线性推进
3. **job 状态管理**: 都用 JSON 文件记录任务状态和产物路径
4. **TTS + 字幕**: 都用 Edge-TTS + 字幕对齐
5. **FFmpeg 合成**: 最终都是 FFmpeg/MoviePy 拼接

### 与 movie-pipeline 的本质差异

movie-pipeline 的架构优势不在于"步骤更多"，而在于：

1. **契约驱动**: 模块间通过冻结的 JSON Schema 通信，而非函数参数传递
2. **独立可测**: 每个模块是独立 CLI，可单独运行、单独测试
3. **Gate 引擎**: YAML 驱动的自动化门禁，10 种比较操作符
4. **导演模式**: Module 08 是唯一创作者，下游零创作自由度——这在 NarratoAI 和 video-factory 中都没有对应概念
5. **Source QC**: OpenCV 预检素材可用性，NarratoAI 完全没有

## 可借鉴点

NarratoAI 架构虽然简单，但有几个设计点值得参考：

1. **OST 三模式**: 逐片段控制原声/TTS/混合，设计合理——我们目前是单一模式
2. **TTS 锚定策略**: 以音频时长反向决定视频裁剪，天然保证覆盖——我们的 shot-plan 驱动模式缺少这个约束
3. **AudioNormalizer**: 自动分析 TTS 和原声音量并调整
4. **硬件加速 fallback**: NVENC → AMF → QSV → VideoToolbox → 软件编码

## 已知弱点

1. 无冻帧/时长兜底机制
2. TTS > 场景时跨场景溢出（借用下一场景画面）
3. 单体架构耦合严重，难以扩展
4. 无质量门禁
5. 字幕时间戳偏移依赖 subtitle_merger 对齐，中间无校验
6. 无 Source QC，credits/title 画面会混入成品
