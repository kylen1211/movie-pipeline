# Pipeline 数据契约 — 步骤间接口标准

> 版本: 2.2 | 日期: 2026-03-17 | 作者: Jimi
>
> 定义 A→F 每步的输入/输出数据格式和颗粒度。
> 下游步骤只依赖上游的契约输出，不做额外猜测。
>
> **设计原则**: 像敏捷开发的接口契约——每步交付的数据必须是下游能直接使用的精度，
> 不能是"一大块内容你自己看着办"。
>
> **视觉定位事实源原则**: `target_shots[0]`、`visual_anchor_sec`、`preferred_source_range` 共同构成句子级视觉定位事实源，由 C 层生产。D 只做校验与标准化，F 围绕 anchor 进行剪辑，验证以 anchor 为主。下游不得重新推断并覆盖上游定位语义。
>
> **视觉基准线原则 (v2.2 新增)**: 原始视频是唯一事实来源。旁白、镜头选择、视觉描述必须基于源视频 keyframe 中实际可见的内容，禁止基于文字描述进行推演、放大或想象。A 层 keyframe 图片是视觉基准线，C 层必须看帧写稿。
>
> **变更历史**:
> - v2.2 (2026-03-17): 视觉基准线重构 — C 层必须看帧写稿, 新增旁白密度约束, A 层验证增强, 可见性边界三级约束, D 层规则校验增强。E2E 验证完成: 78 帧 VLM 审查 78.2% match / 94.9% acceptable, 8/10 回归指标通过, stream_sync 0.016s
> - v2.1: 视觉定位事实源重构 — C 层升级为唯一定位权威, D 改为校验层, F anchor 居中, VLM anchor 点验证

---

## 核心颗粒度单位

| 单位 | 定义 | 典型时长 |
|------|------|---------|
| **shot** | 一个连续摄影机镜头（两个剪切点之间） | 2-15s |
| **sentence** | 旁白中的一个完整语句 | 2-8s |

> **不使用 scene (场景) 作为基础单位。** scene 跨度 30-100s，精度不足以支撑音画对位。
> shot 是视频编辑的最小原子单位，sentence 是旁白的最小原子单位。
> 两者时长量级接近（2-15s vs 2-8s），天然适合一一映射。

---

## E2E 教训：为什么需要 shot 级别

第一轮 E2E 使用 20 个 scene（平均 44s/个）作为匹配单位，
渲染后对 15 个关键时间点抽帧验证音画对位，通过率仅 35%。

根因：旁白引用精度（句子级 ~3-5s）与画面数据精度（scene 级 ~44s）
差了 **10 倍**，EDL builder 从 scene 起点盲切，无法命中正确画面。

Sintel (888s) 经 FFmpeg scene detection 实测有 **98 个 shot**（可用 ≥1s 的 87 个，
平均 10.1s），精度比 20 个 scene 提升 **5 倍**。

---

## 步骤 A — 看片笔记（Shot Archive）

### 输入

| 字段 | 来源 | 说明 |
|------|------|------|
| source_video | 用户提供 | 原片文件路径 |
| external_reference | 用户提供/自动获取 | 影片基本资料（剧情梗概、角色列表） |

### 处理

1. **自动 shot 检测** — FFmpeg `select='gt(scene,T)'` 或 PySceneDetect，获取每个 shot 的精确 in/out
2. **过滤** — 丢弃 duration < 1.0s 的 shot（闪帧/快切，不适合解说配图）
3. **抽取代表帧** — 每个 shot 取代表帧：duration ≤ 10s 取中间帧（1 张）；duration > 10s 每 5s 采样一张，存入数组
4. **内容标注** — 多模态 LLM 看 keyframe + 时间位置 + 外部参考，标注每个 shot 的内容

### 输出: `shot-archive.json`

