# ⑨ 镜头规划（09-shot-planning）- 实现规格

> 版本: v0.1 | 状态: 初版（含 Sintel Fix 回写） | 作者: Jimi

---

## 一、模块概要

| 项 | 说明 |
|----|------|
| 模块名 | `09-shot-planning` |
| 类型 | CLI 模块 |
| 阶段 | P2 |
| 职责 | 将脚本段落映射为可剪辑镜头计划，输出 `shot-plan.json` 与质量指标 |
| 入口 | `modules/09-shot-planning/run.py` |
| 版本 | `0.1.0` |

---

## 二、CLI 参数定义

严格遵循流水线统一接口，不新增模块私有 CLI 参数：

```bash
python modules/09-shot-planning/run.py \
  --input-manifest <path/to/input-manifest.json> \
  --output-dir <path/to/output/> \
  --run-id <run-id> \
  [--resume]    # 命中同 inputs_hash 的 result.json 时直接复用
  [--force]     # 清理 output-dir 下 result/shot-plan 后全量重跑
```

### input-manifest 字段

```json
{
  "schema_version": "1.0",
  "module_name": "09-shot-planning",
  "module_version": "0.1.0",
  "run_id": "run_20260301_001",
  "attempt": 1,
  "params": {
    "min_confidence": 0.3,
    "coverage_threshold": 0.95,
    "max_reuse_penalty": 0.2
  },
  "inputs": [
    {
      "role": "scene_index",
"path": "runs/<run-id>/artifacts/03-note-taking/scene_index.json",
      "sha256": "..."
    },
    {
      "role": "script_segments",
      "path": "runs/<run-id>/artifacts/08-scriptwriting/script-segments.json",
      "sha256": "..."
    },
    {
      "role": "narrative_constraints",
      "path": "runs/<run-id>/artifacts/05-narrative-perspective/narrative-constraints.json",
      "sha256": "..."
    }
  ]
}
```

**必填 inputs 角色**：
- `scene_index`
- `script_segments`

**可选 inputs 角色**：
- `narrative_constraints`（当前会消费 `beat_markers.time_range` 作为 `beat_anchor` 路由输入）
- `content_profile`（当前用于传入片型参数并回写 `content_profile_type` 指标）

**params 默认值**：
- `min_confidence`: `0.3`
- `coverage_threshold`: `0.95`
- `max_reuse_penalty`: `0.2`

---

## 三、输入输出定义

### 输入（按 role）

| 角色 | 必填 | 数据来源 | 关键字段 |
|------|------|----------|----------|
| `scene_index` | ✅ | ③ 模块 | `sequences[].id/end_sec/shots[]/dialogue_segments[]` |
| `script_segments` | ✅ | ⑧ 模块 | `segments[].id/index/text/shot_hint_keywords/duration_sec/word_count` |
| `narrative_constraints` | ❌ | ⑤ 模块 | `beat_markers[].time_range/start_sec/end_sec` |
| `content_profile` | ❌ | ④ 模块 | `content_type/parameters.cuts_per_min` |

### 输出文件（写入 output-dir）

| 角色 | 文件名 | 说明 |
|------|--------|------|
| `shot_plan` | `shot-plan.json` | 镜头规划主产物 |
| - | `result.json` | 模块结果信封，包含 metrics / error / outputs |

### `result.json` 输出摘要（本模块）

```json
{
  "ok": true,
  "module_name": "09-shot-planning",
  "module_version": "0.1.0",
  "outputs": [
    {
      "role": "shot_plan",
      "path": "shot-plan.json",
      "sha256": "..."
    }
  ],
  "metrics": {
    "total_segments": 6,
    "total_shots_assigned": 101,
    "coverage_pct": 100.0,
    "avg_confidence": 0.385,
    "key_beat_candidate_segments": 4,
    "key_beat_candidate_coverage_pct": 100.0,
    "bridge_candidate_count": 3,
    "bridge_candidate_density": 0.75,
    "literal_candidate_segments": 4,
    "literal_candidate_coverage_pct": 100.0,
    "subtitle_anchor_count": 5,
    "fallback_count": 0,
    "fallback_ratio_pct": 0.0,
    "reuse_count": 2,
    "source_span_sec": 882.72,
    "source_span_pct": 99.405,
    "unique_window_count": 99,
    "unique_window_ratio": 0.98,
    "content_profile_type": "dialogue_sparse",
    "degraded": false
  },
  "error": null
}
```

