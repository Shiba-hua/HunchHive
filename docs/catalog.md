# HunchHive 离线猜想目录

在装有 Matplotlib 的项目环境用 Python 3.11 或更高版本运行下例。它把三篇[历史研究重构](../examples/history/)放入同一辑。三篇文章都用于演示交付形式，不能计为自主发现。

```python
import json
from pathlib import Path
from hunchhive.catalog import render_catalog

source = Path("examples/history")
cards = [
    json.loads((source / f"{name}.json").read_text(encoding="utf-8"))
    for name in ("resnet", "lora", "dyt")
]
index = render_catalog(cards, Path("reading-copy"), title="HunchHive")
print(index)
```

打开 `reading-copy/index.html` 即可阅读。移动或分发时保留整个目录，包括 `assets/`、章节页和每篇的 HTML。重新导出请指定新目录或空目录。可传入 `timestamp` 字符串标注导出时间，留空时不生成时间记录。空列表也能导出。

## 阅读

- 各章按首次出现的次序排列，章内保留输入顺序。上一项和下一项按此顺序跨章翻页。罗马数字表示章内顺位，稳定编号用于直达，例如 `HH-001.html`。只有一章时，封面右侧也会列出所有条目。
- 全文搜索支持中文、编号和用空格隔开的多个关键词。匹配时忽略大小写，按所有关键词同时出现筛选。按 Enter 打开首项，按 Esc 关闭搜索。
- 桌面使用左侧目录，窄屏点底部的「条目详情」。证据默认收起，可逐项或全部展开。后续问题的导语常显，问题标题可逐项展开。点击上标可查看出处，再转到参考文献。文献旁的回箭头能返回具体引文。点击放大按钮可翻看同篇图表，包括收起的证据中的图。按 Esc 退出。
- 页面、搜索索引、图表、样式和脚本均保存在本地。正文使用系统字体，含公式的目录另带数学字体。点击带 ↗ 的文献或数据链接才需要访问外站。禁用脚本时仍可按章节阅读、展开各项和使用普通链接。搜索、图组放大及批量展开依赖脚本。
- 分发前检查全部正文、图表和链接是否允许分享。搜索索引含整辑文字，折叠状态不会隐藏来源信息。资源核算留在工作台。

## 卡片字段

共享委托的正式候选在摘要前保留两项判断。`significance` 说明假如成立会改变什么。`confidence.support` 说明目前有多大把握和依据，`confidence.uncertainty` 说明什么仍不能排除。二者使用面向读者的中文正文，写入送审版本。只有逐项审计明确通过了 `checks.confidence` 才能提名。评审回执、私信和未经审核的数值不会自动复制到文章。历史重构与旧版卡片保持兼容。

`validate_card(card)` 校验一篇，成功返回 `None`，失败抛出 `ValueError`。`render_catalog(cards, dest, *, title="HunchHive", timestamp="")` 还会在写入前检查编号重复。输入为纯文本。行内公式用 `\(...\)`，独立公式用 `\[...\]`，写入 JSON 时将反斜杠转义为 `\\`。HTML 标签作为文字显示。正文、图注和来源说明中的 `[1]`、`[2]` 对应该篇参考文献列表，从 1 起算。链接必须是无登录信息的绝对 HTTPS 地址。校验不联网，也不能判断文献是否支持主张。

| 必填键 | 内容 |
| --- | --- |
| `id` | `HH-` 加 3 至 32 位半角数字 |
| `chapter`、`title` | 章节名和目录标题 |
| `kind` | `conjecture` 或 `invention` |
| `status` | `historical` 历史研究重构、`candidate` 候选、`endorsed` 已认可、`finding` 发现 |
| `significance`、`summary` | 若成立有何意义，及非空的摘要段落数组 |
| `evidence` | 对象数组，每项有 `title` 和非空段落数组 `body` |
| `limitations`、`followups` | 局限段落数组，以及由 `question` 与 `body` 两个字符串组成的问题数组 |
| `references`、`data` | 文献逐条填写 `text`、`url`。数据来源逐条填写 `title`、`body`、`url` |
| `disclosure`、`figures` | 披露文字与图表数组 |

