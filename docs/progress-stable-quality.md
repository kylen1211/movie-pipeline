# 稳定普通水准成片进度

> 更新: 2026-03-14 | 维护者: Jimi
>
> **用途**: 跟踪当前 `V0.2` 返工整治的真实状态、批次进度、问题池和验证记录。

> **说明**: 本文件保留为当前阶段的历史进度快照（archive snapshot）。后续单个设计方案的现实落地进度，统一迁移到 `docs/progress/*.md`；当前主计划与主线状态以 `docs/roadmap.md` 为准。

---

## 一、当前状态

| 版本 | 目标 | 当前状态 |
|------|------|----------|
| `V0.1` | 稳定基线版 | ✅ 已完成 |
| `V0.2` | 普通二创质量闭环 | ✅ 工程验收完成，进入质量增强 |
| `V0.3` | 多语言接入版 | ⏸️ 顺延到质量增强任务后 |

当前判断：
- 架构骨架、真实质量链、基础 TTS 和渲染能力都已具备
- Milestone A 修复了上游数据质量（Stage 5 LLM 标注、beat 绑定、segment_goal 推导）
- Milestone B 以真实 LLM 完整 run `run_20260309_003` 验证了全链路穿透有效性，Oracle 审核 PASS
- 下游质量审计已完成：字幕配音同步修复（CPS-aware re-alignment）、节奏单调性修复、voiceover_sync 检查、CPS 密度分句优化、SRT 越界修复
- parameter_map CPS-WPM 结构性矛盾已修复（Oracle 方案 B：dense=22, sparse=22, visual=17），一致性断言测试已加入（6 条参数化测试），97 测试全通过
- **B6 修复已完成**: `anchor.py` 扩展 `_collect_anchor_texts()` 读取 summary/characters，分层置信度（dialogue+summary=0.9, summary=0.6, character=0.55）
- **P1-P4 修复已完成**: 关键词匹配 bug（raw_kw 合并+blocklist+连字符拆分+角色解耦），subtitle_anchor 100%（64/64），avg_conf 0.83
- **P5-P9 句级画面对齐修复已完成**:
  - P5: Module 09 planner.py 句级 shot reordering（`_reorder_shots_by_sentence_alignment()` + `_split_text_into_sentences()`）
  - P6: Module 11 mapper.py `sentence_aligned` 标记处理（跳过聚类、保留顺序）
  - P8a-d: `sentence_aligned` 标记全链路传播（mapper→layout build_video_track→_make_video_clip→_apply_proxy_looping→split_long_clips→enforce_monotonic_source 跳过）
  - P9: `clamp_source_to_narrative_end()` 仅裁剪 out_point，超出范围 clip 删除
- **流水线重跑**: Module 09→10→11→17 全链路重跑完成，max_source_gap_sec 133.8→42.4s（阈值 90s），QC 全 PASS
- **工程验收完成**: `17-render-acceptance/final.mp4` 于 2026-03-10 23:45 重新渲染生成，哈希与旧成片不同，可追溯
- **当前进入新阶段**: 剩余问题已从“错片/错序/错位”转为“中段推进、章节桥接、结尾收束”的质量增强项

### 执行闭环规则

- 日常跟踪以共享 `TODO` 为入口
- 每启动一个批次，先更新本文档状态
- 每完成一个批次，必须同时更新：
  - 本文档对应任务状态与验证记录
  - 对应 `docs/specs/*.md` / `docs/modules/*.md`
  - `docs/roadmap.md`
  - `~/git/docs/TODO.md`
- 没有完成文档回写，不视为任务真正完成

---

## 二、批次进度面板

| 批次 | 目标 | 状态 | 验收状态 |
|------|------|------|----------|
| Batch 1 | 完整性与覆盖修复 | ✅ 已完成（候选通过） | 已通过批次验收 |
| Batch 2 | 镜头顺序与语义对齐修复 | ✅ 已完成（附残余观感备注） | 已通过批次验收 |
| Batch 3 | 字幕与语音同步修复 | ✅ 已完成（附残余断句备注） | 已通过批次验收 |
| Batch 4 | 门禁、回归与真相源硬化 | ✅ 已完成 | 已通过批次验收 |
| V0.2.1 | 成片质量增强（continuity / pacing / closure） | ✅ 当前 backlog 已收口 | 最新 strict 基线 `run_20260312_005` |
| V0.2.4 | 叙事连续性 gap 修复（LLM-driven gap threshold + bridge shot 排序 + cross-chapter monotonic skip） | ✅ 已完成 | 最新 strict 基线 `run_20260314_012` |
| Milestone A | 上游数据质量稳定化 | ✅ 已完成 | Oracle 3 轮审核 PASS |
| Milestone B | 真实 LLM E2E 验证 | ✅ 已完成 | Oracle 审核 PASS，待人工成片抽查 |
| 下游质量审计 | 字幕/节奏/配音同步审计修复 | ✅ 已完成 | Oracle 2 轮审核 PASS，Module 11→14→17 回归通过 |

---

## 三、当前问题池

### Blockers

| ID | 问题 | 证据 | 优先级 | 状态 |
|----|------|------|--------|------|
| B1 | 结尾收束不完整 | Batch 1 修复后 `source_end_sec=882.144`、`ending_coverage.passed=true`，尾段已恢复到源片末端附近 | P0 | ✅ 已关闭 |
| B2 | 核心剧情保留不足 | Batch 1 修复后 `max_source_gap_sec=89.232`，不再存在 `100s+` 无解释空洞；证据包已补齐 `>60s` gap 说明 | P0 | ✅ 已关闭 |
| B3 | 镜头顺序与语义错位 | Batch 2 回归后 `09 max_source_gap_sec=66.96`、`11 max_source_gap_sec=60.786`、`needs_review=false`；关键段已无明显时序错位，剩余 attack/chase 为观感强化项 | P0 | ✅ 已关闭（附 residual note） |
| B4 | 字幕与语音存在可感知偏差 | Batch 3 回归后 `speed_splits=0`、`max_reading_speed_cps=14.808/15.0`、`sync_drift` 通过、`<0.8s cue = 0`；剩余为少量断句美观度问题 | P1 | ✅ 已关闭（附 residual note） |
| B5 | 文档结论与产物事实冲突 | plan / progress / roadmap / TODO 之前都把 `V0.2` 记成“最终验收通过” | P0 | ✅ 已纠正 |
| B6 | Ch1-Ch2 画面叙事严重错位 | 根因: `_collect_dialogue_texts()` 忽略 summary/characters → subtitle_anchor 无命中 → 全走 beat_anchor 粗配。修复: 扩展为 `_collect_anchor_texts()` + `_collect_character_names()`，分层置信度。重跑后: subtitle_anchor=52/67(77.6%), ch_002 src 正确覆盖 186-465s。第二轮看片验收 PASS | P0 | ✅ 已关闭 |

