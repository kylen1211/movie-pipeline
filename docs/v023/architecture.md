# Movie Pipeline — 技术架构

> 版本: V0.2.3 | 更新: 2026-03-13 | 作者: Jimi
>
> **定位**: 本文档定义 V0.2.3 三层架构的技术设计。所有编码工作以本文档为准。

## 一、设计原则

| # | 原则 | 含义 |
|---|------|------|
| 1 | 契约为真相 | `contracts/` JSON Schema 是模块间通信的唯一标准 |
| 2 | 单点写入 | `job.json` 只允许 `jobctl` 写入 |
| 3 | 模块独立 | 每个模块是独立 CLI，输入/输出由契约定义 |
| 4 | 可审计可回放 | 每次运行产出 `events.ndjson` + 全量工件 |
| 5 | 业务耦合 ≠ 实现耦合 | 模块按业务划分，工具按能力划分（Service/DAO 分层） |
| 6 | 导演写剧本，执行者照做 | 创作层（08）做所有创作决策，执行层零创作自由度 |
| 7 | 先顺序后回调 | 先跑通线性流程，再加反馈循环 |

## 二、三层架构

### 2.1 层级定义

| 层级 | 职责 | 属性 | 包含模块 |
|------|------|------|---------|
| **观察层** | 看片记录——检测事实、标注语义 | 客观、确定性 | 00, 03, 04 |
| **创作层** | 导演完整创作——叙事+旁白+镜头绑定 | 主观、LLM 驱动 | 05, 06, 08 |
| **执行层** | 按创作层指令执行——不做创作决策 | 确定性、无创作自由度 | 12, 09, 10, 13, 14, 11, 17 |

### 2.2 数据耦合

**强耦合（必须同一模块产出）：**
- 旁白文本 ↔ 镜头选择 ↔ 镜头顺序 ↔ 转场意图 ↔ 节奏意图
- 全部由 Module 08 一体输出

**中耦合（顺序依赖）：**
- 旁白文本 → TTS 音频（确定性转换）
- TTS 精确时长 → 镜头精确 in/out 点（计算题）
- 镜头计划 → 素材裁切（技术操作）

**弱耦合（可并行）：**
- 音频设计(13) ‖ 字幕生成(14)

### 2.3 Service/DAO 分层

| 层 | 说明 | 示例 |
|---|------|------|
| **DAO 层** | 基础数据源 | 03 的 sequence_index、00 的 metadata |
| **Service 层** | 独立能力接口 | TTS 服务、Shot 验证、视频裁切、LLM 调用、翻译、反指纹 |
| **编排层** | 业务逻辑 | 08（导演创作）、09（计划精确化）、11（时间线组装） |

## 三、模块职责

### 3.1 模块总览

| 模块 | 层级 | 职责 | 输入 | 输出 |
|------|------|------|------|------|
| 00 媒体导入 | 观察 | 视频导入+proxy+音频提取+元数据 | 原片文件 | metadata.json, proxy.mp4 |
| 03 看片记录 | 观察 | 场景切点+ASR转写+序列索引 | proxy.mp4 | scene_index.json, sequence_index.json |
| 04 分类路由 | 观察 | 识别片种→选prompt模板→设预算约束 | scene_index, metadata | content_profile.json |
| 05 叙事方向 | 创作 | 叙事视角+角色弧线 | metadata, outline | narrative-constraints.json |
| 06 故事结构 | 创作 | 三幕剧节拍+章节划分 | narrative-constraints | beat-sheet.json |
| 08 导演创作 | 创作 | **旁白+段落级镜头绑定+转场意图+节奏意图** | beat-sheet, sequence_index, content_profile, outline | script-segments.json |
| 12 TTS | 执行 | 文本→语音合成 | script-segments | voiceover-timestamps.json, *.mp3 |
| 09 镜头验证 | 执行 | **验证08的镜头计划+精确in/out点+回退替换** | script-segments, voiceover-timestamps, scene_index | shot-plan.json |
| 10 素材裁切 | 执行 | 按精确计划裁切视频片段 | shot-plan, proxy.mp4 | processed clips |
| 13 音频处理 | 执行 | 混音（解说）或反指纹（原声） | voiceover audio, proxy.mp4 | mixed-audio.mp3 |
| 14 字幕生成 | 执行 | 字幕生成+QC | voiceover-timestamps | subtitles.srt |
| 11 时间线组装 | 执行 | **纯组装EDL——零创作决策** | shot-plan, voiceover-timestamps, script-segments, scene_index, proxy.mp4, beat-sheet | edl-timeline.json |
| 17 渲染 | 执行 | 最终视频合成 | edl-timeline, mixed-audio, subtitles | final.mp4 |

