# 参考资料索引

> 更新: 2026-03-14 | 维护者: Jimi
>
> 参考入口页：项目内部文档索引 + 外部竞品/学术参考资料。

---

## 项目内部文档入口

当前推荐阅读顺序：

1. `docs/business-architecture.md` — 当前业务真相源
2. `docs/development-plan.md` — 当前执行驾驶舱
3. 对应 `docs/modules/*.md` / `docs/specs/*.md` — 模块设计与技术契约
4. `docs/architecture.md` — 当前全局架构、模块清单与输入输出总览
5. `docs/progress-stable-quality.md` — 历史质量快照与验收证据（按需查看）

---

## 外部竞品与参考资料

> 2026-03-14 新增。从业界搜集的关键参考项目，按优先级排序。
> 本地克隆位置: `~/git/project/{项目名}/`

### 同赛道竞品（影视解说自动化）

| 项目 | Stars | 定位 | 关键价值 | 文档 |
|------|-------|------|---------|------|
| **NarratoAI** | 8.3k | 一键影视解说+自动剪辑 | 单体编排，架构≈我们早期废弃的 video-factory。可借鉴点：OST 三模式（逐片段控制原声/TTS/混合）、TTS 锚定策略（音频决定视频裁剪）。无质量门禁、无冻帧兜底、无 Source QC | [详细分析](competitors/narratoai.md) |
| **pyvideotrans** | 7.2k | 视频翻译配音 | **6 种音视频时长不匹配策略**（加速/慢速/定格/截断/混合/静音填充）；`tpad=stop_mode=clone` 冻帧兜底；业界最完善的同步方案 | [详细分析](competitors/pyvideotrans.md) |
| **MoneyPrinterTurbo** | 49k | 全自动短视频生成 | **音频驱动组装**（以 audio_duration 为基准）；`itertools.cycle` 循环填充；Edge TTS 词级时间戳 | [详细分析](competitors/moneyprinterturbo.md) |

### 学术论文与研究工具

| 项目/论文 | 来源 | 关键贡献 | 与我们的关联 | 文档 |
|----------|------|---------|-------------|------|
| **ESA: Energy-Based Shot Assembly** | arXiv 2511.02505 | 能量函数优化镜头排列；visual-semantic matching；shot size/camera motion 属性 | Module 09 镜头选择算法的远期升级方向 | [详细分析](competitors/academic-papers.md#1-esa-energy-based-shot-assembly-optimization) |
| **VideoAgent** | ICLR 2026 | 多 Agent 协调框架；shot planning agent + cross-modal retrieval；自反思图编排 | 验证了我们的多模块架构方向 | [详细分析](competitors/academic-papers.md#2-videoagent-all-in-one-agentic-framework) |
| **Shot-by-Shot** | arXiv 2025 | Film-grammar-aware 解说生成；镜头语法感知（景别/运镜） | Module 03/05 场景分析增强 | [详细分析](competitors/academic-papers.md#3-shot-by-shot-film-grammar-aware-audio-description) |
| **Prompt-Driven Agentic Editing** | arXiv 2509.16811 | 长视频理解 + prompt 驱动自主编辑 | 验证我们导演模式（Module 08）的架构正确性 | [详细分析](competitors/academic-papers.md#4-prompt-driven-agentic-video-editing-system) |
| **StoryToolkitAI** | GitHub 917★ | AI 剪辑辅助；Sentence-transformers 语义搜索；DaVinci Resolve 集成 | 语义搜索素材的远期参考 | [详细分析](competitors/academic-papers.md#5-storytoolkitai) |

### 关键技术方案速查

| 问题 | 业界标准方案 | 来源 |
|------|------------|------|
| 视频比旁白短（旁白截断） | `ffmpeg -vf tpad=stop_mode=clone:stop_duration=N` 冻帧末帧 | pyvideotrans / FFmpeg 官方 |
| 音频比视频短 | `pydub.AudioSegment.silent(duration=diff)` 追加静音 | pyvideotrans / NarratoAI |
| 素材不够填满音频 | `itertools.cycle(clips)` 循环复用 | MoneyPrinterTurbo |
| 时长决策主轴 | 以 TTS/audio 时长为基准，视频裁剪适配 | NarratoAI OST=0/2 / MoneyPrinterTurbo |
| 镜头选择优化 | 能量函数 + visual-semantic matching | ESA 论文 |

---

## 模块参考说明

旧版模块文档中的"参考资料索引（#⓪-#⑱）"链接，当前统一落到本页。

扩展模块参考资料建议：

1. 在对应模块文档中补"当前阶段状态补充"或"与设计的差异"
2. 在对应 spec 文档中补技术约束
3. 验收/证据材料回写到 `docs/progress-stable-quality.md`
