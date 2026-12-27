# T60 双屏同帧配对、异常分类与延迟分级

2026-12-27 · 对应议题 #37（T60；规格 #36 / PERF-06 · LAT-02 至 LAT-05）· 基线 `1819291` · Windows x64 · Python 3.8.6

**结论：交付离线双屏同帧记录分析工具 `desktop/dual_screen_latency.py`、严格版本化输入/输出 schema、合成夹具和回归测试。合成 240 FPS 相机样本中两屏相隔 4 个相机帧得到约 16.67 ms，重复、缺号、遮挡、无法辨识、负差、帧号回绕、采集缺口和会话/设备/方向切换均可复核。未使用真实相机、未操作手机或交互桌面，未验证 #41 的真人实拍/硬件，也不以合成结果宣称 #6、#7、T58/T59 或双屏延迟达标。**

## 本轮新增文件

仅新增以下文件，未改动现有应用、CLI、既有测试、页面或文档：

- `desktop/dual_screen_latency.py`：离线配对、异常分类与延迟分级库和命令行（`touchweave.dual_screen.v1` → `touchweave.dual_screen.report.v1`）。
- `desktop/tests/test_dual_screen_latency.py`：30 项合成回归测试（时间戳/固定采样率、重复/重现/乱序、回绕对齐、会话/设备/方向/边沿边界、遮挡/无法辨识/缺失/未知帧、采集缺口、倒序行、扫描相位/误差界与有效时间单调拒绝、负差复核与跨零/不确定性分类、未舍入阈值判定、LAT-05 评级边界、样本不足与不可比较、严格校验、确定性、CLI、motion.html 常量复用）。
- `desktop/tests/fixtures/dual-screen-synthetic.json`：T60 合成双屏夹具（`evidence="simulated"`，仅作回归，不是实拍证据）。
- `desktop/DUAL-SCREEN-LATENCY.md`：本记录。

## 命令

```text
# 运行专项测试（Python 3.8+，与 desktop/motion_report.py 相同的 -I 路径）
python -I -m unittest discover -s desktop/tests -p "test_dual_screen_latency.py"

# 合成夹具（Markdown / JSON / 写入文件）
python -I desktop/dual_screen_latency.py desktop/tests/fixtures/dual-screen-synthetic.json --format markdown
python -I desktop/dual_screen_latency.py desktop/tests/fixtures/dual-screen-synthetic.json --format json --out desktop/target/dual-screen-report.json
```

退出码：0 为报告生成成功；2 为输入无法读取、JSON 损坏或 schema/字段校验失败。工具只读取本地 JSON，不访问网络、手机、桌面窗口或相机；输出只写 stdout 或 `--out` 指定路径。

## 输入 schema · `touchweave.dual_screen.v1`

顶层对象只允许 `schema`、`evidence`、`source`、`camera`、`sessions`，未知字段、缺失字段、布尔冒充数字、非法枚举均拒绝。

```json
{
  "schema": "touchweave.dual_screen.v1",
  "evidence": "simulated",
  "source": {
    "source_hz": 60,
    "frame_bar": {
      "bits": 17, "modulo": 131072, "msb_first": true, "white_is_one": true
    },
    "known_frames": [0, 1, 2]
  },
  "camera": {
    "timebase": "unified_ms",
    "timing": "fixed_rate",
    "fps": 240,
    "start_ms": 0
  },
  "sessions": [
    {
      "run_id": 1,
      "session_generation": 1,
      "device_id": "synthetic-phone-a",
      "observations": [
        {
          "camera_frame": 0,
          "phone": {"state": "absent"},
          "desktop": {"state": "absent"}
        },
        {
          "camera_frame": 1,
          "phone": {
            "state": "frame", "frame": 0,
            "direction": "dark_to_light", "event_edge": 0,
            "scan_offset_ms": 0.0, "error_bound_ms": 0.0
          },
          "desktop": {"state": "occluded"}
        }
      ]
    }
  ]
}
```

### 复用运动测试源模型

