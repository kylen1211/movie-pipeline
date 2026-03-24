# minimal_job — 冒烟测试示例

> 验证 jobctl 全链路: init → merge-result → validate → checkpoint

## 前置条件

- Python 3.11+，已安装 `jsonschema`
- FFmpeg（仅用于生成测试视频）
- 项目虚拟环境已激活

## 快速运行

```bash
# 从项目根目录
cd examples/minimal_job
bash run_smoke_test.sh
```

## 步骤说明

1. **生成测试视频**: 用 FFmpeg 生成 1 秒黑屏 + 静音的 mp4 文件
2. **jobctl init**: 初始化 job，产出 `runs/<run_id>/job.json`
3. **模拟模块输出**: 将 `mock_result.json` 写入 artifacts 目录
4. **jobctl merge-result**: 合并模块结果到 job.json
5. **jobctl validate**: 校验 job.json 合法性
6. **jobctl checkpoint**: 检查 G-Ingest 门禁状态

## 预期输出

```
[1/6] Generating test video...
[2/6] jobctl init...
run_YYYYMMDD_NNN
[3/6] Preparing mock result...
[4/6] jobctl merge-result...
[5/6] jobctl validate...
Validation passed for run_YYYYMMDD_NNN (strict=False)
[6/6] jobctl checkpoint G-Ingest...
G-Ingest: PASS (P0 is done)

✅ Smoke test passed!
```

## 清理

smoke test 脚本会自动清理生成的测试文件和 run 目录。
如需保留中间产物用于调试，注释掉脚本末尾的 cleanup 部分。