```json
{
  "schema_version": "2.0",
  "source_video": "sintel_1080p.mp4",
  "source_duration_sec": 888.0,
  "detection_threshold": 0.3,
  "total_shots": 87,
  "shots": [
    {
      "shot_id": "shot_014",
      "in_point": 57.083,
      "out_point": 59.375,
      "duration": 2.292,
      "keyframe_paths": ["keyframes/shot_014_mid.jpg"],
      "effective_content_start": null,
      "description_verified": true,
      "characters": ["sintel"],
      "action": "Sintel walks away from defeated gatekeeper without looking back",
      "setting": "desert_village_gate",
      "mood": "determined",
      "visual_keywords": ["walking away", "spear", "desert", "gate"],
      "story_beat": "Sintel's hardness established — no backward glance",
      "is_flashback": false,
      "has_dialogue": false,
      "has_title_card": false
    }
  ]
}
```

### 字段规格

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| shot_id | string | ✅ | `shot_NNN` 格式，按时间顺序编号 |
| in_point | float | ✅ | 源视频起始秒，精确到 ms |
| out_point | float | ✅ | 源视频结束秒，精确到 ms |
| duration | float | ✅ | out_point - in_point |
| keyframe_paths | string[] | ✅ | 代表帧文件相对路径数组；duration ≤ 10s: 1 张（中间帧）；duration > 10s: 每 5s 采样一张 |
| effective_content_start | float \| null | ✅ | 从 in_point 起算、首个非黑帧的偏移秒数。检测方式：若 in_point 处帧平均亮度 < 15/255，每次前进 0.5s 直至非黑帧（最大 5s）。若 in_point 处已是有效内容则为 null |
| description_verified | bool | ✅ | VLM 交叉验证结果：keyframe 与 action 描述一致为 true，不一致为 false |
| characters | string[] | ✅ | 可识别的角色名（空数组 = 无人物） |
| action | string | ✅ | 一句话描述画面中正在发生的动作 |
| setting | string | ✅ | 场景环境（如 desert_village, snow_mountain, cave_interior） |
| mood | string | ✅ | 情绪氛围（如 tense, tender, grief） |
| visual_keywords | string[] | ✅ | 视觉关键词，供下游搜索匹配 |
| story_beat | string | ✅ | 这个镜头在叙事中的作用 |
| is_flashback | bool | ✅ | 是否闪回 |
| has_dialogue | bool | ✅ | 是否有角色对白 |
| has_title_card | bool | ✅ | 是否为字幕卡/片头片尾/演职员表 |

### 质量门禁

- 每个 shot 的 action 不能为空
- has_title_card = true 的 shot 后续步骤不选用
- characters 中的名字必须与 external_reference 中的角色列表一致
- keyframe 质量检查 — keyframe 平均亮度 < 15/255 或模糊度超标时，从 shot 内重新采样，最多重试 3 次
- VLM 标注交叉验证 — 标注完成后，用独立 VLM 调用验证 keyframe 与 action 描述一致性。不一致的标记 `description_verified: false`
- VLM 验证增强 (v2.2 新增):
  - 验证时必须检查以下一致性维度:
    - characters 字段中的角色与 keyframe 中可识别角色一致
    - 当 characters 包含体型/年龄描述 (如 adult_dragon vs baby_dragon) 时，VLM 须确认画面中生物体型与标注一致
    - action 描述的动作在 keyframe 中可见或可合理推断
  - description_verified 判定标准:
    - true: 所有一致性维度通过
    - false: 任一维度不通过 + 新增 `verification_issues` 字段记录具体不一致项
  - 视觉覆盖度标记 — 当 shot.duration < 3s 且仅有 1 keyframe 时，新增 `visual_coverage: "sparse"` 字段，提示下游该 shot 视觉信息有限

---

## 步骤 B — 取舍（Selection）

### 输入

| 字段 | 来源 |
|------|------|
| shot_archive | A 的输出 |
| external_reference | 影片资料 |
| target_duration_min | 目标成品时长（如 10 分钟） |