### 工程治理问题

| ID | 问题 | 优先级 | 进入哪个批次 | 状态 |
|----|------|--------|--------------|------|
| G1 | 缺少成片完整性硬门禁 | P1 | Batch 4 | ✅ 已完成 |
| G2 | 缺少低置信片段拦截与审计 | P1 | Batch 2 / Batch 4 | ✅ 已完成（gate 收口） |
| G3 | 缺少成片级回归矩阵与 QC 报告 | P1 | Batch 4 | ✅ 已完成（Milestone B E2E 验证） |
| G4 | 上游变化后旧结论未自动失效 | P1 | Batch 4 | ✅ 已纠正 |

---

## 四、批次清单

### Batch 1. 完整性与覆盖修复

| 优先级 | 事项 | 预估 | 依赖 | 状态 |
|--------|------|------|------|------|
| P0 | 为结尾段建立完整性检查，禁止结尾脚本无对应画面 | 0.5-1d | 无 | ✅ 已落地到 `11/17` 指标与 QC |
| P0 | 补 source gap 审查，明确不可接受的大段遗漏 | 0.5-1d | 无 | ✅ 已落地到 `09/11` 全局 gap 指标 |
| P0 | 针对 `Sintel` 做原片 vs 成片结尾与关键段全段复核 | 0.5d | 无 | ✅ 已完成（Batch 1 候选通过） |
| P1 | 将完整性规则接入 `G-ShotPlan` / `G-EditRhythm` / `G-Render` | 0.5-1d | 前三项 | ✅ 已全部接入 |

**验收清单**:
- [x] 成片中有结尾关键画面，而不是停在中途解释或情绪未落住的状态
- [x] 不再存在当前这种 `100s+` 量级的剧情空洞
- [x] 人工复核不再反馈“没讲完”

**关闭备注**:
- Batch 1 仅关闭 `B1/B2`（完整性与覆盖）
- 复核中发现的 attack 动作表达偏弱、chase 推进不够强、ending 在 credits 前视觉落点偏弱，不回滚 Batch 1，统一转入 Batch 2 处理

### Batch 2. 镜头顺序与语义对齐修复

| 优先级 | 事项 | 预估 | 依赖 | 状态 |
|--------|------|------|------|------|
| P0 | 拆细高风险段的对齐粒度 | 1-2d | Batch 1 | ✅ 已完成 |
| P0 | 提升关键段时间锚定，减少全靠 beat 粗配 | 1d | Batch 1 | ✅ 已完成（当前以分布式取样 + 尾段收口实现） |
| P0 | 为低置信片段建立审计与拦截机制 | 0.5-1d | Batch 1 | ✅ 已完成（gate 收口） |
| P1 | 建立 opening / attack / chase / reveal / ending 抽样清单 | 0.5d | 前三项 | ✅ 已完成 |

**验收清单**:
- [x] 关键段不再出现明显提前 / 滞后 / 答非所问
- [x] 低置信片段不再直接流入最终成片
- [x] 抽样清单完成复核；剩余 attack/chase 观感强化不再作为 Batch 2 blocker

**关闭备注**:
- Batch 2 关闭的是“时序与语义错位”这一 blocker 维度
- 当前 `subtitle_anchor` 仍未成为主导路线，attack/chase 的说服力仍有提升空间，但已不再构成阻断 Batch 3/4 的 gate blocker

### Batch 3. 字幕与语音同步修复

| 优先级 | 事项 | 预估 | 依赖 | 状态 |
|--------|------|------|------|------|
| P0 | 重做字幕 cue 切分，减少极短条目 | 0.5-1d | Batch 2 | ✅ 已完成 |
| P0 | 让 subtitle 边界贴近句级 / 词级 TTS 时间戳 | 0.5-1d | Batch 2 | ✅ 已完成 |
| P1 | 增加同步偏差统计与极值监控 | 0.5d | Batch 2 | ✅ 已完成（通过 `reading_speed` / `sync_drift` / `<0.8s cue` 收口） |

**验收清单**:
- [x] 人工观看不再明显感到字幕和声音错位
- [x] 极短字幕条目明显收敛
- [x] 开头 / 中段 / 结尾抽样已达到“同步不过分出戏”；剩余为少量断句美观度问题

**关闭备注**:
- Batch 3 已关闭“可感知同步偏差”这一 blocker
- 少量两行断句仍可继续优化，但不再属于“字幕和声音没对上”的问题

### Batch 4. 门禁、回归与真相源硬化

| 优先级 | 事项 | 预估 | 依赖 | 状态 |
|--------|------|------|------|------|
| P0 | 建立成片级 QC 报告 | 0.5-1d | Batch 1-3 | ✅ 已完成 |
| P0 | 建立最小回归样本与关键抽样矩阵 | 0.5-1d | Batch 1-3 | ✅ 已完成 |
| P1 | 明确 blocker 复发后的状态回退规则 | 0.5d | Batch 1-3 | ✅ 已完成 |
| P1 | 完成 TODO / plan / progress / roadmap 统一维护 | 0.5d | 全程 | ✅ |

**验收清单**:
- [x] 成片级 QC 报告、run 结果、人工复核三者一致
- [x] 文档与共享 TODO 状态一致
- [x] 任何 blocker 复发都会让状态回退为“未验收”

