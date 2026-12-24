# 安装 HunchHive

在 macOS 或 Linux 上使用 Python 3.11 或更新版本及 Git。以下命令从
HunchHive Git 检出目录的根目录运行。安装器从 Git 索引复制明确列出的
运行文件和许可证。测试开发中的修改前，先将相应文件加入 Git 索引。
安装器会先在隔离的主目录下对待安装的副本运行
`python3 -m hunchhive doctor`，通过后再启用。核心账本和自检使用 Python 标准库。导出统计图另需 Matplotlib。

## 安装单独的 Codex 技能

```sh
python3 -I -B install.py
"$HOME/.agents/skills/hunchhive/hh" doctor
```

Codex 从 `~/.agents/skills/hunchhive/SKILL.md` 自动发现技能，可用
`$hunchhive` 调用。如果没有显示，重启 Codex。单独安装时，`hh` 与
`SKILL.md` 同目录。源码和完整插件里的 `hh` 位于包根目录，相对于
`SKILL.md` 所在目录是 `../../hh`。使用启动器的明确路径，它会保留
调用时的工作目录并原样传递参数。
[Codex 技能发现规则](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)

用 `--prefix` 可以在临时目录试装。只有该前缀是 Codex 进程的主目录时，
Codex 才会按用户级技能自动发现这份副本。

```sh
prefix="$(mktemp -d)"
python3 -I -B install.py --prefix "$prefix"
"$prefix/.agents/skills/hunchhive/hh" doctor
python3 -I -B install.py --prefix "$prefix" --uninstall
```

## 通过本地插件市场安装完整插件

指定一个可写的安装前缀。安装器在其中创建 `hunchhive-marketplace`，
将市场清单放在该目录的 `.agents/plugins/marketplace.json`，将插件放在
`plugins/hunchhive`。

```sh
prefix="$(mktemp -d)"
python3 -I -B install.py --prefix "$prefix" --plugin
"$prefix/hunchhive-marketplace/plugins/hunchhive/hh" doctor
codex plugin marketplace add "$prefix/hunchhive-marketplace"
```

最后一条命令把该目录注册到当前 Codex 配置。重启桌面端后，在插件目录里
选择 **HunchHive Local** 并安装 **HunchHive**。随插件安装的技能显示为
`hunchhive:hunchhive`。使用期间保留已注册的市场目录。
[Codex 本地插件市场](https://developers.openai.com/plugins/build/plugins#add-a-marketplace-from-the-cli)

移除时，先在插件目录卸载插件，再运行
`codex plugin marketplace remove hunchhive-local` 取消注册。随后执行
`python3 -I -B install.py --prefix "$prefix" --plugin --uninstall` 清理本地市场文件。

## 更新与卸载

重跑原安装命令即可更新。卸载时保留原来的安装参数并加上 `--uninstall`。
安装器在替换或删除前核对文件清单，遇到非托管路径或被修改的副本会停止。
请把研究项目保存在独立目录。若要直接运行 Python 模块，可以在已安装的
包根目录执行 `python3 -B -m hunchhive doctor`，以免在托管目录生成字节码。

## 统计图与可选的原图核查

`hh doctor` 的 `matplotlib` 字段只列出当前环境中发现的版本。`local: ok` 说明核心账本自检成功，绘图库仍可能与 NumPy 不兼容。请实际运行下面的 `render-history` 并打开 `reading/index.html`，检查三篇文章和统计图能否显示。缺少绘图库时，未用到统计图的委托仍可运行。生成含统计图的目录前，选用已有的 Matplotlib 3.8 或更新的 3.x 环境。也可在独立环境中安装。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-plots.txt
.venv/bin/python -m hunchhive doctor
.venv/bin/python -m hunchhive render-history reading examples/history/resnet.json examples/history/lora.json examples/history/dyt.json
```

使用独立环境执行已安装的 `hh`，可先在同一个 shell 中运行 `. .venv/bin/activate`。也可用 `uv run --no-project --with 'matplotlib>=3.8,<4'` 启动该命令。中文图表建议在导出机上安装可用于图表输出的中文字体，例如 Noto Sans CJK SC。导出的 HTML 内已附公式字体。使用本机原图请参见[原图导入](../tools/history/figures.md)，需要 Poppler，不需要在阅读机上安装。

## 选择独立工作模型

普通委托使用 [Desktop 原生派工](desktop.md)。宿主须向协调者提供子代理工具、JS 编排和本地命令能力，使用当前客户端授权。`hh doctor` 只检查本地文件与账本，`codex_on_path=false` 不会阻止原生使用。`codex debug models --bundled` 只列出 CLI 内置清单，不能据此限制 Desktop 选型。

单独技能使用 Python 安装器即可。上面的 `codex plugin marketplace` 命令只用于另一种可选的插件注册途径。无论通过哪个入口安装，均先核对 [SKILL.md](../skills/hunchhive/SKILL.md) 中固定的驱动摘要。可以请 Desktop 做一次只用公共材料、明确允许原生子代理的短委托，检查工作台实际显示的后端、请求型号和完成状态。