### 输出: `story-skeleton.json`

```json
{
  "schema_version": "2.0",
  "target_duration_min": 10,
  "structure": [
    {
      "chapter_id": "ch_001",
      "chapter_label": "Hook",
      "section": "opening",
      "narrative_goal": "Cold open from the ending — Sintel kills the dragon, recognizes the horror",
      "selected_shots": ["shot_096", "shot_097"],
      "estimated_duration_sec": 30
    }
  ],
  "excluded_shots": [
    {
      "shot_id": "shot_001",
      "reason": "title_card"
    }
  ],
  "total_selected_shots": 45,
  "estimated_total_duration_sec": 600
}
```

### 字段规格

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| chapter_id | string | ✅ | 章节 ID |
| chapter_label | string | ✅ | 章节名 |
| section | enum | ✅ | opening / development / climax / resolution |
| narrative_goal | string | ✅ | 这个章节要讲什么，一句话 |
| selected_shots | string[] | ✅ | 该章节使用的 shot_id 列表，按叙事顺序 |
| estimated_duration_sec | float | ✅ | 该章节的预估时长 |

### 质量门禁

- 不得选用 has_title_card = true 的 shot
- 必须有 opening 段（Hook）
- selected_shots 中的 shot_id 必须全部存在于 shot_archive

---

## 步骤 C — 写稿（Narration Script）

### 输入

| 字段 | 来源 |
|------|------|
| story_skeleton | B 的输出 |
| shot_archive | A 的输出 |

### 输出: `narration-sentences.json`

> **关键变化**：颗粒度从 segment（5段）降到 **sentence（~80句）**。
> 每句话写的时候就知道它对应哪个 shot，不是写完再去找。

```json
{
  "schema_version": "2.2",
  "total_sentences": 82,
  "total_words": 1550,
  "chapters": [
    {
      "chapter_id": "ch_001",
      "chapter_label": "Hook",
      "sentences": [
        {
          "sentence_id": "s001",
          "text": "She drove a blade straight through its heart.",
          "word_count": 8,
          "target_shots": ["shot_096"],
          "visual_intent": "Sintel thrusts spear into dragon — the kill moment",
          "emotion": "shock",
          "visual_anchor_sec": 703.5,
          "preferred_source_range": {"start_sec": 700.292, "end_sec": 710.042},
          "keyframe_index": 0,
          "intent_basis": "visible_fact",
          "sentence_type": "visual_bound",
          "evidence_basis": "image_derived"
        },
        {
          "sentence_id": "s002",
          "text": "Then she saw it — a scar on the wing.",
          "word_count": 9,
          "target_shots": ["shot_097"],
          "visual_intent": "Close-up of scar on fallen dragon's wing",
          "emotion": "dread",
          "visual_anchor_sec": 712.3,
          "preferred_source_range": {"start_sec": 711.0, "end_sec": 714.0},
          "keyframe_index": 0,
          "intent_basis": "temporal_inference",
          "sentence_type": "visual_bound",
          "evidence_basis": "image_derived"
        }
      ]
    }
  ]
}
```

### 字段规格

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| sentence_id | string | ✅ | `sNNN` 格式，全文唯一 |
| text | string | ✅ | 旁白原文（英文） |
| word_count | int | ✅ | 词数 |
| target_shots | string[] | ✅ | 这句话描述的画面对应的 shot_id（1-3 个） |
| visual_intent | string | ✅ | 这句话播放时画面应该呈现什么 |
| emotion | string | ✅ | 这句话的情绪 |
| visual_anchor_sec | float | ✅ | 主 shot 内最能代表句子视觉语义的时间点（源视频绝对秒数）。必须满足 preferred_source_range.start_sec <= visual_anchor_sec <= preferred_source_range.end_sec |
| preferred_source_range | {start_sec: float, end_sec: float} | ✅ | 必填。围绕 visual_anchor_sec 的推荐取样窗口。短 shot (duration ≤ 预估句子时长) 填 [in_point, out_point] 使用 shot 全长；长 shot 以 anchor 为中心截取预估时长窗口。 |