缺少材料时，摘要以外的顶层数组可以为空，披露可以留空。空栏目不会产生占位内容。请只填已定义的键。

### 可选栏目与证据出处

`article_title` 可单独设置正文标题。未提供时沿用 `title`。其余可选栏目均支持单个字符串、非空段落数组或含非空段落数组 `body` 的对象。对象还可指定 `title`、`provenance`。

| 位置 | 可选键 |
| --- | --- |
| 意义之前 | `prologue` 默认无标题，`outcome` 单列进展 |
| 支持证据之后 | `experiment` 描述实验支持，`experimental_claim` 交代实验具体支持的子主张 |
| 正文末尾 | `appendix` 容纳附录文字和附图、附表 |

每项 `evidence` 也可在 `title`、`body` 旁提供 `provenance` 对象。按实际情况填写 `data`、`inputs`、`method`、`outputs` 中的任意几项，值为字符串或非空段落数组。省略的项不显示。文献、资料链接仍统一登记在顶层的 `references` 和 `data`。

### 图表

每幅图填写 `title`、`caption`、`placement` 和 `type`。位置可选 `summary`、从零起算的 `evidence:0` 等，或已填写的可选栏目键，如 `experimental_claim`、`appendix`。图按阅读顺序编号，同一位置沿用数组顺序。

| 类型 | 其他字段 |
| --- | --- |
| `flow` | `nodes` 为有序节点文字数组 |
| `branch` | `input`、`bypass`、`steps`、`sum`、`equation` 描述同一输入分两路计算后逐元素相加的过程 |
| `table` | `headers` 为列名数组，`rows` 每行包含等量字符串 |
| `bars` | `labels` 为标签数组，`values` 为等长有限数值数组，`unit` 为单位字符串 |
| `lines` | `labels`、`unit` 同上，`series` 每组含 `name` 和与标签等长的 `values` |

#### 双路计算图

`input` 标出分流前的输入，`bypass` 标出上路送入加法器的量。上路默认原样传递输入，也可加一个 `projection` 运算。下路 `steps` 按执行顺序列出一至三个运算。`sum` 标出两路的和，`after` 可在相加后再接一个运算。`equation` 是图下方的一行等式。

每个运算填写 `op` 和短标签 `label`。矩阵图形 `matrix`、`wide`、`tall` 分别画常规、宽、窄高矩阵，必须用 `size` 标注尺寸或升降维方向。网格仅示意形状。其余图形为卷积核 `kernel`、折线激活 `relu`、一般函数 `function` 和缩放 `scale`，不填 `size`。只有 `steps` 中的运算可加 `result` 在出线上标注中间结果。

```json
{
  "type": "branch", "placement": "summary",
  "title": "输入与变换结果相加",
  "caption": "上路保留原输入，下路计算修正量。两路输出形状相同。",
  "input": "u", "bypass": "直接传递 · u",
  "steps": [{"op": "function", "label": "变换", "result": "f(u)"}],
  "sum": "v", "equation": "v = u + f(u)"
}
```

图注、表格和 `flow` 中的行内公式可写成 JSON 字符串 `"\\(W_0\\)"`。SVG 内的文字用短纯文本，例如 `W₀`、`m × n`。计算图会把一至两个连续英文字母排成斜体变量，把下标数字另行缩小下沉。不要传入 SVG、样式或脚本。见[带相加后激活的示例](../examples/history/resnet.json)和[带投影的示例](../examples/history/lora.json)。

#### 比较曲线和柱高