**Batch 4 收口结论**:
- 已生成新的 strict 候选 run：`run_20260309_002`
- 新 run 的技术链路全部通过：12/12 模块 PASS，`G-Ingest` / `G-Analysis` / `G-Script` / `G-ShotPlan` / `G-ShotProcess` / `G-EditRhythm` / `G-TTS` / `G-Produce` / `G-Subtitle` / `G-Render` 全部 PASS，`jobctl validate` PASS
- 成片级 QC 事实：
  - `09 avg_confidence=0.358`、`max_source_gap_sec=66.858`
  - `11 max_source_gap_sec=60.696`、`trailing_source_gap_sec=0.0`、`source_end_sec=744.041`、`needs_review=false`
  - `14 total_entries=76`、`speed_splits=0`、`max_reading_speed_cps=14.808/15.0`、`checks_failed=0`
  - `17 overall=pass`，`ending_coverage.passed=true`
- 人工式抽样复核结果（基于 contact sheet）：
  - opening: **partial**（受伤开场未稳定领先于 rescue/tower/bond）
  - attack: **pass**
  - chase: **partial**（ hostile landscapes 成立，但持续追逐感偏弱）
  - reveal: **pass**
  - ending: **pass**
- 因此：**Batch 4 已完成“真相源硬化与新候选 run 验证”，但 `V0.2` 仍不能标记为最终验收通过；当前 open issues = opening / chase 观感 residual blockers**

---

## 五、验证记录