### 约束

- target_shots 必须来自 B 步骤 selected_shots 中的 shot_id
- target_shots 不能为空数组——每句话必须有画面锚点
- visual_anchor_sec、preferred_source_range、target_shots 三字段构成视觉定位主数据，必须语义一致
- preferred_source_range.start_sec <= visual_anchor_sec <= preferred_source_range.end_sec

#### 视觉基准线规则 (v2.2 新增)

写稿时必须以 shot_archive 的 **keyframe 图片**作为视觉基准线，不得仅依赖文字描述。

1. **看帧写稿**: 旁白 visual_intent 只能描述 keyframe 中实际可见的视觉内容，禁止基于文字描述（action/visual_keywords）进行推演、放大或想象
2. **keyframe 绑定**:
   - 长镜头 (duration > 10s) 有多张 keyframe: 每句旁白必须指定 `keyframe_index`（引用哪张 keyframe）
   - 短镜头 (duration ≤ 10s) 仅 1 张 keyframe: 隐式绑定唯一 keyframe
3. **anchor 动态窗口**: visual_anchor_sec 必须在对应 keyframe_timestamp ± `anchor_window` 范围内
   - anchor_window = `min(max(shot.duration × 0.2, 1.0), 4.0)`
   - 短镜头允许更宽（如 3s shot → ±1s），长镜头限制漂移（如 30s shot → ±4s）
4. **未验证 shot 限制**: 当 A 层 description_verified = false 时，C 层必须独立查看 keyframe 图片后再决定是否使用该 shot
5. **稀疏覆盖警告**: 当 A 层 visual_coverage = "sparse" 时，C 层应谨慎使用该 shot，避免对有限画面过度描述

#### 可见性边界约束 (v2.2 新增)

`visual_intent` 中的视觉描述必须标注可见性级别:

| 级别 | 含义 | 约束 |
|------|------|------|
| `visible_fact` | keyframe/anchor 帧中直接可见的内容 | 必须有 keyframe 图片证据 |
| `temporal_inference` | 同 shot 局部时间上下文可合理推断 | 允许，但需要与 shot 的 action 描述一致 |
| `story_inference` | 来自上下文叙事推断，画面中不可见 | **禁止包装成当前画面事实** |

C 层必须为每句新增 `intent_basis` 字段，标注 visual_intent 的可见性级别。

#### 句子类型 (v2.2 新增)

每句旁白新增 `sentence_type` 字段:

| 类型 | 含义 | 约束 |
|------|------|------|
| `visual_bound` | 严格锚定当前画面，描述可见内容 | visual_intent 必须为 visible_fact 或 temporal_inference |
| `narrative_bridge` | 叙事推进/情绪渲染，不声称具体可见内容 | visual_intent 可为 story_inference，但 target_shot 仍必须合理 |

#### 单 shot 旁白密度约束 (v2.2 新增)

防止同一 shot 被过度复用导致"画面冻结感":

1. **句数硬上限**: `max_sentences_per_shot = shot.keyframe_count × 2`
   - 1 keyframe shot → max 2 sentences
   - 3 keyframe shot → max 6 sentences
   - 7 keyframe shot → max 14 sentences
2. **时长预算**: 单个 shot 承载的旁白总预估时长 ≤ `min(shot.duration × 1.25, shot.duration + 3s)`
   - 预估时长 = word_count ÷ target_WPM × 60
3. **连续复用限制**: 同一 shot_id 连续引用不得超过 **3 句**。超过时必须插入至少 1 句引用相邻 shot 的旁白
4. **超限处理**: 当超出任一限制时，C 层必须:
   - 合并句子以减少总句数，或
   - 将部分句子（优先 `narrative_bridge` 类型）分配给 story_skeleton 中相邻的 selected_shots
   - 短句快节奏（如 "She found it. / And she killed it."）可保留在音频层，但需映射到不同 shot

