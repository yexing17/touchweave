# 分享包样例 · 规格用例

这些 JSON 片段用于[分享格式 v1](../specs/sharing.md)的样例和自动化测试，`TouchWeave.exe` 可导入解析。所有位置均为示意值，实际启用前须在接收设备上确认；旧 `SpeedKeys.exe` 不支持此格式。

## 1. 完整方案 · 横屏阅读器翻页

假设阅读器有两个固定翻页热区。只需要两个 `contact` 实例，既不需要方向组，也不需要固定的八个角色。目标是通过新增这份数据适配应用，无需改动引擎。

```json
{
  "format": "touchweave", "schema": 1, "kind": "profile",
  "id": "reader-basic", "revision": 1, "name": "横屏阅读器",
  "modules": [
    {"id":"previous","type":"contact@1","label":"上一页","enabled":true,"params":{}},
    {"id":"next","type":"contact@1","label":"下一页","enabled":true,"params":{}}
  ],
  "bindings": {"previous.press":"keyboard:Left","next.press":"keyboard:Right"},
  "frame": {"orientation":"landscape","aspect":1.777778},
  "targets": {"previous.point":[0.1,0.5],"next.point":[0.9,0.5]}
}
```

## 2. 仅按键 · 用鼠标侧键翻页

叠加到阅读器方案时只替换两枚输入，保持左右触摸位置。没有鼠标侧键的用户可以先在预览里改绑为字母键。

```json
{
  "format":"touchweave", "schema":1, "kind":"bindings",
  "id":"reader-mouse", "revision":1, "name":"侧键翻页",
  "requires":{"previous":"contact@1","next":"contact@1"},
  "bindings":{"previous.press":"mouse:X1","next.press":"mouse:X2"}
}
```

## 3. 仅布局 · 翻页按钮移到底部

保持参考比例，改两个目标位置。若已经应用上面的侧键绑定，导入布局后应继续使用侧键，两个位置须重新确认。

```json
{
  "format":"touchweave", "schema":1, "kind":"layout",
  "id":"reader-bottom", "revision":1, "name":"底部翻页",
  "requires":{"previous":"contact@1","next":"contact@1"},
  "frame":{"orientation":"landscape","aspect":1.777778},
  "targets":{"previous.point":[0.3,0.9],"next.point":[0.7,0.9]}
}
```

## 4. 单个模块 · 两个目标之间手动横滑

把这个通用模块导入任何方案时先创建停用副本。选取两个键、一个修饰键和两个位置即可使用。不带作者的手机坐标。以下完整方案展示了同一个行为如何应用到左右转向。

```json
{
  "format":"touchweave", "schema":1, "kind":"module",
  "id":"paired-switch", "revision":1, "name":"两点横滑",
  "modules":[
    {"id":"pair","type":"axisPair@1","label":"双向切换","enabled":false,"params":{"mode":"modified"}}
  ]
}
```

## 5. 完整方案 · 首个游戏预设

[经典键位说明](qqspeed.md)。六个实例合计使用八枚物理输入、六个目标和最多五个并发触点。W 只记录状态。若想让它发送独立长按，应更换模块类型、明确添加 `hold.point` 并重新校准。

```json
{
  "format":"touchweave", "schema":1, "kind":"profile",
  "id":"qqspeed-classic", "revision":1, "name":"经典 QWE",
  "modules":[
    {"id":"steer","type":"axisPair@1","label":"转向","enabled":true,"params":{"mode":"modified"}},
    {"id":"drift","type":"contact@1","label":"漂移","enabled":true,"params":{}},
    {"id":"nitro","type":"contact@1","label":"氮气","enabled":true,"params":{}},
    {"id":"boost","type":"contact@1","label":"小喷","enabled":true,"params":{}},
    {"id":"brake","type":"contact@1","label":"刹车","enabled":true,"params":{}},
    {"id":"hold","type":"state@1","label":"持续按住","enabled":true,"params":{}}
  ],
  "bindings":{
    "steer.first":"keyboard:Left","steer.second":"keyboard:Right","steer.modifier":"keyboard:Space",
    "drift.press":"keyboard:Q","nitro.press":"keyboard:E","boost.press":"keyboard:Up",
    "brake.press":"keyboard:Down","hold.press":"keyboard:W"
  },
  "frame":{"orientation":"landscape","aspect":2.222222},
  "targets":{
    "steer.first":[0.09,0.82],"steer.second":[0.21,0.82],"drift.point":[0.89,0.8],
    "nitro.point":[0.72,0.5],"boost.point":[0.8,0.65],"brake.point":[0.32,0.82]
  }
}
```

## 对照检查

- 对阅读器先换键再换位置，或先换位置再换键，确认后的结果应一致。手动撤销最后一步只还原对应层。
- 把阅读器布局误导入经典 QWE，预览须列出找不到的 `previous`、`next`，不允许按数组顺序猜测对应关系。
- 在空白方案添加单模块后，不填写按键与目标不能运行。填完并启用后，独立模块可以单独控制两个目标。
- 修改或删除任一方案后，另一方案的模块、按键和校准记录应保持原样。