| 日期 | 事项 | 结果 |
|------|------|------|
| 2026-03-08 | 原片 `sintel_1080p.mp4` vs `run_20260308_029` 成片全段复核 | ❌ 判定 `V0.2` 不合格；结尾覆盖、场景保留、顺序与同步均存在 blocker |
| 2026-03-08 | 修正 `plan/progress/roadmap/TODO` 的错误“已验收”口径 | ✅ 已完成 |
| 2026-03-08 | 参考 `video-factory` 的门禁 / 回归 / QC 报告治理思路重写计划 | ✅ 已纳入本轮计划 |
| 2026-03-08 | Batch 1 第一轮实现：新增 `11` 全局 source gap / 尾段 gap 指标，新增 `17` ending_coverage QC，并收紧 `G-EditRhythm` / `G-Render` | ✅ 已完成 |
| 2026-03-08 | Batch 1 第一轮单测：`modules/11-editing-rhythm/tests/test_validator.py` + `modules/17-render/tests/test_qc.py` | ✅ 15/15 通过 |
| 2026-03-08 | 用 `run_20260308_029` 真实 EDL 回放新规则 | ✅ 新指标判定 `max_source_gap_sec=240.179`、`trailing_source_gap_sec=240.179`，`ending_coverage=false` |
| 2026-03-08 | Batch 1 第二轮实现：`09-shot-planning` 新增全局 source gap / 尾段缺失拦截，并收紧 `G-ShotPlan` | ✅ 已完成 |
| 2026-03-08 | Batch 1 第二轮单测：`09/11/17` 相关单测联合执行 | ✅ 18/18 通过 |
| 2026-03-08 | 用 `run_20260308_029` 真实 shot plan 回放新规则 | ✅ 新指标判定 `max_source_gap_sec=233.072`、`source_end_gap_sec=233.072`，`degraded=true` |
| 2026-03-08 | Batch 1 第三轮实现：修复 `11/17` resume 指纹误判；`11` 改为按既定 `seg_001..seg_004` 结构组装，在每段内部保留长 source window 的 start/middle/end 采样，并在 gap 前使用 trailing excerpt 保留尾段连续性 | ✅ 已完成 |
| 2026-03-08 | Batch 1 第三轮单测：`modules/11-editing-rhythm/tests/test_layout.py`、`modules/11-editing-rhythm/tests/test_editing_run_resume_hash.py`、`modules/11-editing-rhythm/tests/test_validator.py`、`modules/17-render/tests/test_render_run_resume_hash.py`、`modules/17-render/tests/test_qc.py` | ✅ 32/32 通过 |
| 2026-03-08 | 强制重跑 `run_20260308_029` 的 `11-editing-rhythm` | ✅ `max_source_gap_sec=89.232`、`trailing_source_gap_sec=5.888`、`source_end_sec=882.144`，`G-EditRhythm` PASS |
| 2026-03-08 | 强制重跑 `run_20260308_029` 的 `17-render` 并重做 QC / gate | ✅ `qc_overall=pass`、`ending_coverage.passed=true`、`G-Render` PASS |
| 2026-03-08 | `jobctl validate --run-id run_20260308_029` | ✅ run 级校验通过 |
| 2026-03-08 | 生成 Batch 1 正式证据包文档（历史单独文件当前未在仓库中保留） | ✅ 相关结论已收敛到本快照与对应 run artifacts，覆盖结构顺序、`source -> script -> EDL -> final` 对应、`>60s` gap 证据与 opening / attack / chase / reveal / ending 抽样表 |
| 2026-03-09 | 对 `run_20260308_029` 做 Batch 1 复核收口：确认 B1/B2 已过线，attack/chase/ending 的语义说服力残留风险转入 Batch 2 | ✅ Batch 1 候选通过；Batch 2 启动 |
| 2026-03-09 | Batch 2 三轮回归完成：`09` 长窗分布式取样、`11` 区分剧情尾段/credits、`17` ending coverage 按剧情尾段验收 | ✅ `09 max_source_gap_sec=66.96`、`11 max_source_gap_sec=60.786`、`needs_review=false`，`G-ShotPlan/G-EditRhythm/G-Render` 通过 |
| 2026-03-09 | Batch 3 回归完成：`14` 改为完整句/两行优先，`reading_speed` / `sync_drift` / `<0.8s cue` 收口 | ✅ `speed_splits=0`、`max_reading_speed_cps=14.808/15.0`、`<0.8s cue=0`，`G-Subtitle` 通过 |
| 2026-03-09 | Batch 4：生成新的 strict 候选 run `run_20260309_002` 并完成成片级 QC / 抽样复核 | ✅ 技术链路全绿；但 opening / chase 仍为 partial，`V0.2` 继续保持未最终验收 |
| 2026-03-09 | Milestone A：上游模块 03-06 gap 分析（G1-G8），识别 Module 03 缺少 stage 4/5 导致语义数据级联缺失 | ✅ 分析完成，Oracle 审核通过 |
| 2026-03-09 | Milestone A：代码实现（G2 Stage 5 LLM 标注 + G5 beat 绑定 + G7 segment_goal 推导 + gate 更新） | ✅ 已完成，Oracle 代码审核 CONDITIONAL PASS → 修复 FIX-1/FIX-2 后 PASS |
| 2026-03-09 | Milestone A：E2E 测试（modules 03→05→06，LLM_MOCK 模式），Oracle 审核发现 FIX-3 schema bug | ✅ G-Analysis PASS，G-Script 新检查验证通过；FIX-3 已修复 |
| 2026-03-09 | Milestone A：回归测试确认 FIX-3 修复有效，G-Analysis 11/11 PASS | ✅ 回归通过 |
| 2026-03-09 | Milestone A：FIX-4（ASR retry 日志误导修复）+ FIX-5（ASR retry 后 Stage 5 重跑）| ✅ 遗留调查项全部关闭 |
| 2026-03-09 | Milestone A：文档更新（03 设计文档 + plan + progress + TODO）| ✅ 已完成 |
| 2026-03-10 | Milestone B：完整 E2E run `run_20260309_003`（真实 LLM 响应）| ✅ 13/13 模块 PASS，10/10 gates PASS (strict) |
| 2026-03-10 | Milestone B：验证 Milestone A 修复在真实 LLM 条件下持续有效 | ✅ Stage 5 标注 0 fallback、binding_ratio=1.0、placeholder_ratio=0.0 |
| 2026-03-10 | Milestone B：Oracle 审核 | ✅ PASS — Milestone A 修复已被真实 E2E 下游链路验证为有效 |
| 2026-03-10 | Milestone B：文档回写（TODO / plan / progress / roadmap） | ✅ 四处真相源已统一更新 |
| 2026-03-10 | 下游质量审计：`run_20260309_003` 视觉抽查（10 截图 × 4 点位）| ✅ 全部 PASS |
| 2026-03-10 | 下游质量审计：配音-字幕同步量化分析，发现 seg_002 最大漂移 +2.775s | ✅ 问题已定位 |
| 2026-03-10 | 下游质量审计：全 13 模块数据收集 + 跨模块一致性分析 | ✅ 7 项问题（P0×1 P1×1 P2×2 Info×3）|
| 2026-03-10 | Oracle 第 1 轮审核：审批修复方案（CPS-aware re-alignment + voiceover_sync 检查 + 节奏变化 + SRT clamp）| ✅ PASS |
| 2026-03-10 | 批量修复 Round 1：3 文件代码修改，Module 14 重跑 FAILED（reading_speed CPS 违规）| ❌ re-alignment 导致 CPS 二次违规 |
| 2026-03-10 | 问题升级：发现 CPS 计算口径不一致 + 测试失败 2 项，收集全部问题提交 Oracle 第 2 轮审核 | ✅ |
| 2026-03-10 | Oracle 第 2 轮审核：5 项问题批量决策（CPS-aware 策略、voiceover_sync 首条检查、测试修复方向、SRT clamp）| ✅ PASS |
| 2026-03-10 | 批量修复 Round 2：5 项修复落地 4 文件，88 测试全通过 | ✅ |
| 2026-03-10 | 发现 CPS 限制参数不匹配：`profile.py` fallback + content_profile 均为 15 CPS，TTS 实际语速 ~19.8 CPS，门禁允许 ≤25 CPS | ✅ 修正为 20 CPS |
| 2026-03-10 | Module 14 重跑：8/8 检查全 PASS，voiceover_sync 0 violations，max CPS=20.0/20.0 | ✅ |
| 2026-03-10 | 回归测试：Module 11 PASS → Module 14 PASS → Module 17 PASS（render 含新 SRT）| ✅ |
| 2026-03-10 | 测试套件：88 passed（modules 11 + 14），既有 module 05/06 导入错误无关本次修改 | ✅ |
| 2026-03-10 | 发现 CPS 限制参数根因：parameter_map CPS 与 WPM 结构性矛盾（dialogue_sparse WPM 上限 170→15.7 CPS 超过限制 15） | ✅ 问题定位 |
| 2026-03-10 | Oracle 审核 parameter_map 修复方案：方案 B 静态校准（dense=22, sparse=22, visual=17），WPM 不变 | ✅ Oracle PASS |
| 2026-03-10 | parameter_map 一致性修复：方案 B 落地（dense=22, sparse=22, visual=17），profile.py fallback→22，run artifacts 更新，一致性断言测试 6 条新增（97 tests passed） | ✅ |
| 2026-03-10 | Module 14 重跑：max_cps=21.148/22.0, 0 drift, 0 violations, 6/6 checks PASS | ✅ |
| 2026-03-10 | 回归测试 Module 11→14→17：全链路 PASS，render qc_overall=pass，drift 16ms | ✅ |
| 2026-03-10 | 完整看片验收（替代抽查）：从 `final.mp4` 每5s提取54帧 + 原片每30s提取30帧 + 8帧关键时间点 → 14张合成图逐一审查 | ✅ 验收流程完成 |
| 2026-03-10 | 技术质量验收：QC 5/5 PASS、时长漂移 0.016s、响度 -14.04 LUFS、音视频同步 0.016s、70 clips 无重叠无 >2s 间隙、音频无爆音/12 silence gaps 均正常 | ✅ 全部 PASS |
| 2026-03-10 | 画面-叙事对齐验收：Ch1 0-25s ✅ / Ch3 130-194s ✅ / Ch4 195-265s ✅ / **Ch1 30-55s ❌ 严重**（讲幼龙羁绊放萨满小屋画面）/ **Ch2 60-90s ❌ 严重**（讲掳龙放村庄屋顶画面）/ Ch2 90-115s ⚠️ / Ch4 235s ⚠️ | ❌ 2项严重+2项中度 |
| 2026-03-10 | 根因定位：`beat_anchor`（0.35 confidence, 60/64 shots）按时间窗口粗配而非语义匹配，`subtitle_anchor`（0.80 confidence, 4/64 shots）效果显著更好但使用率过低 | ✅ 根因明确 |
| 2026-03-10 | 用户决定：B6 为 V0.2 阻塞项，需修复后重跑并全面验收 | ✅ |
| 2026-03-10 | B6 根因定位 Part 1（上游数据）：Module 03 scene_index Stage 5 LLM 标注验证 — 161/161 有 summary，0 fallback | ✅ 上游数据准确 |
| 2026-03-10 | B6 根因定位 Part 2（下游执行）：`_collect_dialogue_texts()` 仅读 dialogue_summary + ASR，完全忽略 summary/characters/emotion_tags | ✅ 根因明确 |
| 2026-03-10 | B6 修复方案 Oracle 审核：扩展文本池 + 分层置信度 + 字符匹配 | ✅ Oracle PASS |
| 2026-03-10 | B6 代码修复：`anchor.py` — `_collect_anchor_texts()` + `_collect_character_names()` + tiered confidence | ✅ 23/23 Module 09 测试通过 |
| 2026-03-10 | B6 流水线重跑：Module 09→10→11→17 | ✅ subtitle_anchor=52/67(77.6%), avg_conf=0.504, 268.1s final.mp4 |
| 2026-03-10 | B6 第二轮完整看片验收：54帧逐帧 + EDL 交叉比对 | ✅ Ch1-4 全部 PASS，仅 Low/Info 级帧精度问题 |
| 2026-03-10 | P1-P4 关键词匹配修复：P1+P3 merge raw_kw+text_kw+blocklist, P2 hyphen split, P4 character decouple | ✅ Oracle 审核 PASS，27/27 测试通过 |
| 2026-03-10 | P1-P4 流水线重跑 Module 09→10→11→17 | ✅ fallback 22.4%→0%, subtitle_anchor=64/64(100%), avg_conf=0.83 |
| 2026-03-10 | 第三轮完整看片验收：54帧逐帧 + EDL 70 clips 交叉比对 | ✅ PASS — 4 处 Low 级叙事跳转为 commentary 正常手法 |
| 2026-03-10 | **V0.2 第三轮验收后发现**: 49% narration sentences（34/70）画面滞后叙事 25-155s，根因链：Module 09 segment-level shot selection 按 in_point 排序 + Module 11 enforce_monotonic_source 破坏句级对齐 + clamp_source_to_narrative_end 伪造 in_point | ✅ 根因定位 |
| 2026-03-10 | P5-P6 修复方案 Oracle 审核：Option C Hybrid — Module 09 句级 shot reordering + Module 11 consume sentence groups | ✅ Oracle PASS |
| 2026-03-10 | P5 代码修复：`planner.py` — `_split_text_into_sentences()` + `_reorder_shots_by_sentence_alignment()` + 集成至 `_build_one_segment()` | ✅ 27/27 Module 09 测试通过 |
| 2026-03-10 | P6 代码修复：`mapper.py` — `seg_sentence_aligned` dict, skip clustering + preserve non-monotonic order for sentence-aligned segments | ✅ |
| 2026-03-10 | P8-P9 修复方案 Oracle 审核：A1+B3 — skip monotonic enforcement for sentence-aligned clips + clamp only trim out_point | ✅ Oracle PASS |
| 2026-03-10 | P8a 代码修复：`mapper.py` — propagate `sentence_aligned: True` into each normalised shot dict | ✅ |
| 2026-03-10 | P8b 代码修复：`layout.py` — `_make_video_clip()` + `_apply_proxy_looping()` + `build_video_track()` 接受并传递 `sentence_aligned` 参数 | ✅ |
| 2026-03-10 | P8c 代码修复：`layout.py` — `enforce_monotonic_source()` skip clips with `sentence_aligned=True` | ✅ |
| 2026-03-10 | P8d 代码修复：`layout.py` — `split_long_clips()` sub-clips inherit `sentence_aligned` marker | ✅ |
| 2026-03-10 | P9 代码修复：`layout.py` — `clamp_source_to_narrative_end()` only trim out_point, delete if `new_out <= in_point` | ✅ |
| 2026-03-10 | 7 新增测试：enforce_monotonic skips sentence-aligned、clamp removes beyond-narrative、clamp preserves in_point、split inherits marker、mapper propagates flag、mapper preserves non-monotonic order、still fixes non-aligned overlaps | ✅ 89/89 全通过 |
| 2026-03-10 | Module 11 重跑（`run_20260309_003`）：`max_source_gap_sec` 133.841→42.38s，69/70 clips sentence_aligned | ✅ |
| 2026-03-10 | Module 17 重跑+QC：playable ✅ duration ✅ loudness ✅ stream_sync ✅ ending_coverage ✅ clip_diversity ✅ | ✅ QC 全 PASS |
| 2026-03-10 | 第四轮完整看片验收：54帧逐帧 + 原片交叉比对，24/24 场景转换 100% 匹配 | ✅ PASS |
| 2026-03-10 | **V0.2 最终验收结论**: PASS — 所有 Blocker(B1-B6) 已关闭，P1-P4 关键词匹配 + P5-P9 句级对齐修复完成，技术指标全绿，四轮看片验收通过 | ✅ |
| 2026-03-14 | V0.2.4：LLM-driven `max_source_gap_sec` 设计 — schema/prompt/normalize/cascade 全链路实现 | ✅ Oracle 审核 PASS |
| 2026-03-14 | V0.2.4：Module 08 `prompt.md` Rule 21 + `output.schema.json` + `contracts/script-segments.schema.json` 增加 `max_source_gap_sec` 字段 | ✅ |
| 2026-03-14 | V0.2.4：Module 08 `_normalize_segment()` passthrough + clamp [10,45] | ✅ |
| 2026-03-14 | V0.2.4：Module 09 `_segment_gap_budget()` 3 级 cascade（LLM→density→section），`_bridge_directive_gaps()` multiplier 改为 ×0.8 | ✅ |
| 2026-03-14 | V0.2.4：Module 09 `_expand_selection_for_gap_coverage()` early-exit bug 修复（`exhausted_gaps` set） | ✅ |
| 2026-03-14 | V0.2.4：Module 09 `source_verified_pct` gate 排除 `gap_bridge` route shots | ✅ |
| 2026-03-14 | V0.2.4：Module 09 `_bridge_directive_gaps()` 返回前按 `in_point` 排序（bridge shot 排序 root cause fix） | ✅ Oracle 审核 PASS |
| 2026-03-14 | V0.2.4：Module 11 `mapper.py` `segment_shots_map` 防御性排序（defensive sort by `in_point`） | ✅ Oracle 审核 PASS |
| 2026-03-14 | V0.2.4：E2E strict `run_20260314_010` — 28/28 步骤 PASS，所有 gates PASS（LLM gap threshold 验证） | ✅ |
| 2026-03-14 | V0.2.4：E2E strict `run_20260314_011` — 28/28 步骤 PASS，所有 gates PASS（bridge shot 排序修复验证） | ✅ |
| 2026-03-14 | V0.2.4：Bridge shot 保留率验证（第一轮） — 26/32 (81.25%)，6 个缺失为 cross-chapter monotonic 覆盖 | ✅ |
| 2026-03-14 | V0.2.4：ch_001 源片起点从 ~38s 修复至 24.5s（trim_head），shaman rescue 场景恢复 | ✅ |
| 2026-03-14 | V0.2.4：`enforce_monotonic_source` 跨 chapter 边界 skip — 不再覆盖跨 chapter 的 bridge shots | ✅ |
| 2026-03-14 | V0.2.4：E2E strict `run_20260314_012` — 28/28 PASS，bridge shot 保留率 **32/32 (100%)**，ch_004 源片起点 634.9→585.7 | ✅ |
| 2026-03-14 | V0.2.4：密集抽帧视觉验证（83帧/每3s） — 4 chapter contact sheet 逐张审查，所有 bridge 帧为真实电影内容，叙事连贯 | ✅ |

