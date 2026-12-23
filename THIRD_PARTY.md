# 第三方材料

- [Claude Conjectures](https://www.anthropic.com/conjectures) 的研究论文、[访谈](https://www.anthropic.com/podcast/the-latest-from-our-biology-team)和[公开目录](https://conjectures.claude.com/genome-gazing)用于对照研究组织与交付样式。仓库保留页面地址、校验值、计数与结构观察，不分发站点源码、字体、插画及全文。HunchHive 使用自己的标识，前端独立实现。
- [KaTeX 0.19.1](https://github.com/KaTeX/KaTeX/tree/v0.19.1) 以 MIT 许可分发。随附的 20 个 WOFF2 数学字体按 SIL Open Font License 1.1 分发。见[完整版权及许可文本](hunchhive/math_assets/LICENSE.txt)。CSS 仅改为内嵌未变更的 WOFF2，保留字体名称。离线目录与工作台随脚本携带同一份许可。可将 [npm 压缩包](https://registry.npmjs.org/katex/-/katex-0.19.1.tgz)和 [OFL 文本](https://openfontlicense.org/documents/OFL.txt)下载到本地后复核。
- [Matplotlib](https://matplotlib.org/) 在导出图表的机器上运行，安装器不分发其包。统计图存为 SVG。请使用有权用于图表输出的本机字体。
- 历史研究的具体来源链接保存在每篇文章的 `references` 与 `data`。数值读图、推导、复算与原作者实测有明确区分。由本地原始 PDF 导入的图不属于本项目 MIT 授权，导出副本应服从其使用条件。
- 试运行使用 [BBQ 官方仓库](https://github.com/nyu-mll/BBQ)中 Parrish 等人的公开记录，来源标明 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。代码将原始行投影为匿名选项并作聚合计数。公开回执不提供逐条原始内容。详见[数据准备](tools/trial/README.md)。

## 重建公式资源

下面的命令只读取指定的两个本地文件，检查发布包完整性与许可文本指纹，写入新目录。对比 `katex.css`、`katex.min.js` 和 `LICENSE.txt` 即可。另两个 `math.*` 文件是 HunchHive 的封装。

```sh
python3 tools/vendor_math.py katex-0.19.1.tgz OFL.txt rebuilt-math
```
