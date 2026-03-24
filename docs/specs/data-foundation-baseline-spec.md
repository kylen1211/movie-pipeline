# 数据基础层基线草案（Data Foundation Baseline）

> 版本: Draft 0.1 | 日期: 2026-03-20 | 作者: Jimi
>
> **定位**: 定义 movie-pipeline 在创作层之前的“数据基础层”职责、分层、输入源、审核包、确认门、冻结规则与回流机制。
>
> **目标**: 先把“影片事实、故事框架、关键风险”整理成可审核、可冻结、可局部补洞的基线数据，避免 05/06/08/09/11 在各自阶段继续补事实、补理解、补边界。

---

## 一、为什么需要数据基础层

当前流水线已经能出片，但多轮验证显示，成片质量的主瓶颈不在下游执行，而在上游数据不完整、不稳定、不可追溯：

- 看片理解结果看似有结论，但缺少关键证据和全局框架
- 不同阶段不断重新解释上一阶段结果，语义逐层漂移
- 问题往往到写稿、选画面、组装甚至成片时才暴露
- 缺什么补什么，永远补不完，且返工成本不断上升

因此需要在 `00-ingest` 之后、所有生成性模块之前，建立独立的数据基础层。

它不是“提前完成创作”，而是把后续创作依赖的基础数据先做成一个**可审核、可冻结、可回流**的真相层。

---

## 二、设计目标

数据基础层要同时满足 5 个目标：

1. **事实先于创作**
   - 先确认原片里有什么，再讨论怎么讲
2. **原片优先，外部增强**
   - 外部资料帮助理解故事，但不能覆盖原片事实
3. **可审核**
   - 不只产机器 JSON，还必须产可读审核包，支持快速人工确认整体框架
4. **可冻结**
   - 通过确认门后，下游不得私自改写基础事实
5. **可局部补洞**
   - 整体框架先确认，局部缺失允许后续小步补齐，不再全链路返工

---

## 三、非目标

数据基础层**不负责**以下事项：

- 不负责旁白文风与修辞设计
- 不负责最终镜头顺序、节奏、转场决策
- 不负责最终 EDL 组装与渲染
- 不负责将抽象主题直接包装成当前画面事实
- 不负责替代 05/06/08 的创作职责

一句话：

> 数据基础层负责“确认世界”，创作层负责“组织讲法”，执行层负责“照图施工”。

---

## 四、输入源分级

数据基础层同时接收原片与外部资源，但必须严格分级。

### 4.1 一级：原片事实源（最高优先级）

包含：

- 原视频
- 音轨
- 字幕 / ASR
- shot 切分
- keyframe
- 时间码

用途：

- 定义“画面里真的出现了什么”
- 定义“对白/动作/时间范围到底在哪里”

规则：

- 一级事实源优先级最高
- 下游不得用外部资料覆盖一级事实源

### 4.2 二级：高可信外部知识源

包含：

- 官方剧情简介
- Wikipedia Plot
- TMDb / IMDb 角色与演员信息
- screenplay / 剧本（如可获取）
- 官方设定资料

用途：

- 帮助理解整体故事框架、角色身份、关键节点、叙事阶段

规则：

- 可增强解释，不可替代原片事实
- 若与一级事实冲突，必须标记冲突，不得静默覆盖

### 4.3 三级：创意参考源

包含：

- 其他 recap 视频
- 影评 / 评论文章
- 社区讨论 / fandom

用途：

- 只作为创意参考或主题提示

规则：

- 不进入事实层
- 不作为故事确认依据
- 不直接进入下游硬契约字段

---

## 五、分层结构

数据基础层建议拆为 4 层。

### L0 — Media Ground Truth（原始媒体事实层）

职责：保存最接近原片的可重放事实。

包含：

- shot / cut / time span
- keyframe / keyframe timestamp
- subtitle / ASR span
- media metadata
- 音频时段与基础质量信息

特点：

- 最少解释
- 可复算、可回放、可重建
- 任何后续判断都可回指到这里

