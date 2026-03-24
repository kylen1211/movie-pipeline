# ⑱ 发布上线（YouTube Publish）

> 难度：🟡 中等 | 阶段：发布（决定触达） | 依赖：⑭⑮⑯⑰ | 被依赖：无

## 模块定位

本模块在原始 16 模块规划中缺失，由 Oracle 评估后标记为必要模块，理由是"产物落地"是整条流水线的最终目标，缺少发布模块意味着所有制作产物只能停留在本地，无法触达观众。本模块消费⑰的最终 MP4、⑮的封面图和⑯的元数据 JSON，通过 YouTube Data API v3 完成视频上传、元数据同步、字幕轨道上传和发布状态确认，形成从"制作完成"到"视频上线"的完整闭环。这是流水线的终端模块，无下游依赖。

## 输入 / 输出

| 方向 | 内容 | 格式 |
|------|------|------|
| 输入 | 最终 MP4 文件 | MP4（来自⑰，符合 YouTube 规格） |
| 输入 | 封面图（Thumbnail） | PNG（来自⑮，1280×720 像素） |
| 输入 | 元数据 JSON（Metadata JSON） | JSON（来自⑯，含 title/description/tags/chapters/hashtags） |
| 输入 | 字幕文件（Subtitle File） | VTT（来自⑭，用于软字幕轨道上传） |
| 输出 | YouTube 视频 URL | 字符串（格式：`https://youtu.be/{video_id}`） |
| 输出 | 发布状态报告 | JSON（含上传状态、视频处理状态、元数据同步状态、版权检测结果） |

## 难度分层

| 层级 | 描述 | 自动化可行性 | 当前实现等级 |
|------|------|-------------|------------|
| **基础层** | OAuth 认证、视频上传、元数据设置（标题/描述/标签/封面/字幕） | ✅ YouTube Data API v3 提供完整接口，流程固定，可完全自动化 | ✅ 已覆盖 |
| **进阶层** | 排期发布（scheduled publish）+ 批量管理 + analytics（数据分析）回传 | ⚠️ API 配额管理复杂，批量操作需要队列调度，analytics 回传需要额外数据存储 | ⚠️ 部分覆盖 |
| **专业层** | A/B 测试（封面/标题变体测试）+ 自动优化发布时间（基于历史数据） | ❌ 需要大量历史数据积累和统计分析能力，v1 不覆盖 | ❌ 未覆盖 |

## 隐含子能力（实现时易漏）

> 来源：Oracle 评估反馈

- OAuth 认证与令牌刷新（OAuth token refresh）：YouTube Data API v3 使用 OAuth 2.0 认证，access token 有效期仅 1 小时，必须持久化 refresh token 并在 access token 过期前自动刷新。若 refresh token 也过期（通常 6 个月未使用），需要重新走完整的 OAuth 授权流程。v1 需要将 token 持久化存储（加密存储在本地文件），并在每次 API 调用前检查 token 有效期。

- 分片上传（resumable upload）：YouTube 视频文件通常较大（数百 MB 到数 GB），必须使用 YouTube API 的 resumable upload 协议（分片上传），而非简单的 multipart upload。分片上传支持断点续传（resume from breakpoint）：若上传中断，可从上次成功的分片位置继续，无需重新上传整个文件。v1 需要在本地记录上传进度（upload session URI + 已上传字节数），以支持断点续传。

- 失败重试机制（retry with backoff）：网络波动、API 限流（rate limiting）、服务器临时错误（5xx）都可能导致上传失败。v1 需要实现指数退避重试（exponential backoff retry）：最多重试 3 次，每次重试间隔翻倍（1s → 2s → 4s）。超过重试次数后终止并记录详细错误信息，供人工排查。

- 元数据一次性同步（atomic metadata sync）：标题、描述、标签、封面、字幕轨道、章节时间戳必须在视频上传完成后一次性设置，避免视频在元数据不完整的状态下短暂公开（若发布策略为立即公开）。v1 的发布流程：先上传视频（设为 private 私密状态）→ 设置所有元数据 → 上传封面 → 上传字幕轨道 → 最后切换为目标发布状态（public/scheduled）。

- 发布后状态确认（post-publish status verification）：视频上传成功后，YouTube 后台需要时间进行转码处理（processing），处理完成前视频无法正常播放。v1 需要在上传后轮询视频状态（`videos.list` 接口的 `status.uploadStatus` 字段），等待状态变为 `processed` 后再确认发布成功。同时检查版权警告（`contentDetails.contentRating`），若有版权 strike 则触发告警。

- 隐私/排期发布流程（privacy & scheduled publish）：支持三种发布模式：private（私密，仅自己可见）、unlisted（不公开，有链接可访问）、public（公开）。排期发布（scheduled）需要设置 `status.publishAt` 字段为未来时间，视频在该时间自动切换为 public。v1 默认使用 private → 确认后手动切换为 public 的两步发布流程，降低误发布风险。

## v1 实现策略

使用 Google API Python Client 库调用 YouTube Data API v3。启动时加载持久化的 OAuth token（`~/.movie-pipeline/youtube_token.json`），若 token 不存在或已过期则触发 OAuth 授权流程（浏览器弹窗授权）。

上传流程：使用 `videos.insert` 接口的 resumable upload 模式上传 MP4 文件，分片大小 10MB，实时显示上传进度，本地记录 upload session URI 支持断点续传。上传完成后，依次调用 `videos.update` 设置元数据（标题/描述/标签）、`thumbnails.set` 上传封面、`captions.insert` 上传 VTT 字幕轨道。

