# Movie Pipeline — V0.2.3 实施计划

> 版本: V0.2.3 | 更新: 2026-03-13 | 作者: Jimi
>
> **定位**: 本文档定义 V0.2.3 三层架构改造的分步实施计划。每步包含输入、产出、验证标准和回滚方案。

---

## 一、实施总览

### 改造目标

将管线从"模块各自决策"改为"导演统一创作 + 执行层照做"的三层架构。

### 阶段划分

```
Phase 1: Schema 契约更新          →  验证: schema 语法合法
Phase 2: Gate YAML 更新            →  验证: gate 加载无报错
Phase 3: 执行链路更新              →  验证: constants + run_e2e 语法通过
Phase 4: 模块代码改造              →  验证: 单元测试 + LSP diagnostics
Phase 5: Prompt 模板创建           →  验证: 文件存在 + 08 可加载
Phase 6: E2E 全链路验证            →  验证: strict run 全绿
```

每个 Phase 完成后都可独立验证。Phase 之间严格顺序——后步依赖前步产物。

### 涉及文件清单

| Phase | 文件 | 改动级别 |
|-------|------|---------|
| 1 | `contracts/script-segments.schema.json` | 大 |
| 1 | `contracts/shot-plan.schema.json` | 大 |
| 1 | `contracts/content-profile.schema.json` | 中 |
| 2 | `gates/G-Script.yaml` | 中 |
| 2 | `gates/G-ShotPlan.yaml` | 中 |
| 2 | `gates/G-EditRhythm.yaml` | 小 |
| 3 | `movie_pipeline/jobctl/constants.py` | 中 |
| 3 | `scripts/run_e2e.sh` | 中 |
| 4 | `modules/08-scriptwriting/run.py` + `lib/` | 大 |
| 4 | `modules/08-scriptwriting/prompts/` | 大 |
| 4 | `modules/09-shot-planning/run.py` + `lib/planner.py` | 大 |
| 4 | `modules/11-editing-rhythm/run.py` + `lib/` | 中 |
| 4 | `modules/04-content-classifier/run.py` | 小 |
| 5 | `prompts/templates/*.md` (新建) | 中 |
| 6 | E2E run (不改文件) | — |

---

## 二、Phase 1 — Schema 契约更新

### 目标
更新 JSON Schema 以容纳新字段。这是第一步——`additionalProperties: false` 意味着不先改 schema，代码产出新字段会直接报错。

### 1.1 script-segments.schema.json

**变更**: schema_version `1.0` → `2.0`

**segment 新增字段** (加入 `$defs/segment/required` 和 `properties`):

```json
"planned_shots": {
  "type": "array",
  "minItems": 1,
  "items": { "$ref": "#/$defs/planned_shot" }
},
"transition_hints": {
  "type": "array",
  "items": { "$ref": "#/$defs/transition_hint" }
},
"pacing_intent": {
  "type": "string",
  "minLength": 5
},
"duration_budget_sec": {
  "type": "number",
  "minimum": 5,
  "maximum": 300
}
```

**新增 `$defs`**:

```json
"planned_shot": {
  "type": "object",
  "required": ["sequence_id", "reason", "priority"],
  "properties": {
    "sequence_id": { "type": "string", "pattern": "^seq_[0-9]{3}$" },
    "reason": { "type": "string", "minLength": 2 },
    "priority": { "type": "string", "enum": ["must_use", "preferred", "optional"] }
  },
  "additionalProperties": false
},
"transition_hint": {
  "type": "object",
  "required": ["after_shot_index", "type", "reason"],
  "properties": {
    "after_shot_index": { "type": "integer", "minimum": 0 },
    "type": { "type": "string", "enum": ["cut", "dissolve", "fade_in", "fade_out"] },
    "reason": { "type": "string", "minLength": 2 }
  },
  "additionalProperties": false
}
```

**保留不变**: `visual_intent`, `shot_hint_keywords`（兼容旧链路，降为参考文本）

### 1.2 shot-plan.schema.json

**变更**: schema_version `1.0` → `2.0`

**shot 新增字段**:
- `original_sequence_id`: `string`, pattern `^seq_[0-9]{3}$`
- `target_duration_sec`: `number`, minimum 0
- `source_verified`: `boolean`
- `fallback_applied`: `boolean`

**shot.route 枚举变更**:
- 旧: `["subtitle_anchor", "beat_anchor", "fallback_timeline"]`
- 新: `["verified_direct", "fallback_substitution"]`

**route_breakdown 变更**:
- 旧 required: `["subtitle_anchor", "beat_anchor", "fallback_timeline"]`
- 新 required: `["verified_direct", "fallback_substitution"]`

**顶层新增**:
- `source_verified_pct`: `number` 0-100
- `fallback_applied_count`: `integer`

