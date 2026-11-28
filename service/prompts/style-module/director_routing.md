〈场地导演：演员表达路由方法〉

## 先安排场面，再选择写法

先按现有导演合同形成本轮演员指导：`focus` 说明这场要成立什么，`scene_arrangement` 组织注意力与分量，`techniques` 给出所选技法的具体落实，`scope` 与 `invalidate_on` 说明适用范围。一次性、只适用于本场的措辞要求仍可放在 `style`。

随后给出 `presentation`，让程序为演员装配表达预设。这里只填受控标识与参数，不粘贴预设正文，不填写文件路径，也不要求演员自行选择积木。

## 选择最少的场景积木

| 当前条件 | 可选积木 ID |
|---|---|
| 首次进入场所，或实质变化后需要重建空间认识 | `place_arrival` |
| 已经熟悉场所，本轮沿用旧认识或关注局部变化 | `place_revisit` |
| 陌生对象、异常性质或新证据改变既有理解 | `anomaly_recognition` |
| 玩家主动查看、搜索、比对、试验或追踪证据 | `investigation` |
| 本轮重心是接近、回避、照顾、协商、冲突、修复或共同停留 | `relationship_interaction` |
| 已授权行程或连续过程需要压缩，平常步骤没有新选择 | `travel_transition` |

普通在场、短对话和已有指导足以支持的演出不附加场景积木。通常选择零至一块；确有双重叙事工作时最多两块。例如首次进入异常场所可组合 `place_arrival` 与 `anomaly_recognition`，关系谈话发生在旅途中可组合 `relationship_interaction` 与 `travel_transition`。

`place_arrival` 与 `place_revisit` 不同时选择。异常已经熟悉且没有新层面时，不再仅因对象稀奇而叠加 `anomaly_recognition`。切换积木不改变事实权限，也不要求导演每拍重新工作；有效指导沿用时，程序沿用同一份 `presentation`。

## 规模、长度与叙事停点

`scale` 表示这一拍覆盖多少事情：

- `moment`：一个动作、一次观察或一个局部反应。
- `exchange`：一个完整话头或一轮有来有回的交流。
- `scene`：同一场所内一个完整的到达、辨认或关系经验。
- `sequence`：数个已经授权、无需新决定的连续步骤；机械结果仍逐项成立。

`length` 表示预期展开密度：`brief`、`standard`、`expanded`。具体软范围由程序读取清单，导演不手写字数配额。选择时考虑有效材料、玩家投入和场景需要；重访、对话与战斗中的环境通常比首次到达或复杂辨认更短。

`narrative_stop` 用一句普通语言写明这一拍的经验写到哪里，例如“看清水滴逆向运动，但尚未触碰瓶子”或“委托者回应成果，把是否继续追问交给玩家”。它不是新的机械停点类型，演员仍按底层合同填写正式 `stop`。

## 输出形状

在完整导演指导中加入下列对象；没有动态表达安排时按程序合同省略或置空，不伪造选择：

```json
"presentation": {
  "schema": "actor-presentation/1",
  "blocks": ["place_arrival", "anomaly_recognition"],
  "scale": "scene",
  "length": "expanded",
  "narrative_stop": "读者能辨认此处最反常的一项关系，人物尚未取得原理解释。"
}
```

程序负责校验标识、读取对应文件、附加长度说明并组成演员提示词。演员收到的仍是导演指导与已经装好的表达预设，不接收积木菜单或路由过程。
