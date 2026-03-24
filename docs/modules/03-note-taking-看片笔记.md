# ③ 看片笔记（Timestamped Note-taking）

> 难度：🔴 高 | 阶段：前期（决定方向） | 依赖：⓪ | 被依赖：⑤⑥⑧⑨⑩⑪⑮

## 模块定位

全链路最重要的信息源头。对代理文件进行自动化分析，完成场景切分、多层标注和可检索时间码（timecode）体系建立，产出结构化的 Scene/Shot Index（场景/镜头索引）。这份索引是接口契约 4.1 定义的核心数据结构，几乎所有下游创作和制作模块都依赖它查询镜头、定位场景、追溯时间码。Oracle 将此模块评定为"极高阻断风险"——③的质量直接决定⑨镜头规划能否落地。

**关键架构发现**：可行性研究揭示了一个此前未充分认识的问题——PySceneDetect 输出的是**原始镜头切点（raw cuts）**而非叙事场景（narrative scenes）。一部 2 小时电影会产生 1000-3000 个切点，但下游模块需要的是 200-500 个**叙事序列（narrative sequences）**。因此本模块必须包含一个**切点合并（cut merging）**步骤，这是③最关键的中间处理环节。

## 输入 / 输出

| 方向 | 内容 | 格式 |
|------|------|------|
| 输入 | 代理文件（720p 工作副本） | MP4（来自⓪） |
| 输入 | 分离音频文件 | WAV（来自⓪） |
| 输入 | 字幕文件（如有） | SRT/ASS |
| 输出 | **Shot Index**（镜头级索引） | JSON — 保留所有原始切点边界 |
| 输出 | **Sequence Index**（序列级索引） | JSON（接口契约 4.1 — 合并后的叙事序列，含对白摘要、情绪标签、CLIP embedding、统一时间码） |
| 输出 | FAISS 向量索引 | .faiss 文件（供⑨语义检索） |

> **双层索引设计**（Oracle 建议）：保留原始 Shot Index 作为不可变基础层，Sequence Index 作为可调整的业务层。下游模块消费 Sequence Index，但在需要精确帧级操作时（如⑩镜头处理）可回溯 Shot Index。合并算法可以迭代优化而不丢失原始数据。

## 难度分层

| 层级 | 描述 | 自动化可行性 | 当前实现等级 |
|------|------|-------------|------------|
| **基础层** | 场景切分、人物出场检测、关键台词/动作摘录 | ✅ ASR（自动语音识别）+ 场景检测工具可完全自动化 | ✅ 已覆盖 |
| **合并层** | 1000-3000 切点 → 200-500 叙事序列 | ⚠️ 混合启发式（对白锚定 + 视觉相似度 + 时间窗口），准确率 ~85% | ⚠️ 新增层级 |
| **进阶层** | 叙事功能标签（两层分类法）与解说意图标记 | ⚠️ LLM 辅助标注，结构层准确率 ~80%，修饰层容忍噪声 | ⚠️ 部分覆盖 |
| **专业层** | 以观众体验为中心——知道观众此刻在想什么、缺什么信息、情绪在哪里 | ❌ 需要审美判断和对观众心理的深度理解 | ❌ 未覆盖 |

## 隐含子能力（实现时易漏）

> 来源：Oracle 评估反馈

- 产出必须是结构化的 Scene/Shot Index（接口契约 4.1）: 每条记录必须包含镜头边界（start_tc、end_tc）、角色列表（characters）、对白摘要（dialogue_summary）、情绪标签（emotion_tags）、CLIP 向量嵌入（clip_embedding）和统一时间码（unified_timecode）。缺少任何字段都会导致下游模块无法正常消费。
- 可检索 API（queryable API）: Scene/Shot Index 不是静态文件，而是需要支持按角色、情绪、时间范围查询的接口。下游⑨镜头规划需要"给我所有包含主角的动作场景"这类查询，必须在③阶段建立索引结构。
- **两层叙事标签体系**（从可行性研究确认）: 原始 5 标签方案（foreshadow/turning_point/climax/exposition/transition）对 LLM 来说粒度太细，foreshadow 与 transition 混淆率最高。改为两层分类法：
  - **结构层（primary，单选）**：{setup, escalation, climax, resolution, transition} — LLM 可较准确判断时序/结构
  - **修饰层（secondary，多选）**：{foreshadow, reveal, reversal, sacrifice, chase, battle, comic_relief} — 作为富化信息，容忍噪声