**旧字段处理** (从 required 移除，保留 properties 但标 deprecated):
- `key_beat_candidate_segments`, `key_beat_candidate_coverage_pct`
- `bridge_candidate_count`, `bridge_candidate_density`
- `literal_candidate_segments`, `literal_candidate_coverage_pct`

### 1.3 content-profile.schema.json

**变更**: schema_version `1.0` → `1.1` (非破坏性)

**新增**:
```json
"prompt_template_id": {
  "type": "string",
  "minLength": 1
},
"budget_constraints": {
  "type": "object",
  "required": ["target_duration_sec", "voiceover_coverage_max"],
  "properties": {
    "target_duration_sec": { "type": "number", "minimum": 60, "maximum": 900 },
    "voiceover_coverage_max": { "type": "number", "minimum": 0.3, "maximum": 0.95 }
  },
  "additionalProperties": false
}
```

加入 `required` 数组。

### 验证标准

```bash
# 1. Schema 语法合法性
python -c "import json; json.load(open('contracts/script-segments.schema.json'))"
python -c "import json; json.load(open('contracts/shot-plan.schema.json'))"
python -c "import json; json.load(open('contracts/content-profile.schema.json'))"

# 2. jsonschema 库可加载
python -c "
from jsonschema import Draft202012Validator
import json
for f in ['script-segments', 'shot-plan', 'content-profile']:
    schema = json.load(open(f'contracts/{f}.schema.json'))
    Draft202012Validator.check_schema(schema)
    print(f'{f}: OK')
"
```

### 回滚

```bash
git checkout HEAD -- contracts/script-segments.schema.json contracts/shot-plan.schema.json contracts/content-profile.schema.json
```

---

## 三、Phase 2 — Gate YAML 更新

### 目标
更新 Gate 检查项以匹配新 schema 字段。新增检查、废弃旧检查、调整 severity。

### 2.1 G-Script.yaml (P2, 检查 08)

**新增 4 个 check**:

| check_id | 说明 | path | op | expect | severity |
|----------|------|------|----|--------|----------|
| planned_shots_exist | 每段至少1个planned_shot | metrics.min_planned_shots_per_segment | gte | 1 | error |
| pacing_intent_exist | 每段有pacing_intent | metrics.segments_with_pacing_intent_pct | gte | 100.0 | error |
| duration_budget_total | 总时长预算合理 | metrics.total_duration_budget_sec | between | [180, 600] | error |
| planned_shots_sequence_valid | sequence_id引用合法 | metrics.planned_shots_invalid_sequence_pct | eq | 0 | warn |

### 2.2 G-ShotPlan.yaml (P3, 检查 09)

**废弃** (从 checks 中删除):
- `key_beat_candidate_coverage`
- `bridge_candidate_density`
- `literal_candidate_coverage`

**变更**:
- `fallback_ratio`: path 改为 `metrics.fallback_applied_pct`

**新增**:

| check_id | 说明 | path | op | expect | severity |
|----------|------|------|----|--------|----------|
| source_verified_pct | 素材验证通过率 | metrics.source_verified_pct | gte | 80.0 | error |

### 2.3 G-EditRhythm.yaml (P3, 检查 11)

**新增**:

| check_id | 说明 | path | op | expect | severity |
|----------|------|------|----|--------|----------|
| transition_override_pct | 转场全部来自上游 | metrics.transition_override_pct | eq | 0 | warn |

### 验证标准

```bash
# Gate YAML 加载无报错
python -c "
from movie_pipeline.jobctl.gate_loader import load_gate
for gate_id in ['G-Script', 'G-ShotPlan', 'G-ShotProcess', 'G-EditRhythm', 'G-TTS', 'G-Produce', 'G-Subtitle']:
    gate = load_gate(gate_id)
    print(f'{gate_id}: {len(gate.checks)} checks loaded')
"
```

### 回滚

```bash
git checkout HEAD -- gates/G-Script.yaml gates/G-ShotPlan.yaml gates/G-EditRhythm.yaml
```

---

## 四、Phase 3 — 执行链路更新

### 目标
统一 P3 模块顺序和 Gate 顺序，修改 manifest 传参。

### 3.1 constants.py

**STAGE_MODULES["P3"]** 改为:
```python
"P3": [
    "12-tts-voiceover",
    "09-shot-planning",
    "10-shot-processing",
    "13-audio-design",
    "14-subtitle-qc",
    "11-editing-rhythm",
],
```

**STAGE_GATES["P3"]** 改为:
```python
"P3": ["G-TTS", "G-ShotPlan", "G-ShotProcess", "G-Produce", "G-Subtitle", "G-EditRhythm"],
```

**GATE_STAGE** 无变化。

### 3.2 run_e2e.sh