### 3.2 V0.2.3 职责变更

| 模块 | 旧职责 | 新职责 | 变更级别 |
|------|--------|--------|---------|
| 04 | 分类→输出创作参数(cuts_per_min等) | 分类→**路由prompt模板**→设预算硬约束 | 中 |
| 08 | 写旁白(visual_intent无人消费) | **导演完整创作：旁白+镜头绑定+转场+节奏** | 大 |
| 09 | 从sequence池选镜头(创作决策) | **验证+精确化+回退**(零创作) | 大 |
| 10 | 裁切(产物无人消费) | 裁切，**11消费产物** | 小 |
| 11 | 选镜+定节奏+定转场+组装 | **纯组装**：按上游指令拼EDL | 大 |

## 四、执行链路

### 4.1 阶段划分

```
P0: [00-media-ingest]                              → G-Ingest
P1: [03-note-taking] → [04-content-classifier]      → G-Analysis
P2: [05-narrative] → [06-beat] → [08-script]        → G-Script
P3: [12-tts] → [09-shot] → [10-process] → [13-audio] → [14-subtitle] → [11-edit]
    → G-TTS → G-ShotPlan → G-ShotProcess → G-Produce → G-Subtitle → G-EditRhythm
P4: [17-render]                                     → G-Render
```

### 4.2 P3 执行顺序（权威定义）

```
08(script+shots) → 12(TTS) → 09(validate) → 10(cut) → 13(audio) → 14(subtitle) → 11(assemble) → 17(render)
```

依赖关系：
- 12 需要 08 的文本
- 09 需要 08 的镜头计划 + 12 的精确时长
- 10 需要 09 的精确计划
- 13 需要 12 的音频
- 14 需要 12 的时间戳
- 11 需要 10 的裁切素材 + 09 的精确计划 + 12 的旁白时长 + 08 的转场意图
- 17 需要 11 + 13 + 14

### 4.3 Gate 质检体系

Gate 按依赖链排序，前置 gate 失败则后续不执行：

| Gate | 检查模块 | 类型 | 关键检查项 |
|------|---------|------|-----------|
| G-Ingest | 00 | hard | 文件完整性 |
| G-Analysis | 03, 04 | hard | ASR覆盖率、content_profile存在 |
| G-Script | 05, 06, 08 | hard | 段落数、文本量偏差、压缩比、**planned_shots存在性** |
| G-TTS | 12 | hard | 合成率、语速范围 |
| G-ShotPlan | 09 | hard | 覆盖率、**素材验证通过率**、最大gap |
| G-ShotProcess | 10 | hard | 处理成功率 |
| G-Produce | 13 | soft | 响度、True Peak |
| G-Subtitle | 14 | soft | 覆盖率、阅读速度 |
| G-EditRhythm | 11 | hard | 无重叠、时长偏差、覆盖率、source gap |
| G-Render | 17 | hard | 最终QC |

### 4.4 输入传递机制

