# Video Studio · DeterminFlow 插件

按一个视频制作公司的分工组织 AI 工作流：**总制片人** 统筹，下设 **小说（剧本）组**、**视频生产组**、**市场运营组**。
两条产品线：

| 产品线 | 一键入口 | 产物 |
|---|---|---|
| **小说转长视频** | `video-studio-producer-novel` | 解说/有声漫画风格长视频（每镜一图 + 运镜 + 配音 + 硬字幕），`.srt`、章节时间轴、各平台发布物料、验收意见 |
| **老教授和鹦鹉** | `video-studio-producer-series` | 双角色知识节目（声音驱动的口型与微表情、黑板关键词卡、片头片尾），每期发布物料、验收意见 |

```text
总制片人   立项/策划 → [立项审批] → 调度三组 → 验收 → [终审]
  ├─ 剧本组    视觉圣经 · 单章改编分镜 · 单期研究-编剧-核查
  ├─ 生产组    角色定妆 · 配音 → 声音驱动表情 → 生图 → 动态镜头(可选) → 渲染 · 长视频合成
  └─ 运营组    分平台标题简介标签 · 竖屏切条 · 封面 · 排期表 · 数据复盘
```

12 个工作流的分工、指挥链（总制片人如何给各组下达要求、如何验收和返工）和执行方案见
**[docs/organization.md](docs/organization.md)**。所有媒体步骤都可续跑，失败后重试只补缺。

## 声音驱动表情

配音之后的 `voice_cues` 节点按视频帧率读取每句音频的音量包络，把声音的节奏变成表演：

- **节目线**：口型（嘴/喙三档开合）跟随音节；眨眼落在停顿处；重音与问句末尾挑眉（鹦鹉是冠羽竖起）；
  陈述句末点头；不说话的一方也会眨眼，并对重音点头回应。
- **小说线**：每个镜头的语速、能量、重音密度和问句/感叹句被写成「表情与情绪」提示，追加到该镜头的生图提示词里
  （例如语速快且有感叹 → 表情张力强、眉眼紧绷）；重音时刻在渲染时让镜头轻推一下，画面跟着语气走。

**语气词·微表情仓库**：17 种微表情（惊讶、恍然、思考、疑惑、好奇、叹气、大笑、轻笑、狡黠、不以为然、懊恼、
赞叹、犹豫、认同、温和、强调、俏皮），每种是眉/眼/嘴/头四通道的关键帧序列；36 条语气词与标点
（哇、嗯……、哦～、唉、哈哈、呵呵、划重点、吧、呢、嘛、？！、…… 等）映射到微表情，并规定听的一方如何反应。
台词里出现语气词时，对应微表情在**该词被说出的那一帧**开始播放。在工作区放 `assets/expressions/custom.json`
即可增改条目，不用改插件，详见 [docs/expression-library.md](docs/expression-library.md)。

表情图：内置形象自动生成每个角色 90 张（嘴 6 × 眼 5 × 眉 3）；用自己的形象时至少提供
`assets/cast/expressions/{professor|parrot}_m{0-2}_e{0-1}_b{0-1}.png` 12 张，扩展姿态会就近替换；
完全没有表情图时回退为跳动动画。Edge 语音语调较平，微表情主要由音节节奏、停顿和标点驱动；换用表现力更强的配音服务后，
重音检测会更明显。

## 安装

1. 系统需要 **ffmpeg**（含 ffprobe），并能找到中文字体（Windows/macOS 自带即可；Linux 装 Noto CJK）。
2. 把本目录放进一个 Git 仓库（自己的 GitHub 仓库，或本地 `git init && git add . && git commit`）。
3. DeterminFlow → 插件页面 → 手动安装：填 Plugin ID `video-studio`、Git URL、ref，
   若放在多插件仓库中再填 subdirectory。确认第三方风险后重启主进程。
4. 依赖 `Pillow`、`edge-tts` 会按 `requirements.txt` 安装到 DeterminFlow 的 Python 环境。

## 纠错规则

所有部门 Agent 都带同一套「纠错与剧情红线」：笔误、统计、格式、违反已批准 brief/视觉圣经/分镜的硬性错误可以直接改，
改完写进输出的 `fix_notes`；原著的事件、因果、人物关系和台词语义不得擅自改，只能以「建议：」提出。
验收材料会汇总成「自动修正记录（事后报备）」，总制片人验收时会检查其中有没有越界的修改。