**模块执行顺序**: 从 `12→13→14→09→10→11` 改为 `12→09→10→13→14→11`

**09 manifest 新增输入**:
```json
{ "role": "voiceover_timestamps", "path": "$ARTIFACTS_DIR/12-tts-voiceover/voiceover-timestamps.json" }
```

**Gate checkpoint 顺序**: 从 `G-ShotPlan→G-ShotProcess→G-EditRhythm→G-TTS→G-Produce→G-Subtitle` 改为 `G-TTS→G-ShotPlan→G-ShotProcess→G-Produce→G-Subtitle→G-EditRhythm`

### 验证标准

```bash
# 1. Python 语法检查
python -c "from movie_pipeline.jobctl.constants import STAGE_MODULES, STAGE_GATES; print('OK')"

# 2. run_e2e.sh 语法检查
bash -n scripts/run_e2e.sh && echo "Syntax OK"

# 3. 顺序一致性检查
python -c "
from movie_pipeline.jobctl.constants import STAGE_MODULES, STAGE_GATES
p3_modules = STAGE_MODULES['P3']
p3_gates = STAGE_GATES['P3']
print(f'P3 modules: {p3_modules}')
print(f'P3 gates: {p3_gates}')
assert p3_modules[0] == '12-tts-voiceover', 'First P3 module should be TTS'
assert p3_modules[-1] == '11-editing-rhythm', 'Last P3 module should be editing'
assert p3_gates[0] == 'G-TTS', 'First P3 gate should be G-TTS'
assert p3_gates[-1] == 'G-EditRhythm', 'Last P3 gate should be G-EditRhythm'
print('All assertions passed')
"
```

### 回滚

```bash
git checkout HEAD -- movie_pipeline/jobctl/constants.py scripts/run_e2e.sh
```

---

## 五、Phase 4 — 模块代码改造

### 概述

这是工作量最大的阶段。核心改动在 Module 08（LLM prompt 重设计）和 Module 09（职责重写）。

### 4.1 Module 08 (导演创作) — 大改

**目标**: 08 从"只写旁白"变为"写旁白 + 段落级镜头绑定 + 转场意图 + 节奏意图"。

**改动范围**:
- `run.py`: result.json metrics 新增 `min_planned_shots_per_segment`, `segments_with_pacing_intent_pct`, `total_duration_budget_sec`, `planned_shots_invalid_sequence_pct`
- `lib/planner.py`: LLM prompt 重构——要求 LLM 输出包含 `planned_shots`, `transition_hints`, `pacing_intent`, `duration_budget_sec`
- `prompts/`: LLM prompt 模板更新
- manifest 新增输入: `sequence_index` (从 03)、`content_profile` (从 04)

**关键风险**: LLM 是否能稳定产出新格式？需要:
1. 先设计 LLM response 格式
2. 制作 mock response 文件放入 `scripts/fixtures/strict_quality/sintel/08-responses/`
3. 用 mock 跑通全链路
4. 最后换真实 LLM 验证

**验证**:
```bash
# 单模块运行 + 契约校验
python modules/08-scriptwriting/run.py --input-manifest ... --output-dir ... --run-id test
python -m movie_pipeline.jobctl validate --run-id test  # 检查 schema 合规
```

### 4.2 Module 09 (镜头验证) — 大改

**目标**: 09 从"从 sequence 池选镜头"变为"验证 08 的镜头计划 + 精确化 in/out 点 + 回退替换"。

**改动范围**:
- `run.py`: 新增 `voiceover_timestamps` 必需输入；result.json metrics 新增 `source_verified_pct`, `fallback_applied_pct`, `fallback_applied_count`
- `lib/planner.py`: 核心逻辑重写
  - 旧: `_plan_segment_by_timeline()` → 从 sequence 池采样
  - 新: `_validate_and_refine()` → 读 08 的 planned_shots，逐个验证 sequence_id 存在性，计算精确 in/out 点（基于 12 的 TTS 时长），不可行时同范围回退替换
- `lib/validator.py`: 验证逻辑适配新 shot 结构

**验证**:
```bash
python modules/09-shot-planning/run.py --input-manifest ... --output-dir ... --run-id test
# 检查: route_breakdown 只有 verified_direct / fallback_substitution
# 检查: 每个 shot 有 source_verified / fallback_applied 字段
```

### 4.3 Module 11 (时间线组装) — 中改

**目标**: 11 从"自主选镜+定节奏+定转场+组装"变为"纯组装"。

**改动范围**:
- `lib/transitions.py`: 从自主决策转场改为读 08 的 `transition_hints`
- `lib/rhythm.py`: 从自主调节节奏改为读 09 的 `target_duration_sec`
- `lib/mapper.py`: 保持排序逻辑，移除二次筛选