- 时间码统一基准（unified timecode）: 所有时间码必须与⓪建立的 CFR（固定帧率）基准严格一致。如果⓪的转码产生了任何时间码偏移，③必须检测并修正，否则全链路的镜头定位都会出错。
- **切点合并算法**（新增）: 这是③中最关键的中间步骤，直接影响下游所有模块的粒度。

## v1 实现策略

### 强制串行流水线（M1 16GB 约束）

> 由于 M1 Pro 16GB 的内存限制，所有 GPU 密集阶段**必须串行执行**，不可同时加载多个大模型。每个阶段运行在**独立子进程（subprocess）**中，通过 OS 级内存回收避免 MPS 内存泄漏问题。

```
阶段 1: PySceneDetect (AdaptiveDetector) → Shot Index (原始切点)
    ↓ [子进程退出，释放内存]
阶段 2: Whisper (whisper.cpp medium via Metal) → 带时间戳的对白文本
    ↓ [子进程退出，释放内存]
阶段 3: MobileCLIP-S0 → 关键帧视觉向量 + FAISS 索引
    ↓ [子进程退出，释放内存]
阶段 4: 切点合并 (混合启发式) → Sequence Index (叙事序列)
    ↓ [纯 CPU/内存，无 GPU 需求]
阶段 5: LLM API 标注 (三轮策略) → 完整标注的 Sequence Index
    ↓ [API 调用，本地内存可忽略]
```

**子进程隔离是必须的而非过度设计**：PyTorch MPS 后端存在已确认的内存泄漏问题（PyTorch issue #154329），`del model; torch.mps.empty_cache()` 不可靠。子进程退出后由操作系统回收全部内存，是目前唯一可靠的释放机制。

**阶段级缓存（Oracle 强调）**：每个阶段的产物必须落盘持久化（Shot Index JSON、Whisper 转写 JSON、CLIP embeddings npy、Sequence Index JSON）。这样在调优合并参数时，只需从阶段 4 重跑，而不用重复 ASR 的 30-60 分钟。缓存命中条件：源文件 hash + 阶段参数 hash 一致即跳过。

### 各阶段详细选型

**阶段 1 — 镜头检测**

- **v1 选型：PySceneDetect AdaptiveDetector**
  - 优于 ContentDetector（BBC Planet Earth F1: 91.59 vs 86.69）
  - 无需 GPU 模型依赖，阈值透明可调
  - 对动作片快速镜头运动可能过度拆分（Issue #153），通过调高 min_scene_len 缓解
  - 参数策略：threshold 在 20-35 区间扫描，min_scene_len 降低以保留短镜头
- **v2 升级路径：TransNetV2**（深度学习，F1=96.2，对镜头运动更鲁棒，但依赖 TensorFlow + GPU）

**阶段 2 — 语音识别（ASR）**

- **v1 选型：whisper.cpp medium 模型 + Metal 加速** ⚠️ _待架构设计阶段重新评估实现语言，Python (WhisperX/faster-whisper) 可行但倾向用更高效的 C/Rust 方案_
  - whisper.cpp 是 M1 最佳路径（使用 Metal GPU 而非 PyTorch MPS）
  - medium 模型（~5GB）在英语对白场景准确率足够，且只占 16GB 内存的 1/3
  - large-v3 虽更精确，但 ~10GB 内存几乎占满系统，无容错空间
  - 动作片对白相对简单（短句、口语化），medium 足以应对
  - 保留一键切换 large-v3 的能力，用于低质量音轨/口音重/爆炸声覆盖对白的片子
- **音频预处理（Oracle 建议）**：Whisper 之前建议做轻量预处理——至少人声增强（vocal isolation）和响度归一化（loudness normalization），尤其是动作片爆炸场景。可用 FFmpeg loudnorm 滤镜 + 简单频谱分离。
- **降级方案**：如有外部字幕文件（SRT/ASS），优先使用字幕，Whisper 仅处理无字幕片段