---

## 四、核心算法/处理流程

```text
Step 1: 读取并校验 input-manifest
  - module_name 必须为 09-shot-planning
  - inputs 至少包含 scene_index + script_segments

Step 2: 解析参数与输入文件
  - 读取 min_confidence / coverage_threshold / max_reuse_penalty
  - 校验输入文件存在，若提供 sha256 则做一致性检查

Step 3: 加载数据
  - scene_index 读取 sequences
  - script_segments 提取 segments 列表
  - narrative_constraints 提取 beat_markers（如有）
  - content_profile 提取 cuts_per_min / content_type（如有）
  - segments 为空则直接失败

Step 4: 逐段落镜头规划（create_shot_plan）
  - 关键词提取：优先 shot_hint_keywords，否则从 text 自动抽取
  - 路线 A: anchor_by_subtitle（字幕锚定）生成候选
  - 若候选为空、复用耗尽或最高置信度低于 min_confidence，切换路线 B: beat_anchor（基于 beat_markers.time_range）
  - 若 beat_anchor 仍不可用，切换路线 C: distribute_by_timeline
  - 对候选应用重复惩罚（已用 shot 的 confidence 扣减 max_reuse_penalty）

Step 5: 候选耗尽保护（Fix A + Q3）
  - 若所有高于阈值候选都来自已复用镜头，或候选均低于阈值
  - 先尝试 beat_anchor，再决定是否回退到 timeline fallback，避免对白稀疏段直接掉到低解释性路线

Step 6: 时长充足性选择（Fix F）
  - _select_sufficient_candidates 目标改为 narration_duration × 1.1
  - 并保证最少 2 个镜头
  - 若首轮选中镜头总源时长仍不足 narration_duration
    - 合并额外 timeline fallback 候选后重新选择

Step 7: 最终兜底
  - 若仍无候选，使用首个可用镜头 hard fallback（confidence=0.1）

Step 8: 汇总 assignments 并验证（validate_plan）
  - 计算 coverage/route/fallback/reuse/source span/unique window 指标
  - 计算 content_profile_type
  - degraded 判定:
    - coverage_pct < coverage_threshold*100，或
    - source_span_pct < 20，或 unique_window_ratio < 0.25

Step 9: 输出
  - 落盘 shot-plan.json
  - 写 result.json（含 outputs/metrics/provenance/error）
```

---

## 五、幂等/重跑策略

| 场景 | 行为 |
|------|------|
| 首次运行 | 全量执行并写入 `shot-plan.json` + `result.json` |
| `--resume` | 若 `shot-plan.json` 已存在且 `result.json.inputs_hash` 与本次一致，直接复用结果 |
| `--force` | 先删除 `result.json`、`shot-plan.json`、`work/`，再重新执行 |
| 输入或参数变化 | `inputs_hash` 改变，不命中 resume，触发重新计算 |

幂等性定义：同一 `input-manifest`（含 params/inputs）在相同代码版本下，输出结构与决策路径一致。

---

## 六、失败分类与返回码

