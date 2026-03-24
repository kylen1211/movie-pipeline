# pyvideotrans 音视频同步架构分析

> 更新: 2026-03-14 | 维护者: Jimi
>
> 来源: https://github.com/jianchang512/pyvideotrans (7.2k stars, GPL-3.0)
> 本地克隆: ~/git/project/pyvideotrans/

---

## 定位

视频翻译配音工具。将视频从一种语言翻译为另一种语言并添加配音。**业界最完善的音视频时长不匹配处理方案。**

## 核心价值（对我们的意义）

pyvideotrans 面临的核心问题与我们完全相同：**配音(TTS)时长 ≠ 原视频时长**。它提供了 6 种策略 + 完整决策树，是我们实现兜底机制的最佳参考。

## 音视频同步决策树

```
配音完成后，比较 audio_time vs video_time
│
├─ audio_time < video_time
│   └─ 追加静音填充 (pydub AudioSegment.silent)
│
├─ audio_time > video_time
│   │
│   ├─ 策略 A: 音频加速 (voice_autorate=True)
│   │   └─ rubberband/atempo 加速音频到匹配
│   │
│   ├─ 策略 B: 视频慢速 (video_autorate=True)
│   │   └─ FFmpeg setpts={pts}*PTS 拉伸视频
│   │
│   ├─ 策略 C: 音频+视频同时 (Both)
│   │   ├─ 超速 ≤1.2x → 只加速音频
│   │   └─ 超速 >1.2x → 各承担一半差值
│   │
│   ├─ 策略 D: 末尾定格 (freeze last frame) ⭐
│   │   └─ tpad=stop_mode=clone:stop_duration={sec}
│   │
│   ├─ 策略 E: 截断音频
│   │   └─ FFmpeg -ss 0 -t {video_time}
│   │
│   └─ 策略 F: 音频末尾填充静音
│       └─ pydub 追加 silent segment
│
└─ audio_time ≈ video_time (±阈值)
    └─ 不处理
```

## 策略 D: 定格末帧（最关键的参考）

```python
# trans_create.py: _video_extend()
def _video_extend(self, duration_ms=1000):
    sec = duration_ms / 1000.0
    cmd = ['-y', '-i', input_video,
           '-vf', f'tpad=stop_mode=clone:stop_duration={sec:.3f}',
           '-c:v', 'libx264',
           '-crf', f'{settings.get("crf", 23)}',
           '-preset', settings.get('preset', 'veryfast'),
           '-an', output_video]
```

**触发时机**: 在最终合成阶段 (`_join_video_audio_srt()`)，所有变速处理完成后，如果 `duration_ms(视频) < audio_ms(配音)`，调用 `_video_extend(audio_ms - duration_ms)` 作为**最终兜底**。

## fn_vas.py 三模式（独立工具窗口）

| audio_process | 名称 | audio < video | audio > video |
|:---:|------|------|------|
| 0 | 截断 | 追加静音 | 截断音频到视频时长 |
| 1 | 加速 | 追加静音 | rubberband/atempo 加速到匹配 |
| 2 | 定格 | 追加静音 | `tpad=stop_mode=clone` 冻帧 |

## FFmpeg 命令模式汇总

| 场景 | FFmpeg 命令 |
|------|------------|
| 定格末帧 | `-vf 'tpad=stop_mode=clone:stop_duration=X'` |
| 视频慢速 | `-vf 'setpts={pts}*PTS' -fps_mode vfr -t {target_s}` |
| 音频加速 (rubberband) | `-filter:a 'rubberband=tempo={rate}' -t {target_s}` |
| 音频加速 (atempo 链式) | `-filter:a 'atempo=2.0,atempo={remainder}'` |
| 音频截断 | `-ss 00:00:00.000 -t {video_time/1000}` |
| 多音轨混合 | `[0:a][1:a]amix=inputs=2:duration=longest[aout]` |
| 音频拼接 | `-f concat -safe 0 -i concat.txt -c:a copy` |

## 控制配置

| 配置键 | 默认值 | 作用 |
|--------|--------|------|
| `voice_autorate` | `True` | 启用音频自动加速 |
| `video_autorate` | `False` | 启用视频自动慢速 |
| `align_sub_audio` | `True` | 字幕跟随最终音频位置 |
| `remove_silent_mid` | `False` | 去掉字幕间静默区间 |
| `max_audio_speed_rate` | `100` | 音频加速最大倍率 |
| `max_video_pts_rate` | `10` | 视频 PTS 慢速最大倍率 |
| `crf` | `24` | 重编码质量 |
| `preset` | `veryfast` | FFmpeg 编码预设 |

## 关键代码位置

| 功能 | 文件 | 行号 |
|------|------|------|
| 定格末帧实现 | `videotrans/task/trans_create.py` | `_video_extend()` L1181 |
| 定格触发判断 | `videotrans/task/trans_create.py` | `_join_video_audio_srt()` L1279 |
| 变速决策引擎 | `videotrans/task/_rate.py` | `SpeedRate._calculate_adjustments()` L405 |
| rubberband 加速 | `videotrans/util/help_ffmpeg.py` | `precise_speed_up_audio()` |
| fn_vas 三模式 | `videotrans/winform/fn_vas.py` | L114-171 |

## 对 movie-pipeline 的启示

1. **定格末帧是最终兜底**: 放在所有变速处理之后，作为最后一道防线
2. **`tpad=stop_mode=clone`**: FFmpeg 原生支持，无需额外编码逻辑
3. **多策略组合**: 不是只用一种策略，而是按优先级链式处理
4. **阈值控制**: `max_audio_speed_rate` 和 `max_video_pts_rate` 防止极端情况
5. **合成时检测而非预检测**: 在最终合成前测量实际时长，而非依赖计划时长