- `source.frame_bar` 必须精确复用 `desktop/fixtures/motion.html`：`bits=17`、`modulo=131072`（`1 << 17`）、`msb_first=true`、`white_is_one=true`。`source_hz` 为正有限数；帧条读数 `frame` 为 `0..131071`。
- 运动阶段复用 `motion.html` 的 900 帧 / 15 s/60 Hz 循环：`static` 120 帧、`uniform` 180 帧（240 px/s）、`fast` 180 帧（960 px/s）、`stop` 120 帧、`resume` 180 帧（240 px/s）、`settle` 120 帧。阶段由解回绕后的 `source_seq` 对 900 取模确定，报告按阶段分组统计。
- 变色事件模型：`direction` 只为 `dark_to_light` 或 `light_to_dark`（本次变色后的目标颜色）；`event_edge` 为非负整数变色边沿编号。同一会话内一个 `event_edge` 只能对应一个 `direction`，冲突作为输入错误拒绝；不同 `direction` 或不同 `event_edge` 的帧身份永不相配。
- `source.known_frames` 可选，为 `0..131071` 内不重复整数数组；提供时，不在清单内的读数记为 `unknown_frame` 并排除，不进入配对或分母。

### 相机与逐帧读数

- `camera.timebase` 必须为 `"unified_ms"`：两屏观测必须在同一相机统一毫秒时基上。所有时间/时长字段均以 `_ms` 结尾。
- `camera.timing="fixed_rate"`：必须有正有限 `fps`，可选非负 `start_ms`（默认 0）；禁止在观测行写 `t_ms`。相机帧时刻为 `start_ms + camera_frame * 1000 / fps`，时间分辨率为 `1000 / fps` ms。
- `camera.timing="per_frame"`：每个观测行必须有非负有限 `t_ms`，按 `camera_frame` 排序后必须严格递增；不允许 `camera.fps`/`start_ms`。实际采样分辨率按相邻行 `Δt / Δcamera_frame` 的中位数计算；有效帧率低于 120 FPS 时该组不给等级。
- 每屏有效观测时间按真实扫描/可信时间戳规则保持单调：`frame` 行取 `t_ms + scan_offset_ms`，其余状态取 `t_ms`；按 `camera_frame` 排序后任一屏有效时间不得倒退（必须非递减且有限），否则整次输入以校验错误明确拒绝（CLI 退出码 2），不会产出倒置区间或负误差界。`fixed_rate` 同样校验解析后的有效时间。
- 可选 `camera.scan_readout_ms` 为非负有限数；提供时，读数 `scan_offset_ms` 的绝对值不得超过它。
- 观测行：`camera_frame` 为会话内唯一非负整数；`phone`、`desktop` 各为严格读数对象；`camera_duplicate=true` 表示相机重复帧，整行跳过首见处理并单独计数（两屏读数跳过数记为 `camera_duplicate_readings_skipped`）。输入行可按任意顺序给出，按 `camera_frame` 排序处理，行序下降次数记 `input_rows_reordered`。
- 读数 `state`：`frame`、`unreadable`（无法辨识/模糊）、`occluded`（遮挡）、`absent`（源未生成/无内容）。`state="frame"` 时必须有 `frame`、`direction`、`event_edge`，可选 `scan_offset_ms`（有符号有限数，默认 0）与 `error_bound_ms`（非负有限数，默认 0）；其他状态禁止附带这些字段。

### 会话与边界

- 每个会话块固定 `run_id`、`session_generation`、`device_id`，可选 `source_sequence_offset`（非负整数，默认 0，加到解回绕序列上用于输出 `source_seq` 和阶段计算）。重复的 `(run_id, session_generation, device_id)` 会话范围直接拒绝。
- 重放、断线、旋转、重新选机必须表现为新的会话块（新的 `run_id`/`session_generation`/`device_id`）；跨会话、跨设备、跨会话代次的帧号即使相同也绝不配对。
- 同一会话内按 `(direction, event_edge, source_seq)` 配对；报告分组再按运动阶段拆分。方向或变色边沿不同的同一源帧记为 `identity_mismatch_frames`，不会跨组配对。