---

## 六、下一阶段开发计划（V0.2.1）

| 优先级 | 事项 | 目标 | 状态 |
|--------|------|------|------|
| P0 | 统一 continuity 指标归属表 | 每个指标只保留一个主生产模块 | ✅ 已完成（Q10） |
| P0 | 修正 09/11/17 重复或漂移 gate 语义 | 保持 contract/gate 真相一致 | 🔧 进行中（已先统一主生产/消费边界） |
| P0 | 为 continuity 指标建立 evidence bundle | 所有新指标均可解释、可复核、可回滚 | ✅ 已完成（Q10） |
| P0 | 在 11 增加结构连贯性 report-only 指标 | 量化 chapter bridge / source jump / pacing run-length / ending closure | ✅ 已完成（Q11 第一阶段） |
| P1 | 在 09 增加 key beat / bridge 候选质量指标 | 上游更清楚地支撑后期组装 | ✅ 已完成（Q12 第一阶段） |
| P1 | 在 14/17 增加 semantic mismatch heuristics 报告 | 先做证据，不先做硬门禁 | ✅ 已完成（Q13 第一阶段） |
| P1 | continuity 指标进入 warn 级 gate | 先软门禁观察一致性 | ✅ 已完成（Q14 第一阶段，09/11/17 已在 fresh run 中联动） |
| P2 | 08 增加可选约束字段 | `literal_required_windows` / `bridge_required_markers` / `closure_mode` | ✅ 已完成（Q15 第一阶段） |
| P2 | fresh candidate run + regression matrix | 形成下一轮质量增强验收包 | ✅ 已完成（run_20260311_009 + regression matrix + acceptance package） |

