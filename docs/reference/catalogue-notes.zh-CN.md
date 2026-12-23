# Claude Conjectures 第一辑参照记录

2026-12-23 11:54:52–11:57:13 UTC 冻结。目录与已有的公开目录快照逐字节一致，目录 HTML 的 SHA-256 为 `563ac53cd96dd4841d4468b1d6cc688b6d0f29acfc7c013a9d5dea856320c1f1`。全部 270 个目录链接均取得 HTTP 200 和可解析正文，响应地址、目录地址与 canonical 逐项一致。公开编号跨 1–324，其中 54 个整数未出现在目录中。首四项依次是 4、72、5、29。第 12 号首次只返回页面外壳，重试取得正文。 [官方目录](https://conjectures.claude.com/genome-gazing) · [第 12 号](https://conjectures.claude.com/genome-gazing/12)

[逐页 CSV](catalogue-metadata.csv) 每行对应目录中的一项，保留顺位、编号、来源、时间、字节数、散列及结构计数。270 个正文响应共 7,303,476 字节。正文 `article` 合计 991,093 个词元，每篇 1,843–8,666，中位数 3,609。去掉标题、栏目标题、参考文献和数据栏目后，各篇仍有 1,238–6,784 个词元，中位数 2,811。最长正文为第 220 号，其数据区占 5,090 个词元。按后一口径最长的是第 233 号，含 2,741 个词元的附录。词元按 Unicode 字母与数字连续串计数，词内连字符和撇号保留。 [第 220 号](https://conjectures.claude.com/genome-gazing/220) · [第 233 号](https://conjectures.claude.com/genome-gazing/233)

## 栏目及顺序

全部 270 篇依次含有成立后的意义、摘要、支持证据、可能的后续工作、参考文献、数据。附加内容分布如下。 [官方目录](https://conjectures.claude.com/genome-gazing)

| 篇数 | 附加栏目或正文块 |
| ---: | --- |
| 231 | 六个基本栏目 |
| 28 | 意义之前有 Outcome |
| 5 | 数据之后有 Disclosure |
| 1 | 同时有 Outcome 与 Disclosure |
| 2 | 有 Outcome，并在支持证据和后续工作之间列出实验支持与单独的实验子主张 |
| 2 | 有 Outcome、上述两个实验栏目及 Disclosure |
| 1 | 首个栏目之前有无标题导语，数据之后有附录 |

33 篇有 Outcome。第 31–34 号的正文标题给目录标题加了实验支持状态前缀，原有的 `may` 仍然保留。第 233 号的无标题导语与附录均进入正文计数。数据区有表格的条目为 2、98、140、144、220 号，233 号另在附录使用表格。文章结构需要容纳有序块、可选状态、无标题导语及附录，并独立表示目录顺位、文章 ID、目录标题与正文标题。 [第 31 号](https://conjectures.claude.com/genome-gazing/31) · [第 32 号](https://conjectures.claude.com/genome-gazing/32) · [第 33 号](https://conjectures.claude.com/genome-gazing/33) · [第 34 号](https://conjectures.claude.com/genome-gazing/34) · [第 233 号](https://conjectures.claude.com/genome-gazing/233)

## 写法及证据

- **标题与开头。** 269 篇标题含 `may`，唯一例外为第 283 号。意义段每篇一段，70–120 个词元，中位数 81。没有一篇以 `If` 开头，270 篇均在段内使用 `would`，按标点分句首次出现于第 2–5 句。可先交代读者需要理解的现有认识或异常，再写猜想成立会改变什么。 [第 29 号](https://conjectures.claude.com/genome-gazing/29) · [第 283 号](https://conjectures.claude.com/genome-gazing/283)
- **摘要与语气。** 静态文档的摘要标题下，270 篇均有两个文本段落。实际网页将主图和图注独立排版，主文只显示一段摘要，详见[网页显示核对](display-structure.md)。两段合计 251–419 个词元，中位数 330。摘要可以先交代观察，再形成解释，也可以先提出待检验的猜想，随后补充依据。按显式词形匹配，81 篇的观察提示先出现，16 篇的推断提示先出现，173 篇只命中推断提示。匹配遗漏无标记的观察句。摘要及证据中诸如 `may`、`suggest`、`consistent with` 的命中用于定位措辞，不能据此给主张定级。复查具体条目时应定位观察、解释、可能的替代说明及验证缺口各自所在的段落。 [第 4 号](https://conjectures.claude.com/genome-gazing/4) · [第 134 号](https://conjectures.claude.com/genome-gazing/134) · [第 324 号](https://conjectures.claude.com/genome-gazing/324)
- **证据按子主张组织。** 共有 1,071 组，均由 `h3` 起首。240 篇恰有四组，全文范围为一至七组。1,058 组在小标题后用两或三段，再附列表。1,068 组的来源说明依次有数据、输入、方法、输出，第 233 号第 2–4 组省略输入项。877 组出现图号指称，其中 875 组在本组首段即出现。证据模型需要允许每项带自己的段落、来源与图号，保留顺序和缺失字段。 [第 29 号](https://conjectures.claude.com/genome-gazing/29) · [第 31 号](https://conjectures.claude.com/genome-gazing/31) · [第 233 号](https://conjectures.claude.com/genome-gazing/233) · [第 272 号](https://conjectures.claude.com/genome-gazing/272)
- **待验证工作与引用。** 259 篇的后续工作为三段，范围为两至五段。参考文献有 3,703 条编号条目，每篇 5–29 条，中位数 14，均从 1 连续编号。正文与数据区的方括号数字指称均能与本篇参考文献编号对应。第 239 号的第 16 条只在数据栏目得到引用。引用编号应按文章作用域保留，并可从证据、其他正文块及数据区指向同一条来源。静态正文没有超链接元素，参考文献段内检测到 2 个明文 URL 和 11 次 DOI 字符串。第三方落地页和引用的学术准确性未核验。 [第 137 号](https://conjectures.claude.com/genome-gazing/137) · [第 239 号](https://conjectures.claude.com/genome-gazing/239)

## 网页结构与可见范围

| 检查项 | 核验结果 |
| --- | --- |
| 静态目录 | `main#view` 下标题区和 `nav.plain` 为同级。270 项为平铺链接，每项一个段落。静态 HTML 未标目录章节。 |
| 静态文章 | `article.plain` 与返回目录的 `nav` 同级，每篇一个返回链接。正文采用 `h1 → h2 → h3`、段落、列表，少数含表格。 |
| 图号、图与图注 | 270 篇都出现图号。每篇识别 1–12 个不同编号，中位数 4，忽略面板字母。静态正文的 `figure`、`figcaption`、图像和其他媒体元素计数均为零。实际展示图数、图注篇幅和图注如何交代对照仍待核验，CSV 的 `rendered_figure_count` 留空。 |
| 栏宽、字号、留白 | 公开样式表的 `--column` 取值包含 680px、720px 及两者之间的自适应表达式。静态版 `.plain` 有居中的正文宽度、页边距和统一段间距变量。标题、二级栏目、证据子标题采用不同字体尺寸，样式表还定义了小号斜体图注。 |
| 折叠、图像放大及窄屏 | 样式表包含证据分项与引文区折叠、图片缩略布局、图像放大层及 768px、1024px 等断点。静态文章没有这些折叠控件和正文引文链接。默认展开态、实际图文位置、点击跳转和窄屏视觉表现未实测。 |

样式表按文本核对，SHA-256 为 `c24be2f9eb1cd26693abc4aa820d2f3204bcfddb3deb824f54ee56b3bb5c5ce1`。检查仅使用公开 HTML 和样式文本。 [官方目录](https://conjectures.claude.com/genome-gazing) · [第 29 号](https://conjectures.claude.com/genome-gazing/29) · [公开样式表](https://conjectures.claude.com/assets/index-CGr8qh25.css)

## 复算办法

从仓库根目录运行，使用 Python 3.9 或更高版本。令 `SNAPSHOT_DIR` 指向本地快照目录。首次抓取使用三个工作线程，全局请求间隔至少 0.35 秒。复算读取快照并校验响应记录、散列、canonical 与目录对应关系，已有快照可离线使用。重新请求在线网页所得内容可能随网站更新。

```sh
python3 tools/reference/capture_catalog.py --snapshot "$SNAPSHOT_DIR"
python3 tools/reference/extract_catalog.py --snapshot "$SNAPSHOT_DIR" \
  --csv docs/reference/catalogue-metadata.csv
```

`section_order` 与 `section_blocks` 按原始顺序给出栏目、词元、段落、小标题及表格计数。`support_groups`、`experiment_groups`、`experimental_claim_groups` 是有序 JSON 数组，记录原始块顺序、来源标签种类、图号出现的段落位置、引文编号及按词形检测的论证提示。`figure_mentions` 计图号表达式次数，同一表达式可包含多个图号。`figure_ids_mentioned` 给出正文中明确指称的编号，合并面板字母，范围表达式记录明确写出的编号，正文统计排除了参考文献和数据区。引文编号检查另纳入数据区。标题与摘要的措辞统计、近似分句及引文匹配均可从提取器逐条审计。CSV 交付结构派生数据。