## 配置（插件设置页）

先打开 **`VS_MOCK`** 跑通一遍：不调用任何外部接口，图片为占位画面，配音为静音。确认流程无误再关掉。

| 设置 | 说明 |
|---|---|
| `IMAGE_PROVIDER` | `openai`（默认）或 `seedream`（BytePlus ModelArk，按张计费，支持最多 10 张参考图） |
| `IMAGE_USE_PORTRAITS` | 默认开：生成镜头时把出场角色的定妆图 `meta/portraits/NN_角色名.png` 作为参考图，保持人物一致 |
| `IMAGE_PROP_TEXT` / `IMAGE_TEXT_RETRIES` | 画面文字：`exact`（默认）把分镜里用「」写出的文字逐字画进画面，出图后用本地 OCR（`rapidocr_onnxruntime`）核对，不对就重画，最多 `IMAGE_TEXT_RETRIES` 次，仍不对就停下等人确认；`blur` 让所有字迹模糊 |
| `IMAGE_API_BASE` / `IMAGE_API_KEY` / `IMAGE_MODEL` / `IMAGE_SIZE` | OpenAI 兼容图片接口（`POST {base}/images/generations`）。小说线必需；节目线可不用 |
| `TTS_PROVIDER` | `edge`（默认，免费，需联网）或 `openai`（任意 OpenAI 兼容 `/audio/speech`） |
| `VIDEO_WIDTH` / `VIDEO_HEIGHT` / `VIDEO_FPS` | 默认 1920×1080@25；竖屏改 1080×1920 |
| `VIDEO_PROVIDER` 与 `VIDEO_*` | 可选：把分镜中标记为动态的关键镜头送去视频接口，见下文 |
| `FONT_FILE` / `FFMPEG_BIN` / `BGM_FILE` | 字体、ffmpeg 路径、长视频背景音乐（请用有授权的音乐） |

### 对接视频生成接口（可选）

各家接口字段不同，插件用一个通用的「提交 → 轮询 → 下载」适配器，靠设置描述接口：

- `VIDEO_SUBMIT_URL`：提交地址；`VIDEO_REQUEST_TEMPLATE`：请求体模板，可用
  `{{model}} {{prompt}} {{image_data_url}} {{image_b64}} {{duration}} {{width}} {{height}}`
- `VIDEO_ID_PATH`：响应中任务 ID 的路径（如 `data.task_id`）
- `VIDEO_STATUS_URL`：查询地址，含 `{task_id}`；`VIDEO_STATUS_PATH` / `VIDEO_DONE_VALUES` / `VIDEO_FAIL_VALUES`
- `VIDEO_RESULT_PATH`：成片地址路径（如 `data.videos.0.url`）

请按所用平台的官方文档填写这些字段，先用 `max_motion = 1` 试一章。任务 ID 在轮询前写入
`video/{章}/clips/state.json`，节点重试只会继续查询，不会重复提交扣费；失败或超时的镜头自动回退为静帧运镜。

## 使用

### 小说转长视频

1. 把小说放到工作区 `source/novel.txt`（自动按「第X章 / 第X回 / Chapter N」切分）；也可以在 `bishu-novel`
   的书籍工作区运行，自动读取 `story/*/chapter.md`。
2. 运行 `video-studio-producer-novel`，写下项目诉求、平台偏好、预算与周期。
3. 依次确认：**立项审批**（`plan/brief.json`：做哪几章、改编力度、画风、动态镜头预算、平台、KPI）→
   **画风与定妆审核**（`meta/visual_bible.json`、`meta/portraits/`）→ **逐章分镜审核** → **终审**。
   想少停几次，用执行方案「立项后全自动」。
4. 产物：`output/novel_long.mp4`（`.srt`、`.chapters.txt`）、`output/publish/`（发布文案、切条、封面、排期表）、
   `output/producer_review.md`（验收意见与返工分派）。

### 老教授和鹦鹉

