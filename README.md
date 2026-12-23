# HunchHive

把一个研究直觉和自己能支配的资源告诉 Codex。HunchHive 帮你从可核查的材料中寻找线索，组织独立复核，最后交付一份可以在本地阅读的科学猜想与技术发明目录。

研究问题可以从阅读材料的过程中产生。委托人不必先给数据集、变量、算法或论文题目。第一次调查也可以没有值得推荐的提案。每一条被放弃的线索仍保留当时的观察和反驳理由。

本项目参照 [Anthropic 的 Claude Conjectures](https://www.anthropic.com/conjectures)，研究对象为人工智能系统。HunchHive 独立实现。论文披露了哪些做法、移植时作了哪些选择，分别见[原文依据](docs/methods.md)和[实现对照](docs/coverage.md)。

## 在 Codex 中使用

把仓库链接交给 Codex，请它核对安装器，在当前用户范围安装 HunchHive 并做离线自检。也可以在独立的 Git 检出目录执行下面两行。

```sh
python3 -I -B install.py
"$HOME/.agents/skills/hunchhive/hh" doctor
```

要求 macOS 或 Linux、Git 和 Python 3.11 以上。调查中的独立调用使用已登录 ChatGPT 的 Codex CLI。生成统计图需要 Matplotlib。阅读导出的目录无需 Python 或网络。HunchHive 无需 Claude 账号。重复安装、插件安装、绘图环境和卸载详见[安装说明](docs/install.md)。

在 Codex 中调用 `$hunchhive`，说明以下三件事。

- 你注意到了什么，为什么想继续研究。已有材料可以附上。
- 这次调查可以使用的时间、模型、并发数、调用次数和计算资源。
- 立项后，能够用于检验猜想的数据、设备、卡时和墙钟时间。

Codex 负责找资料、分工、追问和记录决定。工作台只能阅读。点击线索查看证据、来源、反例、评审及资源估计，再回到 Codex 报出编号即可接着讨论。历史调查可以暂停和恢复。数据默认保存在发起调查的目录下的 `.hunchhive/`。这部分可能含原始数据和研究者笔记，请在私有工作目录中保存。

## 先看交付物

在仓库根目录运行以下命令，无需模型调用。完成后打开 `reading/index.html`，移动时保留整个目录。

```sh
./hh render-history reading examples/history/resnet.json examples/history/lora.json examples/history/dyt.json
```

目录把**新研究提案**和**历史重要研究的回归测试**分开列出。历史条目回到决定性实验尚未进行的时刻，只保留当时可用的观察、推导和待检验的问题。三项发明均归原作者。它们不进入日常研究的默认提示，也不计入任何自主发现统计。

| 历史研究 | 值得解释的观察 | 待检验的提议 |
| --- | --- | --- |
| [残差学习](https://arxiv.org/pdf/1512.03385v1#page=1) | 深层普通网络连训练集也拟合得较差 | 固定捷径，让分支学习输入所需的改变量 |
| [低秩适应](https://arxiv.org/pdf/2106.09685v1#page=3) | 少量参数坐标足以调节一个大模型 | 检验对单个矩阵的更新再加低秩约束是否仍有效 |
| [动态双曲正切](https://arxiv.org/pdf/2503.10622v1#page=3) | 对单个 token 呈直线的输入输出关系，合起来常呈 S 形 | 检验逐元素函数能否保留任务表现并降低计算开销 |

仓库提供按出处重绘的图表及其数据。若持有相应论文并有权使用原图，可按[原图核对说明](tools/history/figures.md)在本地导入。目录支持行内和行间公式、图表放大、文献跳转及章节搜索。

## 证据与边界

[一次真实小规模调查](docs/trial.md)从同一份去身份的公开记录开始。独立复算推翻了一条计数，回查论文解释了另一条观察。最终没有推荐新提案。该记录用于检查调查过程能否追溯，单次运行不能估计产生新发现的概率。研究者仍需判断一个提议是否值得投入验证。

- [操作手册](docs/operations.md)与[只读工作台](docs/workbench.md)介绍怎样恢复调查、转交证据和查看决定。
- [资源判定](docs/resources.md)区分本次调查成本与未来验证条件。程序只能核对已登记的需求。需求估得是否合理仍需复核。
- [独立上下文](docs/runtime.md)记录每次实际发出的材料和可获得的回执。模型、令牌和费用数据未获报告时保持空缺。
- [可选外审](docs/external.md)支持 Kimi Code、ZCode 和 dsh。默认不发送材料。各外部服务的真实联调有单独的权限要求。
- [目录编排](docs/catalog.md)、[静态结构调查](docs/reference/catalogue-notes.zh-CN.md)和[网页显示调查](docs/reference/display-structure.md)说明怎样核对第一辑的 270 个条目。
- [验收记录](docs/validation/README.md)列出检查范围、失败与修订。命令和资料入口见[索引](index.md)。

## 许可

[MIT](LICENSE) 适用于本项目自有代码。随附数学排版库、数学字体、论文与基准各有来源和使用条件，见[第三方说明](THIRD_PARTY.md)。公开仓库不包含论文原图、完整论文、个人记录或登录信息。