### 输出新增字段 (v2.2)

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| keyframe_index | int \| null | ✅ | 引用 shot_archive 中 keyframe_paths 的索引（0-based）；短镜头默认 0 |
| intent_basis | enum | ✅ | `visible_fact` / `temporal_inference` / `story_inference` |
| sentence_type | enum | ✅ | `visual_bound` / `narrative_bridge` |
| evidence_basis | enum | ✅ | `image_derived`（看帧写稿）/ `text_assisted`（参考文字辅助）|

### 质量门禁

- 总词数在 target_duration × WPM ±15% 以内
- 每个 chapter 的 selected_shots 都必须至少被一个 sentence 引用
- visual_intent 必须基于 keyframe 图片内容，而非仅 Step A 文字描述
- 当引用长镜头（>10s）且无明确 keyframe_index，触发补充 VLM 校验
- 单句词数限制 — 每句 word_count 在 5~35 范围内
- 密度门禁 (v2.2 新增):
  - 每个 shot 的引用句数不超过 `keyframe_count × 2`
  - 每个 shot 的旁白总预估时长不超过 `min(duration × 1.25, duration + 3s)`
  - 无连续 >3 句引用同一 shot
- `intent_basis = visible_fact` 的句子占比 ≥ 70%
- `evidence_basis = image_derived` 的句子占比 ≥ 80%

---

## 步骤 D — 画面校验（Shot-Sentence Validation）

### 输入

| 字段 | 来源 |
|------|------|
| narration_sentences | C 的输出 |
| shot_archive | A 的输出 |

### 处理

逐句校验 C 给出的视觉定位数据：
1. 继承 C.target_shots[0] 作为 shot_id（不得重选）
2. 继承 C.visual_anchor_sec 和 C.preferred_source_range（不得改写语义）
3. 从 shot_archive 补齐 source_in/source_out/chapter_id 等派生字段
4. 校验：
   - shot_id 存在于 shot_archive？
   - shot_id 属于当前 sentence 所在 chapter 的 selected_shots？
   - visual_anchor_sec 在 shot 的 [in_point, out_point] 范围内？
   - preferred_source_range 与 shot 时间轴有重叠？
5. 校验失败 → 标记 confidence=low + issues[]，**不自行修正**

> D **不得重选 shot、不得改写 visual_anchor_sec 语义、不得覆盖 preferred_source_range**。D 发现问题只能标记 issues，由上游 C 修正。

### 输出: `shot-sentence-mapping.json`

```json
{
  "schema_version": "2.1",
  "total_mappings": 82,
  "mappings": [
    {
      "sentence_id": "s001",
      "shot_id": "shot_096",
      "source_in": 700.292,
      "source_out": 710.042,
      "visual_anchor_sec": 703.5,
      "preferred_source_range": {"start_sec": 700.292, "end_sec": 710.042},
      "confidence": "high",
      "issues": [],
      "match_reason": "inherited from C.target_shots, validation passed"
    },
    {
      "sentence_id": "s002",
      "shot_id": "shot_097",
      "source_in": 711.0,
      "source_out": 744.083,
      "visual_anchor_sec": 712.3,
      "preferred_source_range": {"start_sec": 711.0, "end_sec": 714.0},
      "confidence": "high",
      "issues": [],
      "match_reason": "inherited from C.target_shots, validation passed"
    }
  ]
}
```