- 编排脚本(`run_e2e.sh`)为每个模块生成 manifest JSON
- manifest 的 `inputs[].role` 定义输入角色，`path` 指向上游产物
- 模块 `run.py` 按 role 查找并读取文件
- `merge-result` 将模块结果登记到 `job.json`（状态+hash+路径）
- 下游能读到什么取决于编排层写入 manifest 的 path

## 五、数据契约

### 5.1 核心 Schema 变更（V0.2.3）

**script-segments.schema.json (08 输出) — v1.0 → v2.0**

segment 新增字段：
| 字段 | 类型 | 说明 |
|------|------|------|
| planned_shots | array of {sequence_id, reason, priority} | 段落级镜头绑定 |
| transition_hints | array of {after_shot_index, type, reason} | 转场意图标注 |
| pacing_intent | string | 节奏叙述 |
| duration_budget_sec | number | 段落目标时长预算 |

**shot-plan.schema.json (09 输出) — v1.0 → v2.0**

shot 新增字段：
| 字段 | 类型 | 说明 |
|------|------|------|
| original_sequence_id | string | 08 原始指定的 sequence_id |
| target_duration_sec | number | 目标时长 |
| source_verified | boolean | 素材可用性已验证 |
| fallback_applied | boolean | 是否做了回退替换 |

route 枚举变更：`subtitle_anchor/beat_anchor/fallback_timeline` → `verified_direct/fallback_substitution`

**content-profile.schema.json (04 输出) — v1.0 → v1.1**

新增字段：
| 字段 | 类型 | 说明 |
|------|------|------|
| prompt_template_id | string | 模板标识符 |
| budget_constraints | {target_duration_sec, voiceover_coverage_max} | 预算硬约束 |

### 5.2 Prompt 模板体系

```
prompts/
├── templates/
│   ├── base.md                 # 共用基础规则
│   ├── dialogue_sparse.md      # 对白稀疏型
│   ├── action_heavy.md         # 动作密集型
│   ├── documentary.md          # 纪录片型
│   └── original_cut.md         # 原声剪辑型
```

模板是团队经验的代码化——每次发现问题可沉淀回模板。

## 六、回调预留

当前阶段只做顺序执行。以下反馈接口预留占位（只产出字段，不触发回调）：

| 回调方向 | 触发场景 | 预留字段 |
|---------|---------|---------|
| 09 → 08 | 镜头计划不可行 | result.feedback.infeasible_shots[] |
| 11 → 09 | continuity 断裂 | result.feedback.continuity_breaks[] |
| 12 → 08 | TTS 时长与预算偏差 >20% | result.feedback.duration_deviation_pct |

## 七、技术栈

| 语言 | 职责 |
|------|------|
| Python 3.12 | 模块实现、jobctl、Gate 引擎 |
| Bash | E2E 编排脚本 |
| FFmpeg | 视频/音频处理 |
| Edge-TTS | 语音合成 |
| Claude API | LLM 推理（05/06/08） |

## 八、文件索引

### 核心框架
```
movie_pipeline/jobctl/constants.py    # STAGE_MODULES, STAGE_GATES 映射
movie_pipeline/jobctl/commands.py     # init, merge-result, validate, checkpoint, approve
movie_pipeline/jobctl/evaluator.py    # Gate 评估引擎
movie_pipeline/jobctl/gate_loader.py  # Gate YAML 加载
```

### 契约
```
contracts/script-segments.schema.json  # 08 输出
contracts/shot-plan.schema.json        # 09 输出
contracts/edl-timeline.schema.json     # 11 输出
contracts/content-profile.schema.json  # 04 输出
contracts/input-manifest.schema.json   # 模块输入清单
```

### Gate 定义
```
gates/G-Ingest.yaml ~ G-Render.yaml   # 11 个 Gate YAML
```

### 运行入口
```
scripts/run_e2e.sh                     # E2E 执行脚本
```

> 详细模块设计参见 `docs/modules/*.md`，实现规格参见 `docs/specs/*.md`。
> 历史文档备份：`docs/archive/`。