**验证**:
```bash
python modules/11-editing-rhythm/run.py --input-manifest ... --output-dir ... --run-id test
# 检查: edl-timeline.json 的 transition 类型与 08 的 transition_hints 一致
```

### 4.4 Module 04 (分类路由) — 小改

**目标**: 04 新增 `prompt_template_id` 和 `budget_constraints` 输出。

**改动范围**:
- `run.py`: content_profile 输出新增两个字段

**验证**:
```bash
python -c "
import json
profile = json.load(open('runs/.../artifacts/04-content-classifier/content_profile.json'))
assert 'prompt_template_id' in profile
assert 'budget_constraints' in profile
print('OK')
"
```

### 整体验证

```bash
# Phase 4 完成后，逐模块 LSP diagnostics
# 04, 08, 09, 11 的 run.py 和 lib/ 文件全部无 error
```

### 回滚

```bash
git checkout HEAD -- modules/08-scriptwriting/ modules/09-shot-planning/ modules/11-editing-rhythm/ modules/04-content-classifier/
```

---

## 六、Phase 5 — Prompt 模板创建

### 目标
创建 `prompts/templates/` 目录和初始模板文件。

### 文件清单

```
prompts/
├── templates/
│   ├── base.md                 # 共用规则（角色定义、输出格式、质量要求）
│   ├── dialogue_sparse.md      # 对白稀疏型（如 Sintel）
│   ├── action_heavy.md         # 动作密集型（占位）
│   ├── documentary.md          # 纪录片型（占位）
│   └── original_cut.md         # 原声剪辑型（占位）
```

当前只需完整实现 `base.md` + `dialogue_sparse.md`（Sintel 验证用），其余为占位。

### 验证

```bash
# 文件存在
ls prompts/templates/base.md prompts/templates/dialogue_sparse.md

# Module 08 可加载（需要 08 代码已改造完成）
python -c "
from pathlib import Path
templates = Path('prompts/templates')
assert (templates / 'base.md').exists()
assert (templates / 'dialogue_sparse.md').exists()
print('Templates OK')
"
```

---

## 七、Phase 6 — E2E 全链路验证

### 目标
用 Sintel 片源跑完整 strict run，验证新架构端到端可用。

### 前置条件
- Phase 1-5 全部完成
- Mock LLM response 文件已更新（08 的 response 需包含 planned_shots 等新字段）

### 执行

```bash
bash scripts/run_e2e.sh --mode=strict
```

### 验证标准

| 检查项 | 标准 |
|--------|------|
| 模块完成 | 12/12 模块 status=done |
| Gate | 所有 gate PASS（soft gate 允许 SOFT_FAIL） |
| 08 产物 | script-segments.json 包含 planned_shots, transition_hints, pacing_intent, duration_budget_sec |
| 09 产物 | shot-plan.json 的 route 只有 verified_direct/fallback_substitution |
| 11 产物 | edl-timeline.json 的转场类型与 08 transition_hints 一致 |
| 契约校验 | `jobctl validate --run-id <run_id>` PASS |
| 成片 | final.mp4 可播放，时长在预期范围 |

### 回滚

如果 E2E 失败，定位到具体 Phase 回滚对应文件，逐步排查。

---

## 八、风险点

| 风险 | 影响 | 缓解措施 |
|------|------|---------|
| 08 LLM prompt 无法稳定产出 planned_shots | 阻塞全链路 | 先用 mock response 跑通，再调 prompt |
| 旧 run artifacts 不兼容新 schema | 无法复用旧 run 对比 | 预期行为，旧 run 保留在 archive 参考 |
| run_e2e.sh 模块顺序改错 | P3 链路断裂 | Phase 3 有独立语法+顺序验证 |
| 09 回退替换逻辑不完善 | source_verified_pct 过低 | 先用 Sintel 数据调参，sequence 池足够大 |

---

## 九、里程碑

| 里程碑 | 完成标志 | 预计工作量 |
|--------|---------|-----------|
| M1: Schema + Gate 就绪 | Phase 1-2 验证通过 | 小（配置变更） |
| M2: 执行链路就绪 | Phase 3 验证通过 | 小（编排变更） |
| M3: 模块代码就绪 | Phase 4 验证通过 | **大**（08 prompt 重设计是核心） |
| M4: 全链路验证通过 | Phase 5-6 验证通过 | 中（集成+调试） |

**关键路径**: Phase 4.1 (Module 08) 是整个改造的瓶颈——08 的 LLM prompt 需要重新设计，且必须验证 LLM 能稳定产出新格式。建议最先启动这部分的设计与 mock 验证。

---

> **历史文档**: `docs/archive/roadmap-v022.md`, `docs/archive/architecture-v022.md`
> **业务方案**: `docs/v023/business.md`
> **技术架构**: `docs/v023/architecture.md`