## 配对、回绕与异常口径

- 每屏独立解 17 位帧号回绕：相对上一条已接受读数，模 131072 前向差值在 `(0, 65536)` 为前进（`raw < last_raw` 时计一次回绕）；差值为 0 为同一帧保持；前向差值 `>= 65536` 视为倒退。第二屏首次有效读数按与会话当前最大解回绕序列最近（模 131072）的周期对齐，保证跨回绕也能配上同一源序号。倒退（模差值过大）在输入上按乱序处理，不把重放误认成前进。
- 仅同一源帧在每屏的**首次可见**进入配对统计；每帧每条读数恰有一种处置（`dispositions`）：
  - `first_visible`：新源帧首次可见，进入分组（按方向/边沿/源序号唯一）；
  - `repeat_hold`：与上一条已接受帧相同（240 FPS 相机拍 60 Hz 内容时的正常保持）；
  - `repeat_reappearance`：源的旧帧在另一帧之后再次出现（按倒退且序列此前见过）；
  - `out_of_order`：倒退到此前未见过的源序列，不配对；
  - `unknown_frame`：不在 `known_frames` 清单内；
  - `unreadable` / `occluded` / `absent`：对应读数状态。
- 相机重复帧整行跳过，`dispositions` 与 `raw_reading_count` 的差额等于 `camera_duplicate_readings_skipped`，便于核对不丢记录。
- `capture_gap_frames`/`capture_gap_runs`：会话内 `camera_frame` 相邻编号之间缺失的相机帧数与缺口段数。
- `wrap_transitions`：每屏跨过 17 位回绕边界的次数，会话与汇总均输出。
- 分组 `raw_denominator` 为该组内至少在任一屏取得有效 `first_visible` 的不同源帧身份数；未配对身份按 `phone_only` / `desktop_only` 分列并保留在分母中，`pairable_rate = paired_count / raw_denominator`。`missing_source_frames_in_gaps`/`source_gap_count` 报告同阶段周期内相邻已见源帧之间的缺号；缺号绝不插值为零样本、不进入配对也不填零延迟。

## 时间边界、误差与符号

- 单屏首次可见时刻区间：只有 `absent` 或另一条已知源帧读数可证明目标帧此前未出现，并更新该屏的新鲜样本（已知 `first_visible`/保持/重现/乱序帧按其有效时刻与误差界记录；`absent` 以样本时刻、误差界 0 记录）。`occluded`、`unreadable` 与清单外 `unknown_frame` 不能收紧下界，也不会覆盖或推进新鲜样本。若该屏此前有可证明样本，下界为前一样本有效时刻减去其 `error_bound_ms`；否则以当前样本前推一个名义相机帧间隔作为估计下界（`phone_lower_bound_basis` / `desktop_lower_bound_basis` 标为 `previous_sample` 或 `nominal_interval_estimate`，名义间隔缺失时为 `unavailable`）。上界为当前相机时刻 + `scan_offset_ms` + `error_bound_ms`；区间必须满足下界不大于上界。`scan_offset_ms` 是对滚动快门/扫描相位的显式修正，`error_bound_ms` 是剩余模糊/相位误差界；`scan_readout_ms` 只作范围校验与记录。
- 配对差值 `difference_ms = desktop_first_ms - phone_first_ms`（有符号 D−P）：正值表示电脑比手机晚出现同一源帧；负值仍保留在值列表、分母与分位数中，并设置 `needs_review=true` 与 `review_hint`。逐对附加 `crosses_zero`（有界且 `difference_lower_ms < 0`）与 `negative_class`：`outside_uncertainty`（负差点且区间整体小于 0）、`scan_boundary_within_uncertainty`（负差点但区间包含 0，仅落在扫描/误差不确定性内的轻微边界）、`unbounded`（负差但边界不完整）或 `null`。
- 差值区间：`difference_lower_ms = D_lower - P_upper`，`difference_upper_ms = D_upper - P_lower`；`error_bound_ms` 为点估计到两端界的最大距离（保守误差界），有界时必须满足 `difference_lower_ms <= difference_upper_ms` 且 `error_bound_ms >= 0`，否则作为无效时间界拒绝。`error_bounds_complete=false` 或任一对无界时不给等级。组级 `error_ms` 为所有有界配对误差界的最大值，`timing_resolution_ms` 为相机帧间隔。