1. 运行 `video-studio-producer-series`，写节目定位、本批期数、受众、平台，以及已做过的选题。
2. 依次确认：**选题审批**（`plan/series.json`）→ 首次运行时的**角色形象审核**（默认零成本内置卡通形象，
   也可以把自己的 `professor.png` / `parrot.png` / `bg.png` 放进 `assets/cast/`）→ **逐期对白审核** → **终审**。
3. 产物：`episodes/{期号}/episode.mp4`（`.srt`、`cover.png`）、`episodes/{期号}/publish/`、`output/producer_review.md`。
   涉及最新数据的选题，请在 `video-studio-script-episode` 的「参考资料」里粘贴可靠来源后单独重跑该期。

### 发布之后

把各平台数据粘贴给 `video-studio-ops-review`，生成 `ops/review.md`；下一次立项/策划时总制片人会自动参考它。

### 返工

按 `output/producer_review.md` 里写明的部门工作流单独重跑：例如 `video-studio-script-chapter`（第 3 章重写分镜）、
`video-studio-prod-chapter`（重做画面，可选「只重新渲染」）、`video-studio-ops-kit`（重做物料）。

## 工作区结构

```text
source/novel.txt, source/chapters/NNNN.md
meta/visual_bible.json, meta/portraits/
video/NNNN/{script.json, audio/(含 cues.json), images/, clips/, render/, episode.mp4, episode.srt}
output/novel_long.{mp4,srt,chapters.txt}
assets/cast/{cast.json, professor.png, parrot.png, bg.png, expressions/, art_source.json}
plan/{brief.json | series.json, notes_script.md, notes_production.md, notes_ops.md, episodes/eNNN.json}
output/publish/ 与 episodes/eNNN/publish/{publish_kit.md, publish_kit.json, publish_calendar.csv, clips/, covers/}
ops/review.md                     # 数据复盘
cache/producer/report.md, output/producer_review.md   # 验收
episodes/eNNN/{facts.json, draft.json, script.json, audio/, episode.mp4, episode.srt, cover.png, publish/}
```

## 费用与时长参考

- 小说线：每个镜头 1 张图，一章通常 12–40 张；配音按字数（Edge 免费）。动态镜头最贵，默认关闭。
- 渲染在本机完成；1080p 下每分钟成片约需 0.5–2 分钟 CPU 时间，视机器而定。

## 开发与测试

```bash
python -m pytest -q tests          # 结构校验 + 两条流水线的离线端到端测试（需要 ffmpeg）
```

有 Core 源码时再运行官方校验器：

```bash
python /path/to/determinflow/src/core/defaults/skills/workflow-guide/scripts/validate_definition.py resources/workflows
```

## 已知限制

- DeterminFlow 1.1.x 的子流程只接收父流程 `sub_workflow_params` 里列出的变量，子流程自己的默认值不会生效；因此总制片人调用各部门时显式列出部门的全部变量（未指定的用 `use_default`），立项要求文件才能传到各组。
- DeterminFlow 1.1.x 只为顶层任务冻结 Script Library 的运行身份，子流程里的脚本库节点会报「运行身份守卫无效」。因此 0.1.2 起所有脚本节点改为工作流本地脚本（`resources/workflows/*/script/`，总制片人工作流同时携带各部门子流程用到的脚本），`resources/script-library/vs/` 仍是唯一源码，修改后用测试校验各副本一致。
- 桌面版内置运行时不含 Pillow、edge-tts：生图、渲染、配音脚本会自动转交外部 Python（设置 `MEDIA_PYTHON`，默认 `py`），请先 `py -m pip install Pillow edge-tts`。
- 安装时不要在高级选项里修改插件资源前缀（制片工作流按 `video-studio-` 前缀调用部门工作流）。
- 未在真实 DeterminFlow 实例中安装运行过；结构按 Core 文档与 `bishu-novel` 对齐，并有自带的结构测试。首次安装请用 `VS_MOCK` 验证。
- 真实的图片/配音/视频接口未在开发环境联调（开发环境无外网），接口调用按 OpenAI 兼容规范与 edge-tts 公开用法编写。
- 小说画面一致性依赖固定外观提示词，不同图片模型效果差异较大；需要强一致时可换用支持参考图的模型并扩展 `image_gen`。
- 改编受版权保护的小说并公开发布前，请确认你拥有相应授权。

## License

AGPL-3.0-only（与 DeterminFlow 及 bishu-novel 一致）。
