# 学术论文参考

> 更新: 2026-03-14 | 维护者: Jimi

---

## 1. ESA: Energy-Based Shot Assembly Optimization

> **论文**: ESA: Energy-Based Shot Assembly Optimization for Automatic Video Editing
> **作者**: Yaosen Chen, Wei Wang, Tianheng Zheng, Xuming Wen, Han Yang, Yanru Zhang
> **机构**: Sobey Media Intelligence Lab + 电子科技大学 + 四川大学
> **链接**: https://arxiv.org/abs/2511.02505 (2025-11)

### 核心贡献

用能量函数优化视频镜头组装，替代传统的人工排列。

### 方法流程

```
LLM 生成脚本
  │
  v
Visual-Semantic Matching
  ├─ 脚本段落 → 语义向量
  ├─ 视频库镜头 → 视觉+语义特征
  └─ 匹配得到 candidate shot subsets
  │
  v
参考视频分析
  ├─ 镜头分割+标注 (shot size, camera motion, semantics)
  └─ 提取编辑风格属性
  │
  v
Energy-Based Model
  ├─ 学习参考视频的镜头组装风格
  ├─ 对候选镜头序列评分
  └─ alignment with reference style
  │
  v
Shot Assembly Optimization
  ├─ 多语法规则组合
  └─ 输出：符合参考风格的镜头序列
```

### 关键特征提取

| 属性 | 提取方法 |
|------|---------|
| Shot Size | 景别分类 (远/全/中/近/特写) |
| Camera Motion | 运镜检测 (推/拉/摇/移/固定) |
| Semantics | CLIP/视觉语义嵌入 |

### 对 Module 09 的启示

- 当前 Module 09 用规则匹配选镜头，ESA 用能量函数全局优化
- 可引入镜头属性（景别、运镜）作为选择维度
- Visual-semantic matching 可替代关键词匹配实现语义级镜头选择
- **远期方向**：ROI 较高的升级在于引入 coverage + diversity 联合优化

---

## 2. VideoAgent: All-in-One Agentic Framework

> **论文**: VideoAgent: All-in-One Agentic Framework for Video Understanding and Editing
> **机构**: 多所大学联合
> **会议**: ICLR 2026 (under review)
> **链接**: https://openreview.net/forum?id=cTqGsLYkRl

### 核心贡献

多 Agent 协调框架，30+ 专业 editing agent 协同工作。

### 架构

```
用户 Prompt
  │
  v
Intent Parsing Agent
  ├─ 解析编辑意图
  └─ 过滤相关工具
  │
  v
Shot Planning Agent
  ├─ 叙事连贯性规划
  └─ Cross-modal retrieval 匹配视觉内容
  │
  v
Self-Reflective Graph Orchestration
  ├─ 动态组装编辑管线
  ├─ Agent 之间协调
  └─ 自反思纠错
  │
  v
30+ Specialized Editing Agents
  └─ 各自处理特定编辑任务
```

### 两大创新

1. **Shot Planning + Cross-modal Retrieval**: 先规划镜头再检索匹配，确保叙事连贯
2. **Self-Reflective Graph**: Agent 编排不是固定管线，而是动态图，支持自纠错

### 对我们的启示

- 我们的 19 模块架构已接近 multi-agent 理念
- Cross-modal retrieval 是 Module 09 的远期升级方向
- Self-reflective 循环类似 Gate 失败后重试，但更智能

---

## 3. Shot-by-Shot: Film-Grammar-Aware Audio Description

> **论文**: Shot-by-Shot: Film-Grammar-Aware Training-Free Audio Description Generation
> **作者**: Junyu Xie, Tengda Han, Max Bain 等
> **机构**: University of Oxford
> **链接**: https://github.com/Jyxarthur/shot-by-shot (2025)
> **本地克隆**: ~/git/project/shot-by-shot/

### 核心贡献

感知电影语法（镜头语法）的音频描述自动生成，无需训练。

### 电影语法要素

| 要素 | 说明 | 检测方法 |
|------|------|---------|
| Shot Boundary | 镜头边界 | TransNet v2 |
| Shot Scale | 景别 (ELS/LS/MS/MCU/CU) | 分类模型 |
| Camera Motion | 运镜 (static/pan/tilt/zoom) | 光流分析 |
| Character | 人物识别 | 人脸检测+追踪 |

### 对 Module 03/05 的启示

- 镜头语法感知可增强场景分析质量
- Shot scale + camera motion 可作为 shot-plan 的排序依据
- 无训练方案（training-free）适合我们的轻量级架构

---

## 4. Prompt-Driven Agentic Video Editing System

> **论文**: Prompt-Driven Agentic Video Editing System: Autonomous Comprehension of Long-Form, Story-Driven Media
> **作者**: Zihan Ding, Xinyi Wang, Junlong Chen 等
> **机构**: UBC + Bristol + Cambridge
> **链接**: https://arxiv.org/html/2509.16811v1 (2025-09)

### 核心贡献

解决长视频编辑的认知负担：搜索、分镜、排序的自动化。

### 关键观点

- 创作者的真正瓶颈不是 UI 复杂度，而是**搜索/分镜/排序的认知负担**
- Prompt 驱动可以将高层意图转化为具体编辑操作
- 长视频理解需要跨镜头的叙事记忆

### 对我们的启示

- Module 08（导演模式）已解决了"意图→操作"的转换
- 长视频叙事记忆与我们的 scene_index + sequence_index 思路相似
- **验证了我们的架构方向是正确的**

---

## 5. StoryToolkitAI

> **项目**: https://github.com/octimot/StoryToolkitAI (917 stars, GPL-3.0)
> **本地克隆**: ~/git/project/StoryToolkitAI/

### 定位

AI 驱动的电影剪辑辅助工具，集成 DaVinci Resolve。

### 关键能力

- **Whisper 转录**: 多语言语音识别
- **语义搜索**: Sentence-transformers 嵌入 + 相似度检索
- **ChatGPT 对话**: 基于转录内容的对话式编辑辅助
- **DaVinci Resolve 集成**: 通过 Resolve API 操作时间线/标记

### 对我们的启示

- 语义搜索素材是 Module 09 的远期方向
- DaVinci Resolve 集成可作为专业输出格式参考
- Sentence-transformers 嵌入比关键词匹配更准确