## LAT-05 评级

只在每组 `paired_count >= 40`、误差界完整且相机采样率不低于 120 FPS 时评级，选择 P50 与 P95 同时满足的最高等级（P50/P95 取排序后第 `ceil(q*n)` 个样本，与 `motion_report.py`/`perf_report.py` 一致）：

| 等级 `level` | 中文 `label` | P50 上限 | P95 上限 |
|---|---|---:|---:|
| `excellent` | 优秀 | 25 ms | 40 ms |
| `good` | 良好 | 40 ms | 60 ms |
| `acceptable` | 可接受 | 55 ms | 80 ms |
| `needs_optimization` | 需优化 | 未满足可接受等级的任一上限，`exceeded` 报告 `p50_ms` / `p95_ms` 超出项 | 同左 |

- 阈值比较始终使用未舍入的精确 P50/P95（由未舍入配对差值计算）；6 位小数舍入仅用于输出字段，因此恰好略高于上限的值不会因四舍五入被评到更高等级。
- 负差与跨零采用保守、文档化规则：只要组内存在负差点或跨零区间就不评级并给出明确原因，绝不直接报优秀。`negative_outside_uncertainty_count > 0` 给 `unexplained_negative_difference`；`negative_within_uncertainty_count > 0` 给 `negative_within_scan_uncertainty`（仅跨度在不确定性内的轻微扫描边界，仍需复核）；`positive_zero_crossing_count > 0`（正点估计但区间下界小于 0）给 `interval_crosses_zero`。上述负差/跨零值仍留在分位数和分母中，不删除样本。
- 样本不足、采集不可比或缺失指标时 `grade.status="ungraded"`、`level=null`、`label="证据不足"`，`reasons` 明确列出：`insufficient_samples`（<40 对）、`incomplete_timing_bounds`、`camera_timing_unknown`、`camera_rate_below_120fps`、`unexplained_negative_difference`、`negative_within_scan_uncertainty`、`interval_crosses_zero`。不同组、不同会话、不同阶段的分位数绝不合并；`summary` 只汇总计数与可配对率，不输出合并 P50/P95。LAT-05 为待校准工程目标，分级不等于 #6/#7 验收。

## 输出 schema · `touchweave.dual_screen.report.v1`