发布状态确认：上传完成后每 30 秒轮询一次视频状态，最多等待 30 分钟，状态变为 `processed` 后记录视频 URL 并输出发布状态报告。若 30 分钟内未处理完成，记录告警并输出当前状态，不阻塞流水线。

## 门控与验收

| 检查项 | 阈值 | 失败处理 |
|--------|------|---------|
| 上传成功 | HTTP 200，视频 ID 非空 | 指数退避重试最多 3 次，仍失败则终止并告警 |
| 视频可播放 | `status.uploadStatus == "processed"` | 等待最多 30 分钟，超时则记录告警，不阻塞 |
| 元数据完整性 | 标题/描述/标签/封面均已设置 | 检查各步骤的 API 响应，失败步骤单独重试 |
| 无版权 strike | `contentDetails.contentRating` 无警告标记 | 触发告警，通知人工处理，不自动删除视频 |
| 字幕轨道上传 | VTT 文件上传成功，字幕轨道可见 | 记录告警，字幕上传失败不阻塞视频发布 |

## 降级方案

- OAuth token 过期需要重新授权：暂停流水线，输出授权 URL，等待用户完成浏览器授权后继续。不支持无人值守的 token 重新授权（需要人工操作）。
- 封面上传失败：记录告警，视频使用 YouTube 自动生成的封面，流水线继续运行，在报告中标注 `thumbnail: auto_generated`。
- 字幕轨道上传失败：记录告警，视频无软字幕轨道（硬字幕已烧入视频，不受影响），流水线继续运行，在报告中标注 `soft_subtitle: unavailable`。
- 视频处理超时（30 分钟内未完成）：输出当前视频 URL（视频已上传但可能尚未可播放），在报告中标注 `processing_status: pending`，提示用户稍后手动确认。

## 发布-claim 闭环状态机（P0 — 开发前必须定义）

> ⚠️ 来源：外部深度审查报告一致建议将发布与 claim 处置抽象为结构化状态机，覆盖 blocked/region-blocked 的返工路径。

### 状态流转定义

```
draft → uploading → uploaded → processing → unlisted_check
  │                                              │
  │                    ┌─────────────────────────┘
  │                    │
  │              ┌─────┴─────┐
  │              │           │
  │         no_claim    has_claim
  │              │           │
  │              ▼           ▼
  │          public    ┌─────┴─────────┐
  │                    │               │
  │              monetize/track    blocked/region_blocked
  │                    │               │
  │                    ▼               ▼
  │               public         auto_remediate
  │             (accept claim)        │
  │                              ┌────┴────┐
  │                              │         │
  │                         remediated   failed
  │                              │         │
  │                              ▼         ▼
  │                          reupload   human_review
  │                              │
  │                              └──→ uploading (循环)
  │
  └──→ failed (上传失败 → 重试 / 人工介入)
```

### job.json 新增字段

| 字段 | 类型 | 说明 |
|------|------|------|
| `publish_state` | string | 当前发布状态（draft / uploading / uploaded / processing / unlisted_check / public / auto_remediate / reupload / failed / human_review） |
| `claim_state` | string | claim 检测结果（none / monetize / track / blocked / region_blocked） |
| `block_scope` | string | 被封锁范围（仅 blocked/region_blocked 时有值，如 "worldwide" / "US,UK"） |
| `claim_details` | object[] | claim 详情列表（`{type, asset, policy, affected_segment}`） |
| `rework_action` | string | 返工动作（erase_song / trim_segment / replace_song / replace_visual / full_rerender） |
| `rework_count` | int | 返工次数（防止无限循环，硬上限 3 次） |
| `remediation_tool` | string | 处置工具（youtube_studio / local_rerender） |

### 与②合规模块的联动

- ⑱检测到 blocked/region_blocked → 回调②的 `post_upload_claim_policy` 决定处置动作
- 处置工具优先级：YouTube Studio 内置工具（Erase song / Trim / Replace）→ 本地重渲染
- **YouTube Studio 工具注意事项**：保存后不可回滚，必须在本地保留原始成片备份
- `rework_count ≥ 3` → 强制转入 `human_review` 状态，不再自动处置

## 已知问题与攻克方向

YouTube Data API v3 有严格的配额限制（quota limit）：每个项目每天默认 10,000 单位配额，视频上传消耗 1,600 单位，频繁上传可能触发配额耗尽。v2 计划引入配额监控（quota monitoring），在每次 API 调用前检查剩余配额，配额不足时暂停上传并告警。

v1 应实现极简配额预算器（P1）：在每次 API 调用后记录 units 消耗估算（上传 = 1600 units，更新 = 50 units，查询 = 1 unit），累计当日消耗并与 10,000 上限对比。当剩余配额 < 2000 units 时输出警告，< 1600 units 时暂停上传并告警。消耗记录写入 `job.json` 的 `api_quota_used` 字段，供运营监控。来源：外部深度审查报告建议。

当前 OAuth 授权流程需要浏览器交互，不适合完全无人值守的自动化场景。v2 计划研究 YouTube API 的服务账号（service account）认证方式，实现真正的无人值守上传，但需要确认 YouTube API 是否支持服务账号（目前文档显示部分接口不支持）。

发布后的 analytics 数据（观看量、点击率、平均观看时长）目前未回传到流水线，无法形成数据驱动的优化闭环。v2 计划在发布后 24 小时和 7 天分别拉取 analytics 数据，写入本地数据库，为⑯ SEO 元数据生成模块的 A/B 测试提供数据支撑。

## 参考资料

→ 见 [参考资料索引](../references/index.md#⑱)