### 字段规格

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| sentence_id | string | ✅ | 对应 C 输出的 sentence_id |
| shot_id | string | ✅ | 继承自 C.target_shots[0]，不得重选 |
| source_in | float | ✅ | shot 在源视频中的起始秒（= shot_archive 中的 in_point） |
| source_out | float | ✅ | shot 在源视频中的结束秒（= shot_archive 中的 out_point） |
| visual_anchor_sec | float | ✅ | 继承自 C.visual_anchor_sec，不得改写 |
| preferred_source_range | {start_sec: float, end_sec: float} | ✅ | 继承自 C.preferred_source_range，不得覆盖 |
| confidence | enum | ✅ | high: target_shot + anchor + range 均存在且全部校验通过；medium: target_shot + anchor 存在且校验通过，range 退化为 shot 全长（精度不足但合法）；low: 任一关键校验失败 |
| issues | string[] | ✅ | 校验失败项列表（通过时为空数组） |
| match_reason | string | ✅ | 校验结论说明 |

### 质量门禁

- 每个 sentence_id 必须有且仅有一条 mapping
- confidence = low 的数量不超过总数的 5%
- 章节约束 — sentence 所在 chapter 的 selected_shots 必须包含 mapping 的 shot_id。禁止跨 chapter 映射
- v2.2 新增规则校验:
  - anchor 窗口校验: visual_anchor_sec 是否在 keyframe_timestamp ± anchor_window 内
  - 密度校验: 每个 shot 的 sentence 引用计数是否超过 `keyframe_count × 2`
  - 连续复用校验: 同一 shot 连续引用是否超过 3 句
  - 可见性校验: `intent_basis = visible_fact` 的句子，其 visual_intent 是否含超出 keyframe 可见范围的推断词（如体型/距离/动态描述无 keyframe 支撑）
  - 校验不通过时标记 `confidence = low`，`issues` 记录具体违规项

---

## 步骤 E — 配音（TTS）

### 输入

| 字段 | 来源 |
|------|------|
| narration_sentences | C 的输出（text 字段） |

### 输出: `voiceover.wav` + `voiceover-sentences.json`

```json
{
  "schema_version": "2.0",
  "total_sentences": 82,
  "total_duration_sec": 582.7,
  "sentences": [
    {
      "sentence_id": "s001",
      "offset_sec": 0.0,
      "duration_sec": 2.4,
      "text": "She drove a blade straight through its heart."
    },
    {
      "sentence_id": "s002",
      "offset_sec": 2.4,
      "duration_sec": 2.8,
      "text": "Then she saw it — a scar on the wing."
    }
  ]
}
```

### 字段规格

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| sentence_id | string | ✅ | 与 C/D 输出的 sentence_id 一致 |
| offset_sec | float | ✅ | 这句话在 voiceover.wav 中的起始位置 |
| duration_sec | float | ✅ | 这句话的音频时长 |
| text | string | ✅ | 原文（用于验证一致性） |

### 质量门禁

- sentence_id 必须与 C 输出完全一致（数量、顺序）
- 双阈值规则 — 常规句间间隔 ≤ 1.0s；段落边界（chapter 切换处）间隔 ≤ 1.6s

---

## 步骤 F — 剪辑渲染（EDL + Render）

### 输入

| 字段 | 来源 |
|------|------|
| shot_sentence_mapping | D 的输出 |
| voiceover_sentences | E 的输出 |
| source_video | 原片 |
| voiceover_audio | E 的 voiceover.wav |

### 处理（纯机械，无需 LLM）

对每个 sentence：
1. 从 E 获取 `(narration_start, narration_end)` = `(offset_sec, offset_sec + duration_sec)`
2. 从 D 获取 `(source_in, source_out)`
3. 构建 clip source 范围：
   - 以 D.visual_anchor_sec 为中心，向两侧扩展 narration_duration / 2
   - 优先限制在 D.preferred_source_range 内
   - 如 shot 时长不足：允许向相邻 shot 扩展补足时长
   - 硬约束：[visual_anchor_sec - 1.0s, visual_anchor_sec + 1.0s]（核心窗口）
     必须完全位于 target shot 的 [in_point, out_point] 内。
     若核心窗口无法满足（shot 过短 < 2s），在 issues 中记录。