- 顶层：`schema`、`evidence`、`camera_evidence_declared`、`synthetic`、`thresholds_applied=true`、`threshold_basis`、`min_paired_samples_per_group=40`、`denominator_basis`、`error_bound_basis`、`source`（帧条常量、阶段表、`known_frames` 元数据）、`camera`、`summary`、`sessions`、`notes`。
- `summary`：会话/分组数量、已评级/未评级组数、`raw_observation_count`、`raw_reading_count`、`raw_denominator`、`paired_count`、`unpaired_count`、`pairable_rate`、负差计数（`negative_difference_count`/`negative_outside_uncertainty_count`/`negative_within_uncertainty_count`）、`zero_crossing_count` 与 `review_required`、相机重复帧/跳过读数、采集缺口、输入行倒序、回绕次数、身份不一致帧数、缺号计数、`dispositions` 合计。`raw_observation_count` 含相机重复行；`raw_reading_count=2*raw_observation_count`。
- `sessions[]`：会话范围、首末相机帧、`capture_gap_frames`/`capture_gap_runs`、`input_rows_reordered`、`camera_duplicate_frames`/`camera_duplicate_readings_skipped`、`wrap_transitions`、`identity_mismatch_frames`/`identity_mismatch_details`、每屏 `dispositions`、`pairing_groups[]`。
- `pairing_groups[]`：`direction`、`event_edge`、`phase`/`phase_label`、`raw_denominator`/`raw_denominator_basis`、`paired_count`、`unpaired_count`、`pairable_rate`、`unpaired_by_reason`、`source_seq_min/max`、`missing_source_frames_in_gaps`/`source_gap_count`、`stats_ms`（min/P50/P95/max）、`error_ms`、`error_bounds_complete`、`timing_resolution_ms`、`negative_difference_count`、`negative_outside_uncertainty_count`、`negative_within_uncertainty_count`、`zero_crossing_count`、`positive_zero_crossing_count`、`review_required`、`grade`、逐对 `pairs[]`（源序号、两屏首见相机帧与有效时刻、有符号差、上下界、误差、界依据、`bounded`、`crosses_zero`、`negative_class`、`needs_review`、`review_hint`）与 `unpaired_frames[]`。
- `notes`：离线范围、缺号不填零、有符号 D−P、不跨组合并分位数、LAT-05 仅拟定目标、`#41` 实拍/硬件未验证/外部相机来源需外部核验等边界说明。
- 排序确定：会话按 `(run_id, session_generation, device_id)`，分组按 `(direction, event_edge, 阶段顺序)`，配对/未配对按 `source_seq` 升序；浮点输出保留 6 位小数，零统一为 `0.0`；相同输入重复分析得到相同报告且不修改输入。

## 合成夹具与测试

- 夹具 `desktop/tests/fixtures/dual-screen-synthetic.json`：`evidence="simulated"`，固定采样率 240 FPS（4.167 ms/格），三个会话：
  - 会话 1（手机 A，`run_id=1/session_generation=1`）：48 个 60 Hz 源帧（阶段 `static`），电脑滞后 4 个相机帧；含源帧 18 两屏缺失（缺号 1，不填零）、15 手机遮挡后乱序、20 电脑遮挡、25 手机无法辨识、未知帧 9999、重复旧帧 33、相机重复行、采集缺口 1 帧、输入行倒序；47 个身份中 44 对可配（`pairable_rate=44/47≈0.936`），P50/P95/max 均约 16.67 ms。按遮挡不收紧下界规则，遮挡/无法辨识空档使 `error_ms=20.833333`，其中 1 对区间跨零（`zero_crossing_count=1`），因此该组保守地 `ungraded / 证据不足`，原因 `interval_crosses_zero`（此前依赖遮挡覆盖 `last_sample` 的约 ±4.17 ms 误差和 `excellent` 判定已纠正）。
  - 会话 2（`run_id=2/session_generation=2`）：帧号 131070、131071、0..5 跨回绕，8 对均约 16.67 ms（`source_seq` 131070..131077），两屏各 1 次回绕，无乱序误判；因 8<40 明确 `ungraded / 证据不足`。
  - 会话 3（设备 B，`run_id=3/session_generation=3`）：手机反向滞后 4 个相机帧，4 对均为 -16.67 ms，保留负差并全部标记 `needs_review`、`negative_class=outside_uncertainty`；因 4<40 且存在未解释负差，`ungraded`，原因 `insufficient_samples`、`unexplained_negative_difference`；与其它会话/设备不混配。
- 汇总：原始分母 59、可配 56（`pairable_rate≈0.949`）、未配对 3、负差 4（全部不确定性外）、跨零 5、缺号 1、相机重复 1 行（跳过 2 读数）、采集缺口 1、输入行倒序 1、回绕 2、身份不一致 0；已评级 0 组、未评级 3 组。夹具数据只用于回归。

### 命令与结果