## 七、备注

- Q10 已完成第一阶段收口：
  - continuity 指标归属已明确为 `09=候选质量`、`11=continuity 主真相源`、`17=final QC / warning-only evidence`；
  - `source -> script -> EDL -> final` 已固定为 V0.2.1 结构连贯性复核链；
  - 当前相关历史说明以本快照与对应 run artifacts 为准。
- Q11 已完成第一阶段落地：
  - `11-editing-rhythm` 已新增 `transition_bridge_gap_sec`、`source_jump_p95_sec`、`jump_outlier_count`、`pacing_run_length_max`、`duration_variance_by_chapter`、`keybeat_literal_alignment_rate`、`ending_sequence_closure_score`；
  - 新字段已进入 `rhythm-report.json.metrics.structural_continuity` 与 `result.json.metrics` 摘要；
  - `G-EditRhythm` 已补 warn 级观察项，仍保持 report-only，不升级 hard gate；因此第 267 行的“warn gate”状态应理解为“已部分接入、尚未完成 09/17 联动”，不再视为 Q11 未完成。
- Q12 已完成第一阶段落地：
  - `09-shot-planning` 已正式输出 `key_beat_candidate_segments`、`key_beat_candidate_coverage_pct`、`bridge_candidate_count`、`bridge_candidate_density`、`literal_candidate_segments`、`literal_candidate_coverage_pct`；
  - 章节边界注入候选会以 `match_details.bridge_candidate=true` 标记，供 `11` 消费；
  - 这些指标用于衡量上游候选池的结构化支撑强度，不替代 `11` 的 continuity 主裁决职责。
- Q13 已完成第一阶段落地：
  - `14-subtitle-qc` 已输出 `semantic_mismatch` warning-only evidence；
  - `17-render` 已输出 `semantic_evidence` warning-only check；
  - 两者都只进入 evidence / qc-report，不进入 hard fail 路径。
- Q14 已完成第一阶段落地：
  - `G-ShotPlan` 已接入 `key_beat_candidate_coverage` / `bridge_candidate_density` / `literal_candidate_coverage` warn checks；
  - `G-Render` 已接入 `semantic_evidence` warn check；
  - 历史 fresh candidate / regression 结论已收敛到本快照与对应 run artifacts。
- Q15 已完成第一阶段落地：
  - `08-scriptwriting` 已支持 `literal_required_windows` / `bridge_required_markers` / `closure_mode` 三类可选强约束字段；
  - 这些字段已进入 segment plan、prompt 变量与 `script-segments.json` contract；
  - 当前阶段以“结构化透传”优先，不在写稿模块内增加新的 hard gate。