4. 黑帧跳过 — 最终确定的 clip source_in 处，若帧亮度 < 15/255，自动前进 0.5s 直到非黑帧（最大前进 3s）
5. 间隙处理策略 — clip 间间隙 < 1.2s: 延长前一 clip（hold last frame）；间隙 ≥ 1.2s: 添加交叉溶解转场（0.3s fade）
6. 时间值 snap 到目标帧率（25fps = 0.04s 倍数）
7. 写入 EDL，渲染

### 输出: `edl-timeline.json` + `final.mp4`

EDL 格式与现有 schema (`contracts/edl-timeline.schema.json`) 兼容。每条 clip 条目新增以下字段：

| 字段 | 类型 | 说明 |
|------|------|------|
| anchor_timeline_sec | float | visual_anchor 映射到 timeline 的位置 |
| core_region_source | [float, float] | 核心窗口在源视频的范围 [start, end] |
| used_neighbor_expansion | bool | 是否使用了相邻 shot 扩展 |

### 质量门禁

- stream_sync drift ≤ 0.5s（视频流与音频流时长差）
- 所有时间值帧对齐（0.04s 倍数 @25fps）
- 视频轨无间隙 > 2s
- 成片音画对齐验证 — 渲染后抽取 clip 的 visual_anchor_sec 映射到 timeline 的帧作为主验证帧。clip > 6s 时额外在 25%/75% 位置抽辅助帧。主验证帧必须通过 VLM 验证与 visual_intent 的匹配度。辅助帧仅作告警，不直接判 FAIL。总体通过率 ≥ 80%。

---

## 步骤间数据流总览

```
                    shot_archive.json
  source_video ──→ [A 看片] ──→ (87 shots, 每个有 in/out + 内容标注)
                         │
                         ▼
  external_ref ──→ [B 取舍] ──→ story-skeleton.json
                         │       (chapters + selected_shots)
                         ▼
  shot_archive ──→ [C 写稿] ──→ narration-sentences.json
                         │       (82 sentences, 每句有 target_shots)
                         ▼
   shot_archive ──→ [D 校验] ──→ shot-sentence-mapping.json
                          │       (82 mappings: sentence → source in/out)
                         ▼
  narration    ──→ [E 配音] ──→ voiceover.wav + voiceover-sentences.json
                         │       (82 sentences 的 offset + duration)
                         ▼
  D + E        ──→ [F 剪辑] ──→ edl-timeline.json → final.mp4
                                (纯机械组装，无智能判断)
```

### 关键接口依赖

| 下游步骤 | 依赖上游 | 依赖的具体字段 |
|---------|---------|--------------|
| B | A | shot_id, action, characters, has_title_card |
| C | A + B | shot_id, **keyframe 图片**, keyframe_timestamps, action, visual_keywords + selected_shots |
| D | A + C | shot_id, in_point, out_point, keyframe_timestamps, action + sentence_id, visual_intent, target_shots, intent_basis, sentence_type |
| E | C | sentence_id, text |
| F | D + E | sentence_id → (source_in, source_out) + (offset_sec, duration_sec) |

---

## 与上一轮 E2E 的差异

| 维度 | 上一轮 (scene 级) | 本轮 (shot 级) |
|------|-----------------|---------------|
| A 输出单位 | 20 scene (avg 44s) | 87 shot (avg 10s) |
| C 输出单位 | 5 segment | ~82 sentence |
| D 匹配精度 | segment → scene | sentence → shot (精确 in/out) |
| F EDL 构建 | scene 内盲切 | sentence 对 shot 一一映射 |
| 预期通过率 | 35% (实测) | 目标 > 80% |

---

## 回归指标

### v2.1 基础指标