`lines` 可用 `x_label` 标明横轴含义与单位。要把多组曲线分开比较，给每个系列都加上 `panel` 字符串。相同的 `panel` 画在一起，按首次出现顺序排列。各图共用纵轴范围，同名系列共用线型与图例。横轴按标签等距排列，适合等间隔采样。若只从原图估读了少数点，在图注中写明精度和连线含义。

`bars` 和 `lines` 均可用 `y_range` 指定纵轴上下限，如 `[0, 20]`。两个有限数须递增并覆盖全部数据，柱状图还须包含零点。点击「查看数值」可核对作图所用的每个值。

## 与参考目录对照

[逐篇记录](reference/catalogue-notes.zh-CN.md)和[结构表](reference/catalogue-metadata.csv)记录了静态正文的栏目和例外。阅读页依照[原站交互版](https://conjectures.claude.com/genome-gazing/29)将数据放在参考文献前。保留 HunchHive 的编号、状态和独立的局限栏目。封面、标记与图表由本项目绘制。离线版省略账户、资助、反馈及社交分享功能。同章条目按章内顺序列出至多三篇，不对相关性打分。

运行 `python3 -m unittest discover -s tests -p 'test_catalog*.py'` 可检查字段、异常输入、引文锚点、图表和整套目录搬移后的相对链接。运行 `python3 -m unittest discover -s tests -p test_diagrams.py` 可核对双路计算图、分面曲线、历史读数和栏目初始状态。

## 两类目录

`新研究提案` 来自经过核查的调查。`历史重要研究的回归测试` 接收 `status=historical` 的重构稿。两类文件在同一目录分区计数，文章上一项、下一项和同章推荐都在各自类别内。历史条目不进入研究账本或惯用提示。发生重复编号时，保留真实线索的路径，历史页加 `history-` 前缀。单一类别内仍需编号唯一。

```sh
./hh export P001 reading --history examples/history/resnet.json examples/history/lora.json examples/history/dyt.json
```

只有需要混合编排时才传历史稿。标题和章名都用纯文本。`followup_intro` 是可选的后续问题引导段。静态网页中的第二段摘要往往实际对应图注，首幅图的说明请写在图注内。文章主张、摘要、标题和导语不得夹带未做的实验结果。缺少决定性实验证据时不使用“发现”标记。

## 公式与统计图

正文、图注、表格和工作台支持行内 `\(...\)` 与独立 `\[...\]`、`$$...$$`，均由离线 KaTeX 排版。以 JSON 表示时反斜杠须转义。数学区域中的数字方括号不会被当作文献编号。代码区保持原文。若表达式不支持或超过展开限制，原式下方会有波浪线。发布前须检查真实浏览器内的效果。运行时不允许公式装载外部媒体或插入任意 HTML。

折线图和柱状图由 Matplotlib 输出为矢量图，宽屏与窄屏分别排版。每幅图下可展开原值表。`bars` 可给等长的 `groups` 与 `categories` 数组来标注分组和方法。`branch` 可附 `dimension_note` 标注维度变化。

`xy` 表示有独立数值横轴的曲线或散点，每组序列可从不同位置开始并保留不同的横坐标。须有 `x_label y_label y_range panels`。每个面板有 `title x_range series`；每组数据有 `name x values`，可另给 `color`、`label_at`、`mode=points`、`lower` 和 `upper`。区间含义由图注说明。不用插值伪造观测点。[曲线校准](../tools/history/resnet-curves.md)与[LN 读图估算](../tools/history/ln-measurement.md)解释如何从论文中的不同图形提取可复查的近似量。

历史图片可选 `original`，含本地图名 `key`、原文页链接 `url` 和出处 `credit`。可补充原图专用的 `caption`，宽度 `width` 可选 `small`、`normal`、`wide`。显式给出 `--originals` 后会在供核对的本地副本嵌入这些 PNG，缺图即停止导出。未指定该路径时，使用条目中的独立绘图数据。[导入步骤](../tools/history/figures.md)
