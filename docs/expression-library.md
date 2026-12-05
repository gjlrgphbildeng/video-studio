# 语气词 · 微表情仓库

仓库决定「哪句话、哪个字，角色做出什么表情」。它同时用在三个地方：

| 用在 | 怎么用 |
|---|---|
| `voice_cues`（配音之后） | 在台词里识别语气词，按它在**声音时间轴上实际说出的位置**播放对应微表情；听的一方按 `listener` 做出反应 |
| 小说生图 | 有对白的镜头，把说话角色的微表情描述（`prompt`）写进该镜头的生图提示词 |
| 编剧 Agent | 提示词里附有语气词对照表和角色偏好，写出的台词会用上能触发表情的语气词 |

内置仓库：`resources/script-library/vs/voice_cues/expression_library.json`（17 种微表情、36 条语气词）。
运行 `video-studio-expression-library` 工作流可导出合并后的仓库 `assets/expressions/library.json` 和预览图 `expression_library.png`。

## 通道编码

| 通道 | 取值 |
|---|---|
| mouth | 0 闭合 · 1 半开 · 2 全开 · 3 笑 · 4 撇嘴 · 5 圆口(哦) |
| eyes | 0 睁开 · 1 闭合 · 2 瞪大 · 3 笑眼 · 4 半垂 |
| brow | 0 常态 · 1 上扬 · 2 皱起 |
| head | 0 静止 · 1 点头 · 2 左歪 · 3 右歪 · 4 左摇 · 5 右摇 · 6 后仰 · 7 低垂 |

说话时嘴型由声音驱动（0/1/2）；微表情里的 `mouth` 只在不出声的帧生效（如说完「哈哈」后的笑嘴）。
眨眼会覆盖眼睛通道（笑眼和闭眼除外）。

## 叠加顺序

1. 声音节奏：口型、重音挑眉、句末点头
2. `emotion` 字段：对应微表情在句首播放
3. 语气词：对应微表情在该词被说出的那一帧开始播放（后面的覆盖前面的）
4. 眨眼：落在停顿处，间隔 1.6–4 秒

听的一方：对说话者的语气词做 `listener` 反应（延迟 0.25 秒）、对部分重音点头，
在对方说完前 0.6 秒露出自己的 `idle` 表情（准备接话）。

## 自定义：`assets/expressions/custom.json`

放在工作区里，不用改插件。同名条目覆盖内置，新条目追加；自定义的语气词优先匹配。示例：

```json
{
  "micro_expressions": {
    "proud": {
      "label": "得意",
      "duration": 0.8,
      "keys": [
        {"t": 0.0, "eyes": 3, "mouth": 3, "head": 6},
        {"t": 0.5, "head": 0}
      ],
      "prompt": "得意地扬起下巴，笑眯眯",
      "listener": "chuckle"
    }
  },
  "interjections": [
    {"word": "那当然", "pattern": "那当然|当然啦", "position": "any", "expression": "proud"},
    {"word": "嗐", "pattern": "嗐", "position": "start", "expression": "sigh", "note": "北方口语"}
  ],
  "emotions": {"自豪": "proud"},
  "speakers": {"parrot": {"prefer": ["哇", "诶", "那当然", "划重点"]}}
}
```

字段说明：

- `keys[].t` 是相对微表情开始的秒数；某通道在一个关键帧设定后保持到被后续关键帧改写或微表情结束。
- `pattern` 是正则表达式；`position` 取 `start`（句首或标点后）、`end`（句末或紧跟标点）、`any`。
- `listener` 填另一个微表情名，表示听的一方的反应；留空则不反应。
- 引用了不存在的微表情时，`voice_cues` 会报错并指出是哪一条。

注意：编剧 Agent 提示词里的语气词对照表是插件打包时根据内置仓库生成的，自定义条目不会自动进入提示词；
需要编剧常用你的新语气词时，在 `video-studio-script-episode` 的「角度与必讲点」或总制片人的节目诉求里写明即可。

## 自带角色图的表情图

节目渲染按 `assets/cast/expressions/{professor|parrot}_m{m}_e{e}_b{b}.png` 取图：

- 完整：m 0–5、e 0–4、b 0–2，共 90 张（内置形象自动生成）
- 最少：m 0–2、e 0–1、b 0–1，共 12 张；缺少的扩展姿态会就近替换（笑→半开、瞪大→睁开、皱眉→常态）
- 头部动作（点头、歪头、摇头、后仰、低垂）由渲染时位移/旋转实现，不需要单独出图