| 场景 | error.code | error.tier | 退出码 | 说明 |
|------|------------|------------|--------|------|
| 成功完成 | - | - | 0 | 正常输出 |
| 覆盖率或多样性不足 | `SHOT_PLAN_LOW_COVERAGE` | degradable | 20 | `shot-plan.json` 已生成，`result.ok=false` |
| Manifest 非法 | `SHOT_PLAN_INVALID_MANIFEST` | unrecoverable | 30 | module_name/inputs/schema 错误 |
| 输入 JSON 非法或空 | `SHOT_PLAN_INVALID_INPUT` | unrecoverable | 30 | 如 `script_segments` 为空 |
| 输入文件不存在 | `SHOT_PLAN_FILE_NOT_FOUND` | unrecoverable | 30 | 指定 role 文件缺失 |
| 输入 SHA 不匹配 | `SHOT_PLAN_SHA256_MISMATCH` | unrecoverable | 30 | 完整性校验失败 |
| 未捕获异常 | `SHOT_PLAN_UNEXPECTED` | unrecoverable | 30 | 兜底异常路径 |
| retryable 预留码 | - | retryable | 10 | 当前 `run.py` 未显式返回该码，保留给编排层统一语义 |

---

## 七、产物 Schema

`shot-plan.json` 由 `contracts/shot-plan.schema.json` 约束，顶层字段如下：

| 字段 | 类型 | 说明 |
|------|------|------|
| `schema_version` | string | 固定 `1.0` |
| `module_version` | string | 模块版本，形如 `x.y.z` |
| `total_segments` | integer | 输入段落总数 |
| `total_shots_assigned` | integer | 分配镜头总数 |
| `coverage_pct` | number | 段落覆盖率（0-100） |
| `avg_confidence` | number | 平均置信度（0-1） |
| `key_beat_candidate_segments` | integer | 至少包含一个 `beat_anchor` 候选的段落数 |
| `key_beat_candidate_coverage_pct` | number | 含 key beat 候选的段落覆盖率 |
| `bridge_candidate_count` | integer | 被显式标记为边界桥接候选的镜头数 |
| `bridge_candidate_density` | number | 平均每段提供的桥接候选密度 |
| `literal_candidate_segments` | integer | 至少包含一个 literal 路线（当前以 `subtitle_anchor` 计）的段落数 |
| `literal_candidate_coverage_pct` | number | literal 候选覆盖段落比例 |
| `route_breakdown.subtitle_anchor` | integer | 字幕锚定镜头数 |
| `route_breakdown.beat_anchor` | integer | 节拍锚定镜头数 |
| `route_breakdown.fallback_timeline` | integer | 时间线兜底镜头数 |
| `assignments` | array | 每段落镜头分配 |
| `fallback_pct` | number | 兜底镜头占比（0-100） |
| `reuse_count` | integer | 被复用 source shot 的数量 |
| `source_span_sec` | number | 所用镜头覆盖的源时间跨度（秒） |
| `source_span_pct` | number | 所用镜头覆盖的源时间跨度占比（Fix B） |
| `source_coverage_sec` | number | 合并 source window 后的总覆盖时长 |
| `source_coverage_pct` | number | 合并 source window 后覆盖源片的百分比 |
| `max_source_gap_sec` | number | 全局最大 source 缺口 |
| `source_end_gap_sec` | number | source 最后命中位置到源片末尾的缺口 |
| `source_end_sec` | number | 当前规划触达的最远 source 时间 |
| `unique_window_count` | integer | 唯一时间窗口数量（按 round(in/out)） |
| `unique_window_ratio` | number | 唯一窗口占总镜头比例（Fix B） |
| `degraded` | boolean | 是否降级 |

### `assignments[]` 结构

| 字段 | 类型 | 说明 |
|------|------|------|
| `segment_id` | string | 段落 ID，格式 `seg_###` |
| `segment_index` | integer | 段落序号 |
| `coverage` | boolean | 该段是否分配到镜头 |
| `shots` | array | 该段镜头列表（schema 中 `minItems: 1`） |

### `shots[]` 结构