| 指标 | 定义 | 合格值 |
|------|------|--------|
| anchor_inside_target_shot_rate | visual_anchor_sec 落在 target shot [in_point, out_point] 内的比例 | >= 99% |
| target_shot_core_coverage_rate | 核心窗口 (anchor +/- 1s) 完全位于 target shot 内的比例 | >= 95% |
| D_validation_mismatch_rate | D 层 confidence=low 的比例 | <= 5% |
| preferred_source_range_coverage | C 输出中 preferred_source_range 非 null 的比例 | 100% |

### v2.2 新增指标

| 指标 | 定义 | 合格值 |
|------|------|--------|
| anchor_in_keyframe_window_rate | visual_anchor_sec 落在对应 keyframe_timestamp ± anchor_window 内的比例 | >= 95% |
| density_cap_compliance_rate | 所有 shot 的句数引用 ≤ keyframe_count × 2 的比例 | 100% |
| consecutive_reuse_compliance_rate | 无连续 >3 句引用同一 shot 的比例 | 100% |
| visible_fact_ratio | intent_basis = visible_fact 的句子占比 | >= 70% |
| image_derived_ratio | evidence_basis = image_derived 的句子占比 | >= 80% |
| vlm_audio_visual_match_rate | 全片 VLM 音画匹配通过率（anchor 帧 vs visual_intent） | >= 85% |

---

## ISSUE 记录

### ISSUE-001: EDL 帧对齐 (已修复)

上一轮 E2E 发现：EDL 时间值未对齐到帧边界时，FFmpeg concat 累积四舍五入误差。
修复：所有时间值 `snap()` 到 `round(t / frame_dur) * frame_dur`。
本轮 F 步骤继续执行此修复。

### ISSUE-002: C→D 视觉定位数据退化 (v2.1 修复)

v3 E2E 实测发现：
- D 层用关键词重新匹配，结果与 C 100% 一致但把 26/80 降级为 medium — 信息退化
- preferred_source_range 仅 35% 覆盖，下游从 in_point 盲切
- F 层跨 shot 边界策略导致 43/80 (54%) clip 中点帧超出目标 shot
- VLM 在中点抽帧，验证位置本身不在语义锚点上

修复：C 层升级为视觉定位唯一事实源（anchor + range 100% 必填），
D 改为纯校验层，F 围绕 anchor 居中构建，VLM 在 anchor 点抽帧。

### ISSUE-003: C 层视觉幻觉 + shot 过度复用 (v2.2 修复)

v2.1 全片 80-clip VLM 审片发现 14/80 (17.5%) 音画不匹配。

**根因 1: C 层无视觉基准线**
- C 层写稿仅参考 A 层文字描述（action/visual_keywords），从未查看 keyframe 图片
- A 层 VLM 标注存在 false positive（shot_080: 幼龙标注为成年龙，description_verified=true）
- C 层基于错误文字描述放大推演（"幼龙" → "巨龙头部刮洞顶"）
- D 层仅做元数据校验，不检查视觉内容一致性
- 错误传播链: A 标注错 → C 信任文字放大想象 → D 验元数据 pass → F 渲染出不匹配画面

**根因 2: shot 过度复用**
- shot_085 (9.75s, 1 keyframe) 被 8 句旁白引用，平均 1.22s/句
- shot_086 (34.0s, 7 keyframes) 被 7 句旁白引用
- 同一 shot 连续 7 句导致"画面冻结感"
- 无密度约束，C 层不知道"素材预算"概念

**修复方案**:
1. C 层视觉基准线规则 — 必须看 keyframe 图片写稿，anchor 动态窗口
2. 可见性边界三级约束 — visible_fact / temporal_inference / story_inference
3. 句子类型分离 — visual_bound / narrative_bridge
4. 单 shot 旁白密度约束 — 句数上限 + 时长预算 + 连续复用限制
5. A 层 VLM 验证增强 — 角色体型一致性、稀疏覆盖标记
6. D 层规则校验增强 — anchor 窗口 + 密度 + 连续复用 + 可见性推断词检查