- Q15 通用规则修正（Oracle 审核结论）：
  - `literal_required_windows` / `bridge_required_markers` / `closure_mode` 仍属于 optional guidance；
  - 它们必须保留类型约束，但不得作为所有 segment 的 required property；
  - 缺省语义应表示“无额外约束”，而不是 schema failure。
- Oracle 最终裁定（2026-03-11）：当前主任务应按“通用规则重构已完成”收口；`run_20260311_011` 已证明规则链路恢复且 hard gates 全过。剩余 warning 不再视为本主任务未完成，而应拆分为新的质量优化 backlog。
- 新质量优化 backlog（Round 1，2026-03-12）已完成首轮通用规则修正，并通过 fresh strict run `run_20260312_001` 验证：
  - `09` bridge candidate 改为按 `head/tail` 边界支持数统计；显式 beat signal 段不再因已有 `subtitle_anchor` 跳过 beat 候选保底；
  - `11` 新增 `leading_source_gap_sec <= 20s` hard check，并将 `transition_bridge_gap` 提升为 `11` continuity 主门禁；
  - `11` 消费 shot plan 时会保留显式 bridge candidate，并按 `head/tail` bridge boundary 选择 excerpt 方向；
  - fresh run `run_20260312_001` 结果：`transition_bridge_gap_sec 45.419→16.055`、`leading_source_gap_sec 25.158→0.0`、`17 semantic_evidence.warn true→false`；
  - 当前 remaining warn 更新为：`09 key_beat_candidate_coverage_pct=25.0`、`11 source_jump_p95_sec=32.906`、`11 pacing_run_length_max=14`、`11 ending_sequence_closure_score=0.5`。
- 新质量优化 backlog（Round 2，2026-03-12）已完成第二轮通用规则修正，并通过 fresh strict run `run_20260312_002` 验证：
  - `09` 新增 `inherited_beat_candidate` 的受限段级 beat path 语义，只允许在“显式 beat signal + boundary-local bridge”条件下继承 beat candidate；
  - `11` 将 `source_jump_p95` 改为对单个结构性大跳更稳健的统计，并将 `pacing_run_length` 改为遇到大 source jump 自动 reset run 的连续节奏检测；
  - `11 ending_sequence_closure_score` 增加 ending-local jump / clip count 信号，减少全局 continuity 噪声的压制；
  - fresh run `run_20260312_002` 结果：`source_jump_p95_sec 32.906→24.009`、`ending_sequence_closure_score 0.5→0.88`、`pacing_run_length_max 14→9`、`09 key_beat_candidate_coverage_pct` 仍为 `25.0`；
  - 当前 remaining warn 进一步收敛为：`09 key_beat_candidate_coverage_pct=25.0` 与 `11 pacing_run_length_max=9`。
- 新质量优化 backlog（Round 3，2026-03-12）已完成第三轮通用规则修正，并通过 fresh strict run `run_20260312_004` 验证：
  - 发现并修复 `09 planner.py::_ensure_local_beat_path_presence()` 中全局 `beat_markers` 被局部变量遮蔽的实现 bug；
  - 修复后，`run_20260312_004/artifacts/09-shot-planning/shot-plan.json` 已真实出现 `inherited_beat_candidate=true` 与 `beat_signal_source="boundary_bridge"`；
  - `09 key_beat_candidate_coverage_pct 25.0→100.0`，`key_beat_candidate_segments 1→4`，已正式收口；
  - `11 pacing_run_length_max` 尽管继续强化了 repetitive run 打散逻辑，但在 fresh strict run 中仍为 `9`，成为当前唯一 remaining warning。
- 新质量优化 backlog（Round 4，2026-03-12）已完成第四轮通用规则修正，并通过 fresh strict run `run_20260312_005` 验证：
  - 将 `11 validator.py::_max_continuous_pacing_run_length()` 改为同时约束相邻时长差值与整段 run 的累计漂移范围；
  - `11 pacing_run_length_max 9→4`，低于门禁 `<=6`，最后一个 remaining warning 已收口；
  - 当前新的质量优化 backlog 已全部清空，最新 fresh strict 基线可提升为 `run_20260312_005`。
- 本轮按计划顺序（Q12→Q13→Q14→Q15）执行后的 fresh strict 验收记录为 `run_20260311_009`：
  - 12/12 modules PASS；
  - middle gates PASS；
  - `jobctl validate` PASS；
  - `final.mp4` 已产出并可播放；
  - 当前剩余项仅为 warn-only observation（`G-ShotPlan`: key_beat / bridge density；`G-EditRhythm`: pacing_run_length；`G-Render`: semantic_evidence），不构成本轮计划未完成。
- strict fresh acceptance 追加校正：
  - `11` 的 hard gate 指标需统一从 `result.json.metrics` 暴露；
  - `rhythm-report.json.validation` 保留为诊断副本，不再允许 hard gate 仅在 report 中可见、在 canonical result 中缺失。
- Q10 同步修正了两处契约漂移：
  - `shot-plan.schema.json` 补齐 `beat_anchor` route；
  - `qc-report.schema.json` 明确 `stream_sync` / `ending_coverage` 为 checks 合法字段，和现有 render gate 保持一致。