| 字段 | 类型 | 说明 |
|------|------|------|
| `shot_id` | string | 镜头 ID，格式 `shot_####` |
| `sequence_id` | string | 场景 ID，格式 `seq_###` |
| `in_point` | number | 入点（秒） |
| `out_point` | number | 出点（秒） |
| `confidence` | number | 匹配置信度（0-1） |
| `route` | enum | `subtitle_anchor` / `beat_anchor` / `fallback_timeline` |
| `match_details` | object | 匹配细节（关键词/窗口等）；若 `bridge_candidate=true` 表示该镜头被显式注入为章节边界桥接候选 |
| `fallback_type` | string/null | 当前仅 `timeline_uniform` 或 `null` |

---

## 八、附录: Sintel 出片修复记录

### Fix A: 候选被复用耗尽时强制时间线兜底

- 位置：`modules/09-shot-planning/lib/planner.py` `create_shot_plan`
- 问题：字幕锚定候选存在，但高于阈值的候选全部是已复用镜头，导致重复画面堆积
- 修复：新增 `all_from_used` 判定，命中后强制 `distribute_by_timeline`
- 效果：避免同一 source window 反复命中，提升镜头新鲜度

### Fix B: 增加源覆盖与窗口多样性指标

- 位置：`modules/09-shot-planning/lib/validator.py` `validate_plan`
- 新增指标：
  - `source_span_pct` = `source_span_sec / total_duration_sec * 100`
  - `unique_window_ratio` = `unique_window_count / total_shots_assigned`
- 输出：两个指标写入 `shot-plan.json` 与 `result.metrics`
- 作用：用于识别“覆盖率高但来源集中”的伪优结果

### Fix F: 时长充足性策略升级

- 位置：`modules/09-shot-planning/lib/planner.py`
  - `_select_sufficient_candidates`
  - `create_shot_plan`
- 修复内容：
  - 选镜头目标由“接近旁白时长”改为“至少旁白时长 × 1.1”
  - 最小镜头数提升到 2
  - 若已选 source 时长仍不足 narration 时长，合并额外 timeline fallback 候选后二次筛选
- 效果：缓解后续剪辑中“素材时长不够”的失败路径，提升落地稳定性

### Q3: beat anchor 路由补齐

- 位置：`modules/09-shot-planning/run.py`、`modules/09-shot-planning/lib/planner.py`、`modules/09-shot-planning/lib/anchor.py`
- 修复内容：
  - `run.py` 将 `narrative_constraints.beat_markers` 与 `content_profile` 真正传入 planner
  - `planner.py` 新增 `beat_anchor` 路由，并在字幕锚点复用耗尽或不足时优先尝试该路线
- `anchor.py` 将 `dialogue_summary` 也纳入锚定文本源，减少对白稀疏段漏锚

### Q4: 全局 source gap 与尾段缺失拦截

- 位置：`modules/09-shot-planning/lib/validator.py`、`modules/09-shot-planning/run.py`
- 修复内容：
  - 新增 `source_coverage_sec`、`source_coverage_pct`、`max_source_gap_sec`、`source_end_gap_sec`、`source_end_sec`
  - 当 `max_source_gap_sec > 90` 或 `source_end_gap_sec > 90` 时，直接标记 `degraded=true`
- 效果：在进入 11/17 之前更早拦截“尾段没覆盖、整段剧情缺失”的镜头规划结果
- 效果：strict `run_20260308_010` 中，`avg_confidence=0.385`、`fallback_ratio_pct=0.0`、`route_breakdown.beat_anchor=60`

### Q12: 候选质量指标增强

- 位置：`modules/09-shot-planning/lib/planner.py`、`modules/09-shot-planning/lib/validator.py`、`modules/09-shot-planning/run.py`
- 新增能力：
  - 为章节头尾显式注入 `bridge_candidate`
  - 输出 `key_beat_candidate_segments` / `key_beat_candidate_coverage_pct`
  - 输出 `bridge_candidate_count` / `bridge_candidate_density`
  - 输出 `literal_candidate_segments` / `literal_candidate_coverage_pct`
- 设计语义：这些字段用于衡量“09 给 11 提供了多少结构化支撑”，不直接裁定最终 continuity 成败。