### L1 — Observational Index（观测索引层）

职责：记录“看到了什么”，允许有限标签，不进入创作判断。

包含：

- characters
- action
- setting
- has_dialogue
- audio_usable
- has_title_card
- visual_keywords
- shot_scale / color_tone / visual_pace
- description_verified
- visual_coverage
- confidence

特点：

- 仍然以观测为主
- 可带置信度与验证状态
- 是故事理解的直接底座

### L2 — Reconciled Story Model（融合故事模型层）

职责：把原片事实与外部知识对齐后，形成已确认的故事框架。

包含：

- 主线一句话
- 角色卡
- 关键节点
- chapter / section
- plot_role
- importance
- flashback
- mood arc
- external dependency
- conflict / unknown / confidence

特点：

- 这是“需求澄清 + 需求确认”的结果层
- 允许解释，但必须能回指 L0/L1 与外部知识来源

### L3 — Planning Reference Layer（规划引用层）

职责：为 B/C/D 提供可直接消费的规划引用对象，但不允许跳过前两层自造世界观。

包含：

- story skeleton
- selected shots
- hook candidates
- planned_shots
- binding_reason
- visual_anchor_sec
- preferred_source_range
- fallback candidates

特点：

- 是创作层与执行层的接口层
- 必须引用 L1/L2 的实体与结论

---

## 六、完整流程

### Step 1 — 原片采集

产出：L0 基础材料

任务：

- 切 shot
- 提 keyframe
- 对齐字幕 / ASR
- 记录基础媒体元数据

### Step 2 — 原片观测标注

产出：L1 观测索引

任务：

- 标注角色、动作、地点、可用性、画面特征
- 记录 description_verified / confidence / visual_coverage

### Step 3 — 外部知识采集与结构化

产出：外部知识包

任务：

- 提取剧情梗概、角色关系、关键节点、叙事阶段、情绪弧线
- 明确来源与可信级别

### Step 4 — 融合确认

产出：L2 融合故事模型

任务：

- 原片事实与外部知识对齐
- 标记 confirmed / source_only / external_only / conflict / unknown
- 生成故事框架与角色卡

### Step 5 — 人工审核包生成

产出：可读审核包

任务：

- 把 L2 压成给人看的故事确认稿
- 让审核者快速判断整体框架是否成立

### Step 6 — 确认门

产出：confirmed foundation baseline

任务：

- 人工审核通过 / 打回
- 通过后冻结关键字段

### Step 7 — 规划引用产出

产出：L3 规划引用对象

任务：

- 在已确认基础上产出 story skeleton / planned references
- 供 05/06/08/09 使用

### Step 8 — 回流与局部补洞

产出：修订版 baseline

任务：

- 后续发现问题时，仅回退到对应层修正
- 不默认全链路重做

---

## 七、核心对象（最小落地范围）

Draft 0.1 阶段建议先聚焦 5 个对象。

### 7.1 `SourceEvidenceRecord`

记录原片事实与时间锚点。

最小必填：

- `source_id`
- `source_type`
- `time_range`
- `shot_ids`
- `keyframe_refs`
- `dialogue_refs`
- `confidence`

### 7.2 `ObservationRecord`

记录观测索引结果。

最小必填：

- `entity_id`
- `characters`
- `action`
- `setting`
- `has_dialogue`
- `audio_usable`
- `description_verified`
- `visual_coverage`
- `evidence_refs`

### 7.3 `StoryModelRecord`

记录融合后的故事框架。

最小必填：

- `chapter_id`
- `narrative_goal`
- `plot_role`
- `importance`
- `key_events`
- `character_states`
- `evidence_refs`
- `status`

### 7.4 `ReviewDecision`

记录人工审核结论。

最小必填：

- `review_target`
- `decision`
- `issues`
- `must_fix`
- `optional_fix`
- `reviewer`
- `timestamp`

### 7.5 `PlanningReference`

记录供创作层直接消费的规划引用。

最小必填：