**阶段 3 — 视觉嵌入**

- **v1 选型：MobileCLIP-S0**（~0.1-0.3GB，与⑨统一选型）
  - 每个切点抽取 1 帧关键帧，生成 512/768 维向量
  - FAISS IndexFlatIP 存储，500 向量仅 ~1.5MB
  - 关键帧既用于检索（⑨），也用于切点合并时的视觉相似度计算

**阶段 4 — 切点合并**（🔴 关键新增步骤）

- **目标**：将 1000-3000 个原始切点合并为 200-500 个叙事序列
- **策略：三信号混合启发式（Hybrid Heuristic Merging）**
  1. **对白锚定（Primary Signal）**：同一段连续对话内的所有切点合并为一个序列。Whisper 的时间戳天然提供对话段落边界。这是最可靠的信号——对话中的镜头切换（正反打、反应镜头等）几乎必然属于同一叙事单元。
  2. **音频连续性（Secondary Signal）**：使用 librosa 计算 RMS 能量（energy）和频谱质心（spectral centroid），检测背景音乐/音效的连续性。同一段配乐下的无对白切点（如追逐场景、蒙太奇）倾向于合并。
  3. **视觉相似度（Tertiary Signal）**：相邻切点的 CLIP embedding 余弦相似度 > 阈值则倾向合并（同场景不同角度）。
  4. **时间窗口兜底**：无以上信号时，间隔 < 2 秒的相邻切点合并。
- **输出**：每个序列记录 `merge_reason`（merged_by_dialogue / merged_by_audio / merged_by_visual / merged_by_gap）和 `confidence`（合并置信度）
- **人工干预点**：合并结果生成后，输出统计摘要（总序列数、平均时长、最长/最短序列）供快速审视

**阶段 5 — LLM 叙事标注（三轮策略）**

- **Pass 0（Sonnet，全局结构）**：将全片对白摘要 + 序列列表发送给 Sonnet，要求输出 8-12 个"幕"（act），每个幕标注起止序列 ID 和幕级功能（开篇/发展/高潮/结局）。这为后续标注提供全局结构锚点。
- **Pass 1（Haiku，批量粗标）**：以 50 个序列为一批，携带 Pass 0 的全局幕信息作为上下文，对每个序列标注结构层（primary）和修饰层（secondary）标签。
- **Pass 2（Sonnet，精炼）**：只对 Pass 1 中置信度低的 10-30% 序列重新标注，携带相邻序列上下文。
- **不确定性处理**：每条标注输出 `label_confidence`（0-1）+ `uncertainty_reason`（枚举：`ambiguous_context` / `conflicting_signals` / `low_dialogue` / `montage_sequence`）+ `needs_review`（bool）。结构层允许 `unknown` 作为保底值，不强制在 5 选项中硬判。
- **Pass 2 触发规则（必须确定性）**：(a) confidence < 0.6；(b) 与相邻序列结构冲突（如连续 5 个 climax）；(c) 与 Pass 0 的幕结构不一致。三者满足任一即触发复核。
- **成本估算**：每部电影（500 序列）约 Haiku $0.40 + Sonnet $1.20 = $1.60（Batch API 50% off 后约 $0.80-1.00）

## 门控与验收

| 检查项 | 阈值 | 失败处理 |
|--------|------|---------|
| ASR 完成率 | 100%（所有有对白的场景都有文本） | 对失败片段重试，仍失败则标注 `asr_status: failed`，人工补录 |
| 镜头检测数量 | ≥ 100 个切点（防止场景检测完全失败） | 降低检测阈值重试，仍失败则终止 |
| 切点合并比 | 合并后序列数在 150-600 范围内 | 过多 → 放宽合并阈值；过少 → 收紧阈值或检查检测器 |
| CLIP embedding 覆盖率 | 100%（每个切点都有向量） | 对失败切点使用零向量占位，标注 `embedding_status: placeholder` |
| 接口契约 4.1 格式校验 | JSON Schema 验证通过，所有必需字段有值 | 重新生成，最多重试 2 次 |
| 时间码一致性 | 所有时间码在⓪代理文件时长范围内 | 自动修正越界时间码，记录修正日志 |
| LLM 标注覆盖率 | 结构层标签 100% 覆盖 | 未标注的序列标记 `label_source: missing`，人工补充 |
| 子进程内存 | 每阶段峰值内存 < 12GB | 触发 OOM 时自动重试降级模型（如 medium → small） |