- 现有历史 run 和测试通过记录仍保留，因为它们证明“系统基础能力存在”
- 这些记录不再自动等价于“普通二创质量验收通过”
- `B1-B6` 与 `G1-G4` 已全部关闭，P1-P9 修复全部完成；当前口径为“工程验收已完成”，后续进入 `V0.2.1` 质量增强，不直接启动 `V0.3`
- 质量增强阶段不改总体架构，继续坚持“前期给结构化方向、后期做受约束的自由组装”
- `Batch 1` 本轮修复坚持“先按既定结构组装，再优化每段内部镜头与覆盖”的原则；禁止脱离 `seg/chapter` 结构去硬拼首中尾三块
- 最终验收样本已切换为 `run_20260309_003`（Milestone B 真实 LLM E2E run）；历史被否决 run（如 `run_20260308_029`）不得再次被标记为最终验收样本
- Milestone B 结论：验证 Milestone A 上游修复在真实 LLM 条件下可稳定穿透全链路；Oracle 低风险告警（09 置信度 0.378、14 CPS 贴线、10 黑帧告警 1 处）均属可接受范围
- 人工成片抽查已升级为完整看片验收（54帧逐帧 + 原片交叉比对），技术指标全 PASS，但发现 Ch1-Ch2 画面叙事严重错位（B6）
- B6 修复方案经 Oracle 审核 PASS，代码修改仅限 Module 09 anchor.py（流水线能力修复，非单视频手工补丁）
- B6 修复后 shot-planning 路由分布：subtitle_anchor 77.6%（修复前 ≈0%）、beat_anchor 4.5%（修复前 93.75%）、avg_confidence 0.504（修复前 0.35）
- P1-P4 关键词匹配修复后路由分布：subtitle_anchor 100%（64/64 shots）、fallback 0%（修复前 22.4%）、avg_confidence 0.83（修复前 0.504）
- P1-P4 修复范围（流水线能力修复，非单视频补丁）：
  - `anchor.py:extract_keywords()` — 移除 raw_kw 早返回，始终合并 text_kw，加 _SHOT_DIRECTIVES 过滤（P1+P3）
  - `anchor.py:_match_keywords_in_text()` — 连字符复合词拆分匹配（P2）
  - `anchor.py:anchor_by_subtitle()` — 角色匹配从 resolved_keywords 解耦，独立从 segment_text 提取（P4）
  - `anchor.py:_extract_mentioned_characters()` — 新增辅助函数
  - `test_anchor.py` — 4 个新测试覆盖 P1-P4 场景
- 下游质量审计修改文件清单：
  - `modules/14-subtitle-qc/lib/qc.py` — CPS-aware re-alignment、voiceover_sync 首条检查、SRT clamp
  - `modules/14-subtitle-qc/lib/generator.py` — CPS 密度分句覆盖
  - `modules/14-subtitle-qc/run.py` — `__timestamps_data` 传递、voiceover_sync 指标
  - `modules/14-subtitle-qc/tests/test_generator.py` — 高密度分句测试修正
  - `modules/14-subtitle-qc/tests/test_qc.py` — speed split 测试修正
  - `modules/11-editing-rhythm/lib/rhythm.py` — 正弦节奏变化
- V0.2.4 叙事连续性 gap 修复（2026-03-14）：
  - 核心问题：最终视频跳过关键故事时刻（shaman rescue、hut interior），bridge shots 从 0% 保留到 81.25%
  - 设计变更：从硬编码 gap 阈值改为 LLM-driven `max_source_gap_sec`（LLM 按内容判断 gap 容忍度而非固定公式）
  - Root cause chain（5 个 bug，2 个已修、3 个新修）：
    1. `_expand_selection_for_gap_coverage` early-exit（已修）
    2. `source_verified_pct` gate 计算含 bridge shots（已修）
    3. Module 09 `_bridge_directive_gaps()` 输出未按 `in_point` 排序 → bridge shots append 在 directive 后面（新修）
    4. Module 11 `segment_shots_map` 保留插入顺序 → layout 按错误顺序排列 clips（新修）
    5. `enforce_monotonic_source` 将非时序的 bridge clips 覆盖为前一 clip 的延伸 → bridge 原始素材完全丢失（排序修复后自动解决，无需改代码）
  - 修改文件：
    - `prompts/08-scriptwriting/output.schema.json` — `max_source_gap_sec` 字段
    - `prompts/08-scriptwriting/prompt.md` — Rule 21
    - `contracts/script-segments.schema.json` — `max_source_gap_sec` 字段
    - `modules/08-scriptwriting/run.py` — `_normalize_segment()` passthrough + clamp [10,45]
    - `modules/09-shot-planning/lib/planner.py` — `_segment_gap_budget()` 3 级 cascade、`_bridge_directive_gaps()` multiplier ×0.8 + result sort、`_expand_selection_for_gap_coverage()` exhausted_gaps fix
    - `modules/09-shot-planning/lib/validator.py` — `source_verified_pct` 排除 bridge
    - `modules/11-editing-rhythm/lib/mapper.py` — `segment_shots_map` 防御性排序
    - `modules/11-editing-rhythm/lib/layout.py` — `enforce_monotonic_source` 跨 chapter 边界 skip
    - `scripts/fixtures/strict_quality/sintel/08-responses/seg_000-003.json` — fixture 更新
  - 验证：`run_20260314_012` 28/28 PASS，bridge shot 保留 32/32 (100%，修复前 0%)
- P5-P9 句级画面对齐修复文件清单：
  - `modules/09-shot-planning/lib/planner.py` — P5: `_split_text_into_sentences()` + `_reorder_shots_by_sentence_alignment()`，句级 shot reordering（combined semantic+position scoring）
  - `modules/11-editing-rhythm/lib/mapper.py` — P6: `seg_sentence_aligned` dict, skip clustering, preserve non-monotonic order; P8a: propagate `sentence_aligned: True` into each shot dict
  - `modules/11-editing-rhythm/lib/layout.py` — P8b: `_make_video_clip` + `_apply_proxy_looping` + `build_video_track` sentence_aligned 参数链; P8c: `enforce_monotonic_source` skip sentence-aligned clips; P8d: `split_long_clips` inherit marker; P9: `clamp_source_to_narrative_end` only trim out_point
  - `modules/11-editing-rhythm/tests/test_layout.py` — 5 新增测试（enforce_monotonic skip、clamp remove/preserve、split inherit、still fixes non-aligned）
  - `modules/11-editing-rhythm/tests/test_mapper.py` — 2 新增测试（flag propagation、non-monotonic order preservation）
  - `movie_pipeline/core/profile.py` — `max_subtitle_cps` 15→22（dialogue_sparse 默认值）
  - `modules/04-content-classifier/lib/parameter_map.py` — PARAMETER_MAP CPS（dense=22, sparse=22, visual=17）+ GATE_OVERRIDES reading_speed 同步
  - `modules/04-content-classifier/tests/test_parameter_map.py` — CPS-gate 一致性断言 + WPM-CPS 物理一致性断言（6 条新增）
