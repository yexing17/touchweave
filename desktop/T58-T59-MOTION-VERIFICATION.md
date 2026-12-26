# T58/T59 运动测试源与帧号序列分析验证记录

2026-12-26 · 对应议题 #6（T58、T59；PERF-04、PERF-05 的辅助测量工具）· 基线 `7557c54`，实施期间合入 `integration/desktop-roadmap` 最新 tip `4eb609d` 后复测 · Windows x64 · Python 3.8.6 · Node 24.0.1 · 本地 Chromium 无头

**结论：交付最小可复用运动测试源页面与离线帧号序列统计工具；合成/模拟测试和夹具无头浏览器测试通过。未操作手机或交互桌面，未取得真机、独立实际呈现或 30 分钟实测证据；不判定 T58/T59 通过，不宣称用户反馈的模糊/掉帧已复现或已定位根因。**

## 本轮新增文件

仅新增以下文件，未改动既有应用默认码率、生产代码、`perf_report.py` 或既有测试/文档：

- `desktop/fixtures/motion.html`：单文件离线运动测试源页面，可直接用浏览器以本地文件打开。
- `desktop/fixtures/motion.test.mjs`：页面脚本的 Node VM 行为测试（阶段、帧号条、rAF 记录、重放、导出）。
- `desktop/fixtures/motion.browser.test.mjs`：复用既有无头浏览器夹具 `desktop/fixtures/browser-harness.mjs` 的真实画布像素与 rAF 测试；仅无头运行，不占用桌面或手机。
- `desktop/motion_report.py`：统一时基帧号序列分析库与命令行（`touchweave.motion.v1` → `touchweave.motion.report.v1`）。
- `desktop/tests/test_motion_report.py`：分析器小步测试（正常、成批缺号、重复卡顿、过采样重复、精确重复、静止、不足一秒、采样不足、非法输入、源帧集合基准、证据边界、CLI）。
- `desktop/tests/test_motion_fixture.py`：测试页离线安全与无头夹具静态约束。
- `desktop/T58-T59-MOTION-VERIFICATION.md`：本记录。

## 可用页面（供自有设备验证）

页面路径：`desktop/fixtures/motion.html`

离线单文件，无外部脚本、样式、字体、图片、网络地址或本地存储；CSP 为 `default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'`。文字记录只在内存中，导出为页面对话框中的本地 JSON 文本。

- **画布**：固定内部尺寸 2400×1080，全屏等比适应窗口；按钮「隐藏界面」可移开工具栏。
- **帧号与黑白条**：左上显示 6 位以上十进制源帧号；右上为 17 位黑白帧号条，**白 = 1，黑 = 0，MSB 在左（左起第 1 格为 bit 16，最右为 bit 0）**，条下标注位序号。17 位可无歧义覆盖 `frame % 131072`，60 Hz 下超过 30 分钟（108000 帧）。
- **阶段**：15 秒循环（900 个 60 Hz 逻辑帧）依次为 `静止基线` 120 帧 → `匀速横移` 180 帧（240 px/s，即 4 px/帧）→ `快速横移` 180 帧（960 px/s，即 16 px/帧）→ `运动停止` 120 帧 → `恢复横移` 180 帧（240 px/s）→ `静止恢复` 120 帧。停止阶段保持纹理位置，恢复阶段从同一位置继续；下一循环连续偏移。
- **清晰静止对照区**：画布上部固定区域包含小字文本行与固定细纹理色块，始终不随阶段移动，也不随源帧变化；运动区域为横向滚动的小字纹理与细纹理行。
- **rAF 记录**：页面以 `requestAnimationFrame` 回调的 60 Hz 逻辑时间生成源帧号；每次实际 rAF 回调都记录 `raf_ms`（原始回调时间戳）、`t_ms`（相对本次运行首个 rAF）、当前显示帧号 `frame`、`changed` 与阶段。迟到的回调跳过逻辑帧号，**不补画漏过的逻辑帧**；帧号条与十进制帧号在运动停止/恢复阶段仍按源帧更新。
- **重放与导出**：「重放」在下一次真实 rAF 回调开始新运行并清空记录；「导出 JSON」打开含 `touchweave.motion.v1` 数据的文本对话框。导出标明 `evidence: "source_raf"` 与声明 `Source requestAnimationFrame timing only; not independent actual desktop presentation evidence.`，`source_frames` 仅列出实际渲染过的逻辑源帧。界面与 JSON 均不声称等同桌面实际呈现。
- **自有设备验证提示**：打开本地文件后可按「全屏」并「隐藏界面」，观察静止对照区与运动纹理、帧号条和阶段切换；可导出 JSON 自留。页面仅作运动测试源与源 rAF 记录；`rAF` 时间与画布像素不是独立实际呈现证据，不能代替 T58/T59 的外部采集/高帧率相机统一时基测量。

## 帧号序列分析工具