## Timecode 漂移检测与修正（P1 — 开发中应完成）

> ⚠️ 来源：外部深度审查报告将 timecode 统一与漂移列为"地基工程风险"。

**问题**：⓪转码（VFR→CFR）可能引入微小时间码偏移，Whisper ASR 输出的时间戳与 PySceneDetect 的切点时间戳可能存在系统性漂移。如果不检测和修正，下游⑫配音对齐和⑪节奏编排都会受影响。

**Shot Index 新增字段**：

| 字段 | 类型 | 说明 |
|------|------|------|
| `timebase_fps` | float | 时间码计算基准帧率（来自⓪的 CFR 输出） |
| `drift_ms_estimate` | float | 估算的漂移量（ASR 时间戳 vs 场景切点时间戳的系统性偏差） |
| `alignment_confidence` | float | 对齐置信度（0-1，基于 ASR 与字幕的时间戳交叉验证） |

**漂移检测算法入口**：
- 以音频 ASR 时间戳为基准，与外部字幕（SRT）的时间戳做交叉验证
- 计算系统性偏移量（中位数偏差）
- 阈值：>200ms 触发返工（重新对齐或重新转码）

**门控新增**：

| 检查项 | 阈值 | 失败处理 |
|--------|------|---------|
| Timecode 漂移 | ≤ 200ms（ASR vs 字幕中位数偏差） | 尝试自动修正（全局偏移补偿）；仍超标则标记 `drift_warning: true` 并人工介入 |

## 降级方案

- 字幕文件不可用：完全依赖 Whisper ASR，处理时间增加约 30%，准确率略降（尤其是专有名词）。在元数据中标注 `subtitle_source: asr_only`。
- Whisper 服务不可用：降级为基于字幕文件的纯文本处理，跳过 ASR 步骤。如果字幕也不可用，则对白摘要字段留空，标注 `dialogue_available: false`，下游⑨只能依赖视觉检索。
- MobileCLIP 不可用：跳过向量嵌入步骤，Scene/Shot Index 中 `clip_embedding` 字段为空。⑨镜头规划将无法使用语义检索，只能降级为关键词匹配模式。
- LLM 标注失败：跳过情绪标签和叙事功能标签，相关字段留空。⑥结构设计和⑨镜头规划需要人工补充标注。
- **内存不足**：将 Whisper 从 medium 降级为 small（~2GB），牺牲部分准确率换取内存空间。

## 已知问题与攻克方向

- **动作片过度拆分**：PySceneDetect AdaptiveDetector 对快速镜头运动可能产生假阳性（过度拆分）。v1 通过切点合并步骤缓解（合并算法的存在就是为了吸收这类噪声）。v2 计划引入 TransNetV2 从源头提升检测精度。
- **叙事标注准确率**：两层分类法的结构层准确率约 80%，修饰层约 60-70%。对动作片来说足够实用——主要需求是区分"高潮 vs 铺垫 vs 过渡"而非精确识别 foreshadow。v2 可引入领域微调或 few-shot 模板提升准确率。
- **蒙太奇场景合并难题**：追逐戏/蒙太奇包含大量视觉差异大但叙事连贯的切点，纯视觉相似度可能误判为不同序列。v1 依赖音频连续性（同一段配乐 = 同一场景）作为主要合并信号；v2 可引入场景级语义理解。
- **处理时间较长**：全流程 1.5-3.5 小时（见性能预期），对个人流水线可接受（设置后台运行即可），但不适合需要实时交互的场景。

## 性能预期（2 小时动作片，M1 Pro 16GB）

