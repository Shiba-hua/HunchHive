# 历史研究重构的原图

七张图均只供获授权的本地核对。本项目没有核实所有原图的公开再分发权限，公开仓库只提供提取程序。 不要提交或发布 PDF、PNG 或嵌入原图的页面。仓库的 MIT 许可只覆盖项目自有代码。下方链接用于核对出处，另作他用前须逐图确认适用许可或取得授权。仅凭这四份 PDF 无法确认各图的商用许可。

## 离线导入

准备 Python 3 和 Poppler 的 `pdftocairo`。将下表四份原版 PDF 按指定文件名放入同一个本地目录。将 `PAPERS` 和 `DEST` 分别设为输入目录与独立的本地输出目录，在仓库根目录运行

```sh
python3 tools/history/extract_originals.py --papers "$PAPERS" --dest "$DEST"
```

[导入脚本](extract_originals.py) 的 `SHA256` 固定四份文件的完整字节摘要，`FIGURES` 记录页码、图号和裁切范围。脚本不联网。任何文件缺失或摘要不符都会在渲染前停止。请核对 v1 版本及文件是否被重新保存。脚本只生成下列七个 PNG，保留内容相同的已有文件，遇到内容不同的同名文件时停止。

## 版本与图号

论文标题链接到 arXiv 的指定版本记录，页码链接到对应 PDF 原页。

| 论文 | 本地文件 | 页、图 | 输出 | 保留内容 |
| --- | --- | --- | --- | --- |
| He 等，[Deep Residual Learning for Image Recognition](https://arxiv.org/abs/1512.03385v1) | `resnet.pdf` | [第 1 页图 1](https://arxiv.org/pdf/1512.03385v1#page=1) | `resnet-curves.png` | 普通网络的训练和测试误差双图 |
| He 等，同上 | `resnet.pdf` | [第 2 页图 2](https://arxiv.org/pdf/1512.03385v1#page=2) | `resnet-block.png` | 残差块与恒等连接 |
| Srivastava 等，[Highway Networks](https://arxiv.org/abs/1505.00387v1) | `highway.pdf` | [第 5 页图 2](https://arxiv.org/pdf/1505.00387v1#page=5) | `highway.png` | 两行四列热图及各自的色标 |
| Hu 等，[LoRA: Low-Rank Adaptation of Large Language Models](https://arxiv.org/abs/2106.09685v1) | `lowrank.pdf` | [第 1 页图 1](https://arxiv.org/pdf/2106.09685v1#page=1) | `lora-block.png` | 预训练权重与低秩分支 |
| Zhu 等，[Transformers without Normalization](https://arxiv.org/abs/2503.10622v1) | `dyt.pdf` | [第 3 页图 2](https://arxiv.org/pdf/2503.10622v1#page=3) | `dyt-ln.png` | ViT、wav2vec 和 DiT 共 12 幅 LN 输入输出图 |
| Zhu 等，同上 | `dyt.pdf` | [第 3 页图 3](https://arxiv.org/pdf/2503.10622v1#page=3) | `dyt-tanh.png` | 三条 tanh 曲线和图例 |
| Zhu 等，同上 | `dyt.pdf` | [第 4 页图 4](https://arxiv.org/pdf/2503.10622v1#page=4) | `dyt-tokens.png` | 按 token 和通道着色的四幅图 |

Poppler 以 1080 dpi 直接渲染各页的矩形区域，保留图内标题、刻度与标注，排除图注和周围正文。嵌入位图的细节受原稿分辨率限制。Zhu 等 v1 图 3 横轴左右端均印作「−6」，右端与刻度递增顺序不符。导入保留两个标签，未遮盖或改字。

## 放入本地阅读目录

```sh
./hh render-history reading-originals examples/history/resnet.json examples/history/lora.json examples/history/dyt.json --originals "$DEST"
```

`reading-originals` 必须为新目录。若要同一目录同时展示经过审议的新提案，使用 `./hh export P001 reading-originals --history examples/history/resnet.json examples/history/lora.json examples/history/dyt.json --originals "$DEST"`。导入只对明确标为历史重构的条目生效。普通研究不向工作者传输这些图片。