```text
python -I desktop/motion_report.py INPUT.json --format markdown
python -I desktop/motion_report.py INPUT.json --format json --out report.json
```

退出码：0 为报告生成成功；2 为输入无法读取或 schema/字段无效。工具**不应用 PERF-04/PERF-05 拟定阈值**（报告固定 `thresholds_applied: false`），只输出观察指标、口径与质量标记。

### 输入 schema · `touchweave.motion.v1`

```json
{
  "schema": "touchweave.motion.v1",
  "source_hz": 60,
  "evidence": "external_presentation",
  "source_frames": [0, 1, 2],
  "samples": [
    {"t_ms": 0.0, "frame": 0},
    {"t_ms": 16.667, "frame": 1}
  ]
}
```

- `source_hz` 必填且为正有限数；`evidence` 必填，取 `external_presentation`（声明为统一时基上的独立实际呈现采集）、`source_raf`（页面/回调源时间）或 `simulated`（合成）；后两者及缺独立呈现证据时 `presentation_evidence=false`，报告保留对应说明。
- `samples` 按统一时基非降序 `t_ms` 与非降序 `frame` 排列；`frame` 为非负整数。相同时间戳仅允许完全相同的重复记录（计入 `exact_duplicate_samples` 并折叠）；不同帧共享同一时间戳、时间或帧号倒退、缺失/非法字段均返回输入错误。
- `source_frames` 可选，须为严格递增非负整数数组；若提供，缺失帧以实际源帧集合为基准（样本帧必须属于该集合），用于避免把源自身跳号归咎于接收/显示。页面导出可直接采用，但 `evidence` 为 `source_raf`，只作源侧记录。

### 指标定义与边界

| 报告字段 | 定义 |
|---|---|
| `duration_s` | 折叠精确重复记录后，首个到最后一个样本的时间差（秒）。 |
| `raw_sample_count` / `sample_count` | 原始样本数 / 折叠精确重复后的样本数。 |
| `exact_duplicate_samples` | 与前一记录 `t_ms` 和 `frame` 均相同的样本数，已折叠。 |
| `repeat_observations` | 折叠精确重复后，相邻样本帧号相同的次数。 |
| `repeat_rate` | `repeat_observations / (sample_count - 1)`，分母明确为折叠精确重复后的相邻样本对数（`repeat_rate_denominator`）；样本不足时为 `null`。 |
| `raw_sample_intervals_ms` | 折叠精确重复后相邻原始样本时间差的最小值、P50、P95、P99、最大值；用于观察采样节奏，不替代呈现间隔。 |
| `distinct_frames` | 连续相同帧号合并后的独立源帧数；每个独立帧的首次出现时间为一次独立出现事件。 |
| `independent_frame_rate_fps` | `(distinct_frames - 1) / (末次独立出现时间 - 首次独立出现时间)`；只有一个独立帧且观察时长大于 0 时为 0（静止）；数据不足时为 `null`。 |
| `frame_intervals_ms` | 相邻**独立帧首次出现事件**的时间差分布（最小、P50、P95、P99、最大；百分位取排序后第 `ceil(q*n)` 个样本）。与原始样本间隔分开报告，避免采样重复掩盖停顿。 |
| `max_stall_ms` | `frame_intervals_ms.max`，即相邻独立实际呈现的最大间隔；无两个独立帧时为 `null`。 |
| `missing_frames` / `missing_frame_rate` / `gap_count` / `max_consecutive_missing` | 缺口基准：若提供 `source_frames`，取观察帧号范围内实际源帧集合；否则取 `[first_frame, last_frame]` 连续整数范围（`expected_basis` 标明）。缺失率分母为基准源帧数；连续缺失按源帧号连续计数。工具明确提示：仅凭缺口不区分源自身跳号、接收或显示丢失。 |
| `worst_1s_distinct_frames` | 在 `[s, s + 1000 ms]` 闭区间内独立帧出现次数的最小值，窗口起点覆盖 `s ∈ [首次独立出现, 末样本时间 - 1000 ms]`；**无事件的窗口保留并计 0**；观察时长不足 1000 ms 时为 `null` 并标记 `duration_lt_1s_window`。 |
| `quality.sampling_adequate` | 至少 2 个可用样本，且原始样本间隔中位数 ≤ 源帧周期 `1000 / source_hz` 的 1.05 倍；不足时 `sampling_issues` 列出 `too_few_samples` / `sampling_slower_than_source`。 |
| `quality.duration_sufficient_for_1s_window` | `duration_s >= 1.0`。 |
| `presentation_evidence` | 仅 `evidence == "external_presentation"` 为 `true`；`source_raf` 与 `simulated` 恒为 `false`，并在 `evidence_note` 说明。 |

`frame_intervals_ms`、`raw_sample_intervals_ms`、`duration_s` 等均按上述定义直接输出；报告对 `duration_s`、`repeat_rate`、`missing_frame_rate`、`independent_frame_rate_fps` 保留 6 位小数。报告含质量标记与口径说明，不含通过/失败阈值判定。