| 阶段 | 工具 | 预估耗时 | 内存峰值 |
|------|------|---------|---------|
| ① 镜头检测 | PySceneDetect AdaptiveDetector | 5-15 分钟 | ~1GB |
| ② 语音识别 | whisper.cpp medium + Metal | 30-60 分钟 | ~5GB |
| ③ 视觉嵌入 | MobileCLIP-S0 + FAISS | 10-20 分钟 | ~0.5GB |
| ④ 切点合并 | librosa + NumPy | 2-5 分钟 | ~0.5GB |
| ⑤ LLM 标注 | Claude API（3 轮） | 10-20 分钟 | ~0.1GB |
| **合计** | — | **~1-2 小时（典型）** | **峰值 ~5GB** |

> **阶段 2 是瓶颈**。使用 whisper.cpp Metal 可达约 2-4x 实时速度（medium 模型），即 2 小时电影需 30-60 分钟。全流程典型耗时 1-2 小时，最坏情况 3.5 小时。对个人流水线完全可接受——设置后台运行，去做别的事情。

## 数据量级

| 产物 | 预估大小 | 说明 |
|------|---------|------|
| Shot Index JSON | 1-3 MB | 1000-3000 个切点，含基础时间码和关键帧路径 |
| Sequence Index JSON | 3-5 MB | 200-500 个序列，含对白摘要、标签、embedding |
| FAISS 索引 | ~1.5 MB | 500 向量 × 768 维 |
| 关键帧图片 | 50-150 MB | 每切点 1 帧，1000-3000 张 JPEG |
| **合计** | **~60-160 MB** | 文件级存储，v1 完全可行 |

## v1 实现状态（2026-03-09 更新）

> ⚠️ 本节记录 v1 实际实现与上方设计文档的差异。设计文档保留完整愿景，本节说明当前落地情况。

### 已实现

| 阶段 | 状态 | 说明 |
|------|------|------|
| **阶段 1 — 镜头检测** | ✅ 已实现 | PySceneDetect AdaptiveDetector，与设计一致 |
| **阶段 2 — 语音识别** | ✅ 已实现 | 使用 **faster-whisper**（非设计中的 whisper.cpp），输出带时间戳的对白文本。ASR 覆盖率低时自动升级模型重试 |
| **阶段 4 — 切点合并** | ✅ 已实现 | 对白锚定 + 时间窗口启发式合并（不含音频连续性和视觉相似度信号） |
| **阶段 5 — LLM 叙事标注** | ✅ 已实现 | 批量 LLM 标注，两层标签体系（结构层 + 修饰层），带 fallback 与 mock 模式 |
| **阶段级缓存** | ✅ 已实现 | 每阶段 `.stageX.done` 标记 + `source_hash + params_hash` 命中检测，支持 `--resume` 跳过已完成阶段 |
| **子进程隔离** | ✅ 已实现 | 每阶段独立 subprocess 执行，OS 级内存回收 |
| **双层索引** | ✅ 已实现 | Shot Index（原始切点）+ Sequence Index（合并后叙事序列，含 Stage 5 语义标签） |

### 阶段 5 实现细节（Milestone A，2026-03-09）

Stage 5 为 Milestone A（上游数据质量稳定化）的核心改造，解决了此前 sequence_index.json 缺少语义标注导致下游模块 05→06→08→09 产出质量不达标的问题。

**实现方式**（简化版，非设计中的三轮策略）：
- 按 `batch_size`（默认 15）分批发送序列给 LLM
- 每个序列产出：`summary`、`characters`、`emotion_tags`、`narrative_function`（结构层单选）、`narrative_modifiers`（修饰层多选）、`label_confidence`
- LLM 调用优先级：`LLM_MOCK > LLM_RESPONSE_DIR > LLM_RESPONSE_FILE > LLM_CALLBACK`
- 多批次使用 `LLM_RESPONSE_DIR/batch_{idx:03d}.json` 模式
- LLM 失败时整体 fallback：为所有序列填充空标签（`label_source: fallback`）

**ASR retry + Stage 5 交互**：
- 当 ASR 覆盖率不达标触发 retry 时，Stage 5 的 `.stage5.done` 被清除
- 若 retry 被接受（新模型覆盖率更高），Stage 5 会在新序列数据上重新运行
- 若 retry 被拒绝（覆盖率没改善），恢复原始已标注数据