```text
python -I -m unittest discover -s desktop/tests -p "test_dual_screen_latency.py"
Ran 30 tests in 0.8s
OK

python -I -m unittest discover -s desktop/tests -p "test_*.py"
Ran 111 tests in 3.5s
OK

python -I desktop/dual_screen_latency.py desktop/tests/fixtures/dual-screen-synthetic.json --format markdown
（输出含 raw_denominator: 59、paired_count: 56、pairable_rate: 0.949153、
grade: ungraded none (证据不足) 及 interval_crosses_zero / unexplained_negative_difference 原因）
```

### 覆盖场景

| 场景 | 测试证据 | 结果 |
|---|---|---|
| T60 基本时差 | 240 FPS 固定采样，4 格差 48 对 → 16.666667 ms，误差 4.166667 ms | 通过 |
| 可信逐帧时间戳 | `per_frame` 严格递增 `t_ms`，差值/分辨率按时间戳计算 | 通过 |
| 有效时间单调 | `per_frame`/`fixed_rate` + `scan_offset_ms` 令有效时间倒退时明确拒绝，保证区间有序与非负误差 | 通过 |
| 扫描相位/误差界 | `scan_offset_ms` 修正、`error_bound_ms` 扩界、区间上下界与组误差可复核；`scan_readout_ms` 越界拒绝 | 通过 |
| 遮挡下界 | `occluded`/`unreadable`/`unknown_frame` 不收紧下界；`absent` 与不同已知源帧可收紧；逐帧遮挡覆盖不再缩小误差界 | 通过 |
| 重复/重现/乱序 | `repeat_hold`、`repeat_reappearance`、`out_of_order` 分列；首见只计一次，不重复配对 | 通过 |
| 开关界与回绕 | 帧号 131071→0 正确解回绕、跨回绕可配、第二屏跨回绕后起始对齐、回绕与乱序不混淆 | 通过 |
| 边界隔离 | 运行/会话代次/设备/方向/变色边沿切换不跨组配对；重复会话范围拒绝 | 通过 |
| 缺帧与失败分类 | `absent`/`occluded`/`unreadable`/`unknown_frame`/`capture_gap`/缺号计数；`phone_only`/`desktop_only` 留在分母；缺号不填零 | 通过 |
| 负差、跨零与复核 | 负值保留在分位数/分母；不确定性外负差、不确定性内轻微扫描边界、正点估计跨零分别显式分类且不评级；正常成功样本仍可评级 | 通过 |
| 评级与样本不足 | 40 对门槛（39 对未评级）、未舍入精确阈值判定（舍入仅输出）、LAT-05 三档同时满足的最高等级、需优化超出项、低帧率/界不完整未评级且理由明确 | 通过 |
| 严格校验与确定性 | 错误 schema/字段/类型/枚举/单位/时基/时间倒退/重复相机帧/冲突方向/越界均拒绝；重复分析同输出且不改输入 | 通过 |
| CLI 与 motion 复用 | JSON/Markdown/`--out`、退出码 0/2、UTF-8 输出；17 位帧条与 6 阶段常量与 `motion.html` 一致 | 通过 |

### 未测项与边界

1. 未连接真实相机、手机或操作交互桌面；未取得 240/120 FPS 外部相机实拍、滚动快门标定、曝光/模糊样本或真人同框录像。#41 的真人实拍/硬件验证未进行，也不被本工具结果替代。
2. 未验证物理两屏显示时刻在同一时基上的独立可比性、相机时钟漂移；`evidence="external_camera"` 仅表示输入声明，来源需外部核验。
3. 未实现也不涉及按键 K、手机 P 的输入时延（T61/PERF-06 其余观测量）、PERF-03/07/08 呈现与编码、T58/T59 清晰度与帧稳定性或 30 分钟长测；双屏评级不能据此宣称 #6/#7 或系统达标。
4. `known_frames` 未提供时只按 17 位回绕/会话边界识别异常，无法凭空判断源清单之外的未知帧；缺号统计限于同阶段周期内已见源帧相邻区间，不能推断未观测区间或未生成帧。
5. 评级阈值是规格中的 LAT-05 待校准目标；误差界采用前一新鲜相机样本/名义间隔的保守区间，不构成对所有相机系统误差的完整误差棒。