- `reference_id`
- `chapter_id`
- `target_shots`
- `binding_reason`
- `visual_anchor_sec`
- `preferred_source_range`
- `fallback_candidates`

---

## 八、人工审核包（必须产出）

数据基础层不能只输出机器 JSON，必须同时输出人工审核包。

### 8.1 审核包目标

让审核者在最短时间内确认：

1. 整体故事是否抓对
2. 关键人物和关系是否抓对
3. 关键节点是否遗漏
4. 压缩后的故事框架是否成立

### 8.2 审核包结构

#### A. 故事总览

- 主线一句话
- 压缩后章节结构
- 3-7 个关键节点

#### B. 角色总览

- 角色名
- 身份 / 关系
- 功能
- 易混淆点

#### C. 关键情节清单

- 必保留
- 可压缩
- 可丢弃
- 风险点

#### D. 数据质量摘要

- coverage
- unknown count
- conflict count
- low confidence items
- external dependency ratio

#### E. 风险提示

- 哪些地方后续最容易音画错配
- 哪些地方只能写 narrative_bridge
- 哪些地方应强制人工快审

---

## 九、确认门（进入创作前的强制检查）

在进入 B/C 前，必须通过数据基础层确认门。

### 9.1 必检项

1. **主线正确**
2. **关键角色关系正确**
3. **关键节点无明显遗漏**
4. **压缩后的整体框架成立**

### 9.2 通过条件

满足以下条件即可通过：

- 故事主线无方向性错误
- 核心角色命名和关系无明显错误
- 关键节点可覆盖主要故事流
- 高风险 conflict 项已显式列出
- unknown 项不会直接破坏后续主线创作

### 9.3 不通过动作

若任一项不通过：

- 不进入 05/06/08
- 回退到对应数据层修正
- 更新审核包后再复审

---

## 十、冻结规则

确认门通过后，以下内容冻结。

### 10.1 冻结项（下游不得私改）

- 原片事实字段（时间码、shot/span、keyframe 引用）
- 已确认角色身份与关键关系
- 已确认关键节点与章节骨架
- confirmed / conflict / unknown 状态

### 10.2 可细化项（下游允许扩展）

- 文案修辞
- 叙述方式
- 画面绑定细节
- 备选方案与 fallback 策略

### 10.3 明确禁止

下游不得：

- 把 external_only 直接包装成当前画面事实
- 把 unknown 当成 known 使用
- 私自重写角色名、关键节点、视觉事实

---

## 十一、回流机制

后续若发现问题，不默认全链路返工，必须按问题来源回流。

### 11.1 回流分类

- `source_evidence_issue`：原片事实采集问题
- `observation_issue`：观测标注问题
- `reconciliation_issue`：融合确认问题
- `planning_reference_issue`：规划引用问题

### 11.2 回流原则

- 只回退到最靠前、最小必要层
- 不允许直接在下游“补写事实”绕过上游修正

---

## 十二、最小落地优先级

Draft 0.1 不追求一步到位，建议按以下顺序推进。

### P0 — 先定规则

先冻结：

- 输入源分级
- 冲突状态定义
- 审核包结构
- 确认门规则
- 冻结规则

### P1 — 先做最小对象

先稳定 5 类对象：

1. 时间切分索引
2. 角色 / 实体索引
3. 事件 / 动作索引
4. 对白 / 语义索引
5. 故事骨架 / 关键节点索引

### P2 — 先服务 B/C

先让：

- 故事取舍（B）
- 写稿与画面绑定（C）

优先消费数据基础层，验证漂移是否明显下降。

### P3 — 再扩到 D/F

当 B/C 稳定后，再让对齐、组装、审核进一步依赖该层。

---

## 十三、当前版本结论

这份草案的核心判断是：

> movie-pipeline 下一阶段的主线，不是继续让后续模块补洞，而是先建立“数据基础层 + 人工审核包 + 确认门”。

只要整体故事框架与关键数据先被确认，后续剩余问题就会从“系统性漂移”降级为“局部小量补洞”。

这是当前最值得优先投入的架构方向。