**产出指标**（写入 result.json metrics）：
- `sequence_narrative_label_coverage`、`sequence_emotion_tag_coverage`、`sequence_summary_coverage`、`character_extraction_coverage`
- `unique_narrative_labels`、`unique_emotion_tags`
- `stage5_llm_calls`、`stage5_fallback_count`

**质量标记**（写入 result.json quality_flags）：
- `semantic_labels_missing`：narrative_function 覆盖率 < 50%
- `summaries_mostly_empty`：summary 覆盖率 < 50%
- `character_extraction_sparse`：character 覆盖率 < 30%

### 与设计的差异

| 维度 | 设计 | 实际 v1 | 原因 |
|------|------|---------|------|
| **ASR 引擎** | whisper.cpp medium + Metal | faster-whisper（Python，CTranslate2 后端） | faster-whisper 在 Python 生态集成更简单，性能足够，避免 C++ 编译依赖 |
| **阶段 3（CLIP/FAISS）** | MobileCLIP-S0 关键帧嵌入 + FAISS 向量索引 | ❌ 未实现 | v1 优先跑通核心链路，视觉嵌入延后 |
| **阶段 4 信号** | 三信号混合启发式（对白锚定+音频连续性+视觉相似度） | 对白锚定 + 时间窗口（2/4 信号） | 音频连续性和视觉相似度依赖阶段 3 的 CLIP 向量 |
| **阶段 5 策略** | 三轮 LLM 标注（Pass 0 全局→Pass 1 粗标→Pass 2 精炼） | 单轮批量标注 + fallback | 简化版足以满足下游消费；三轮策略延后至准确率调优阶段 |
| **Timecode 漂移检测** | ASR vs 字幕交叉验证 + 漂移修正 | ❌ 未实现 | v1 使用⓪输出的 CFR 代理文件，漂移风险低 |

### 延后至 v2

- **CLIP/FAISS 视觉嵌入**（阶段 3）：为⑨提供语义检索能力，当前⑨已用字幕锚定+时间线兜底替代
- **阶段 4 完整信号**：音频连续性（librosa RMS）+ 视觉相似度（CLIP cosine）
- **阶段 5 三轮标注策略**：Pass 0 全局结构 → Pass 1 批量粗标 → Pass 2 精炼低置信序列
- **Timecode 漂移检测**：ASR vs 字幕交叉验证

## 参考资料