## 小步测试与证据

### 命令与结果

```text
# 基线（工作树创建于 7557c54；合入最新 tip 4eb609d 前后）
python -I -m unittest discover -s desktop/tests -p "test_*.py"
node desktop/fixtures/m0-touch-test.test.mjs

# 本轮验证（在 ticket/6-motion，合入集成 tip 4eb609d 后）
python -I -m unittest discover -s desktop/tests -p "test_*.py"
python -I -m unittest discover -s desktop/tests -p "test_motion*.py"
node desktop/fixtures/motion.test.mjs
node desktop/fixtures/motion.browser.test.mjs
```

- 基线：`Ran 27 tests ... OK`；`fixture behavior tests passed`。
- 合入集成 tip `4eb609d` 后全量 Python：`Ran 53 tests ... OK`（含既有 27 项、后续集成新增项及本轮 14 项）；本轮专项 `Ran 14 tests ... OK`。
- 页面逻辑：`motion fixture behavior tests passed`。
- 无头浏览器：`motion fixture headless browser pixel and rAF tests passed`（本地 Chromium `--headless=new`，仅验证测试页；未占用桌面、手机或设备会话）。

### 小步行为证明（合成/模拟序列）

| 场景 | 测试证据 | 结果 |
|---|---|---|
| 正常 60 Hz | 120 个源帧、约 1.983 s：独立帧率 60.0 fps，帧间隔 P50/P95/P99 约 16.667 ms，最长停顿约 16.667 ms，缺失 0，最差一秒 60，采样充分 | 通过 |
| 成批丢帧 | 缺失帧号 30–35：114 个独立帧，缺失 6（5%），1 段缺口，最长连续缺失 6，最长停顿 116.667 ms，最差一秒 54；提供同一 `source_frames` 后缺失归零但间隔/最差一秒仍可见 | 通过 |
| 重复卡顿 | 帧 20 连续保持 6 次观察、缺失 21–25：原始样本间隔最大 16.667 ms 而独立帧最大停顿 100 ms；重复观察 5，重复率 5/119；独立帧率 57.479 fps；最差一秒 55 | 通过 |
| 过采样重复 / 精确重复 | 120 Hz 重复观察：原始样本 240、独立帧 120，独立帧率仍 60 fps，重复率 120/239，原始间隔 P50 约 8.333 ms；完全相同记录折叠并计入 `exact_duplicate_samples` | 通过 |
| 静止 | 120 个样本全为帧 7：独立帧率 0，帧间隔与最长停顿为 `null`，重复率 1.0，无缺口，最差一秒 0（保留无事件窗口） | 通过 |
| 时长/采样不足 | 30 帧短序列最差一秒为 `null` 且标记不足一秒；30 Hz 稀疏采样标记 `sampling_slower_than_source`；空/单样本标记 `too_few_samples` | 通过 |
| 非法输入 | 错误 schema、`source_hz`、`evidence`、时间/帧号倒退、非法类型、同时间不同帧、非法 `source_frames` 均拒绝 | 通过 |
| 证据边界 | `source_raf` / `simulated` 的 `presentation_evidence=false` 并保留说明；页面导出形状被接受但不当作实际呈现 | 通过 |
| CLI | JSON/Markdown/`--out` 输出、无阈值判定；缺失/坏文件与非法输入退出码 2 | 通过 |
| 页面像素与阶段（无头） | 17 位黑白条像素与 `frame_bits` 一致（0、42、480、599、108000、131071）；运动区域在匀速/快速/恢复阶段变化、停止/静止阶段保持；停止期间帧号条仍从 480 更新到 599；静止对照区在全部采样帧的像素摘要不变；真实 rAF 日志单调；重放产生新运行，导出对话框含 `source_raf` JSON | 通过 |

### 未测项与边界

1. 未连接或操作任何手机；未测 USB/无线、官方 scrcpy 对照、8/16/24/32 Mbps 分组、软解/硬解/降档、窗口缩放、录制开销与 30 分钟连续运行。
2. 未在正常交互桌面运行投屏窗口，未取得独立实际呈现（高帧率相机/统一时钟）或 30 分钟稳定段证据；页面 rAF 记录、解码/绘制回调计数和离屏回读均不能替代。
3. 未测动态清晰度（移动文字可读率、静止/转场恢复时长、细纹理/转场全参考指标）与用户反馈的严重模糊/掉帧复现；未推断根因。
4. 页面是 2400×1080 画布的测试源，浏览器显示缩放、窗口合成与刷新率由外部环境决定；页面本身不校准或证明显示链路帧率/清晰度。
5. 分析工具的采样充分性规则、最差一秒窗口边界、缺失基准与重复率分母均在报告与本文显式记录；未写死 PERF-04/PERF-05 拟议验收阈值，真实验收需按规格另行收集独立证据并登记未测项。