→ 见 [参考资料索引](../references/index.md#③)

---

## 附录：可行性研究详情

> 研究时间：2026-02-21 / 2026-02-22
> 研究方式：3 个并行 librarian agent + 1 个 Oracle 评估
> 问题来源：[方案确定清单](../research-backlog-方案确定清单.md#③-看片笔记--🔵-待研究)

### A.1 PySceneDetect 动作片准确率研究

**研究问题**：PySceneDetect 对动作片快速剪辑的检测准确率如何？

**关键发现**：

1. **ContentDetector vs AdaptiveDetector**
   - ContentDetector 默认 threshold=27，min_scene_len=15 帧 → 倾向于过度合并短镜头（<0.5 秒的镜头被吞掉）
   - AdaptiveDetector 在多样化内容上优于 ContentDetector（BBC Planet Earth 数据集 F1: 91.59 vs 86.69）
   - 对动作片：快速镜头运动导致**假阳性（过度拆分）**——PySceneDetect Issue #153 记录了此问题

2. **TransNetV2 替代方案**
   - 深度学习方法，BBC Planet Earth F1=96.2
   - 对镜头运动更鲁棒
   - 但：依赖 TensorFlow + GPU，在 M1 上需要 TensorFlow Metal（额外复杂度），透明度低于阈值调优

3. **原始输出的现实**
   - PySceneDetect 对 2 小时电影输出 **1000-3000 个切点**，这是**镜头边界（shot boundaries）**而非叙事场景
   - 下游需要 200-500 个叙事序列 → 必须增加合并步骤
   - 无公开基准测试专门对比两者在动作/灾难片上的表现

**结论**：v1 采用 AdaptiveDetector + 阈值扫描。切点过多的问题通过新增"合并层"解决，而非追求检测器精度。TransNetV2 作为 v2 升级路径保留。

### A.2 Whisper M1 性能与模型选型

**研究问题**：Whisper 在 M1 Pro 16GB 上处理 2 小时电影的实际表现如何？

**关键发现**：

1. **模型内存需求**
   - large-v3: ~10GB VRAM → 几乎占满 16GB，无容错空间
   - medium: ~5GB → 留出 ~11GB 余量，安全
   - turbo: ~6GB → 速度快但准确率折中

2. **M1 运行路径**
   - whisper.cpp + Metal：M1 最佳路径，使用 Apple Silicon GPU 原生加速
   - whisper.cpp M1 Pro 编码器基准：3350ms/chunk（来自 issue #89）
   - openai/whisper 支持 `--device mps` 但无官方 M1 基准数据
   - faster-whisper 的 GPU 基准仅适用于 CUDA，不适用 MPS

3. **内存约束**
   - large-v3 (10GB) + 任何其他 ML 模型同时运行 → 接近或超过 16GB，会 OOM 或频繁 swap
   - 已确认 16GB M1 上并发加载大模型会崩溃（whisper issue #3386）
   - MPS 内存泄漏已确认（PyTorch issue #154329）

**结论**：v1 采用 **whisper.cpp medium + Metal**。medium 在英语对白上准确率足够（动作片对白相对简单），内存占用仅 ~5GB，给系统留出充足余量。large-v3 仅在确认内存余量充足时作为可选升级。

### A.3 M1 16GB 内存预算分析

**研究问题**：全流程各组件内存峰值是否在 16GB 范围内？

**逐组件估算**：

| 组件 | 内存估计 | 说明 |
|------|---------|------|
| Whisper large-v3 | ~10GB | 几乎占满系统 |
| Whisper medium | ~5GB | 安全，留 ~11GB |
| MobileCLIP-S0 | ~0.1-0.3GB | 极轻量 |
| FAISS (500×768) | ~1.5MB | 可忽略 |
| PySceneDetect | ~0.5-1GB | 取决于帧缓冲 |
| LLM API | ~0.1GB | 仅网络请求 |

**结论**：**必须串行**。不可同时加载两个大模型。子进程隔离方案（每阶段独立进程 + OS 级内存回收）是必须的而非过度设计——MPS 内存泄漏使得进程内释放不可靠。选择 Whisper medium 后，CLIP 和 PySceneDetect 的内存与之不冲突，但仍建议串行以保持一致架构。

### A.4 LLM 叙事标注准确率与分类法设计

**研究问题**：LLM 叙事功能标注的准确率如何？原始 5 标签方案是否可行？

**关键发现**：

1. **TRIPOD 数据集（叙事转折点自动识别基准）**
   - 自动化方法 TA（Turning-point Agreement）得分仅 ~20-25，人类 TA 得分 64
   - **foreshadow vs transition** 是最难区分的混淆对——与我们的直觉一致

2. **原始 5 标签方案评估**
   - foreshadow/turning_point/climax/exposition/transition 对 LLM 来说粒度过细
   - LLM 在区分结构性角色（这是铺垫还是高潮？）上表现尚可，但在区分叙事技巧（这是伏笔还是过渡？）上表现差

3. **两层分类法改进方案**
   - 结构层（单选，LLM 较可靠）：{setup, escalation, climax, resolution, transition}
   - 修饰层（多选，容忍噪声）：{foreshadow, reveal, reversal, sacrifice, chase, battle, comic_relief}
   - 原理：结构层基于时序/位置（"电影前 1/3 = setup"这类启发式有效），修饰层是锦上添花

4. **三轮标注策略成本**
   - Haiku 批量粗标：~$0.40/电影
   - Sonnet 全局结构 + 精炼：~$1.20/电影
   - 总计约 $1.60/电影（Batch API 可 50% off → ~$0.80-1.00）

**结论**：放弃原始 5 标签方案，采用两层分类法。三轮标注策略（全局 → 粗标 → 精炼）兼顾准确率和成本。不确定性通过 `label_confidence` + `needs_review` 字段透传给下游。

### A.5 切点合并策略（Oracle 新发现问题）

**研究问题**：如何将 1000-3000 个原始切点合并为 200-500 个叙事序列？

**候选方案评估**：

| 方案 | 优点 | 缺点 | 适用场景 |
|------|------|------|---------|
| 纯时间窗口 | 简单，确定性 | 无语义理解，会合并不相关场景 | 兜底策略 |
| 视觉相似度 | 能识别同场景不同角度 | 蒙太奇/追逐戏中视觉差异大但叙事连贯 | 辅助信号 |
| 对白锚定 | 最可靠——对话中的镜头切换必然属于同一场景 | 无对白场景（动作戏）无法使用 | 主信号 |
| 音频连续性 | 同一段配乐 = 同一场景，对动作戏有效 | 需要额外音频分析库 | 次要信号 |
| LLM 判定 | 语义理解最强 | 成本高，延迟大，500+ 条目不现实 | 精炼步骤 |

**最终策略（Oracle 建议采纳）**：**三信号混合启发式 + LLM 可选精炼**

1. 对白锚定为主信号（最可靠）
2. 音频连续性为次信号（librosa RMS + spectral centroid，对无对白动作戏有效）
3. 视觉相似度为辅助信号（CLIP cosine > 阈值）
4. 时间窗口兜底（间隔 < 2s 合并）
5. 每个合并操作记录 `merge_reason` 和 `confidence`，方便后续调优
6. v2 可选：LLM 对低置信度合并结果做二次判定

**结论**：切点合并是③最关键的中间处理环节。混合启发式策略在不引入额外模型依赖的前提下，能将 1000-3000 切点可靠地合并到 200-500 个叙事序列。

### A.6 Oracle 综合评估

**总体结论**：**有条件可行**。③模块在 M1 Pro 16GB 上可以落地，但有以下关键约束：

1. **强制串行 + 子进程隔离**：不可妥协的硬约束，否则内存不稳定
2. **双层索引是必须的**：Shot Index（不可变原始数据）+ Sequence Index（可迭代业务数据），这是此次研究最重要的架构发现
3. **切点合并算法是新增核心逻辑**：此前模块设计中完全缺失，是③落地的关键缺失环节
4. **处理时间 1-2 小时可接受**：个人流水线，后台运行即可
5. **成本可控**：每部电影 LLM 标注约 $1-2，加上本地计算电费可忽略

**风险矩阵**：

| 风险 | 可能性 | 影响 | 缓解措施 |
|------|--------|------|---------|
| 动作片过度拆分 | 🟡 中 | 🟡 中 | 合并层吸收噪声；v2 换 TransNetV2 |
| Whisper 识别爆炸/音效场景出错 | 🟡 中 | 🟢 低 | 有 SRT 字幕时优先使用；标记 confidence |
| MPS 内存泄漏导致后续阶段 OOM | 🟡 中 | 🔴 高 | 子进程隔离（必须） |
| 合并算法对蒙太奇场景效果差 | 🟡 中 | 🟡 中 | 音频连续性信号可缓解；人工审视兜底 |
| LLM 标注漂移（前后不一致） | 🟡 中 | 🟡 中 | Pass 0 全局锚定；3 轮策略逐步收敛 |
| 全流程 >3 小时超预期 | 🟢 低 | 🟢 低 | 个人流水线，可后台运行 |

**工作量估算**（Oracle 评估）：
- v1 跑通并可复现：1-2 天
- 合并质量拉到稳定可用：3 天+

**Oracle 发现的盲点**：
- **音频预处理**：Whisper 之前需要降噪/标准化，尤其是动作片爆炸场景（已采纳，写入阶段 2）
- **可变帧率（VFR）**：如果⓪输出的代理文件仍有 VFR 残留，时间码会漂移——需在⓪阶段严格保证 CFR
- **稳定命名约定**：Shot/Sequence 的 ID 需要稳定的命名方案（如 `shot_0001`、`seq_042`），因为下游所有模块通过 ID 引用
- **缓存粒度**：没有"每阶段可重算、可复用"的落盘产物，调参合并策略时会被迫反复跑 ASR（迭代速度崩溃）（已采纳，写入阶段级缓存段落）
