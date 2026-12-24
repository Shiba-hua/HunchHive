# HunchHive 文档索引

## 使用

- [入口](README.md) 介绍委托条件、离线阅读和使用边界。
- [Desktop 原生派工和共享论坛](docs/desktop.md) 说明启动、重新派出、帖子和资源核对。
- [需求偏差核查](docs/validation/desktop.md) 对比旧版、当前实现及未验证事项。
- [安装](docs/install.md) 说明在 Codex 中安装、升级、自检和卸载的方法。
- [操作手册](docs/operations.md) 说明委托、调查、复核、暂停与归档。
- [Codex 操作规程](skills/hunchhive/SKILL.md) 供协调者按当前研究问题调度。
- [只读工作台](docs/workbench.md) 介绍如何追踪一项调查。
- [资源判定](docs/resources.md) 说明如何根据研究者的条件选择可执行的验证方案。
- [独立工作环境](docs/runtime.md) 描述模型启动、隔离、失败处理和回执。
- [可选外审](docs/external.md) 说明脱敏预览、手动导入和自有桥接程序。
- [离线目录](docs/catalog.md) 说明分类、证据、图表、排版和引用规则。

- [资料权限](docs/rights.md)、[人工校准](docs/calibration.md)、[证据比较](docs/evidence.md)、[数值精度](docs/measurement-precision.md)和[遴选记录](docs/selection.md)说明材料、数值和提名各自的检查。
- [首轮独立审查与修订](docs/validation/first-review.md)、[第二轮复核](docs/validation/second-review.md)、[第三轮复核](docs/validation/third-review.md)、[第四轮复核](docs/validation/fourth-review.md)、[第五轮复核](docs/validation/fifth-review.md)、[第六轮复核](docs/validation/sixth-review.md)、[第七轮复核](docs/validation/seventh-review.md)和[第八轮复核](docs/validation/eighth-review.md)保留各次否决与复验依据。

## 复刻依据

- [方法对照](docs/methods.md) 按原始资料定位调查、协作、评分和人类参与环节。
- [实现范围](docs/coverage.md) 说明迁移与原文未披露的部分。
- [静态结构](docs/reference/catalogue-notes.zh-CN.md) 及[全目录数据](docs/reference/catalogue-metadata.csv) 记录第一辑的网页结构与来源。
- [显示结构](docs/reference/display-structure.md) 及[逐页观察](docs/reference/display-structure.csv) 记录浏览器内的默认态和展开态。

## 历史重要研究的回归测试

- [残差学习](examples/history/resnet.json) 从普通网络的训练曲线和恒等映射出发。
- [低秩适应](examples/history/lora.json) 区分参数空间的维数与矩阵更新的秩。
- [不使用归一化的 Transformer](examples/history/dyt.json) 比较两种输入输出关系和前向运算开销。
- [原图导入](tools/history/figures.md)、[残差学习曲线校准](tools/history/resnet-curves.md)、[LN 读图](tools/history/ln-measurement.md) 分别说明本地导入和独立读图步骤。

## 验收与许可

- [验收记录](docs/validation/README.md) 区分独立验收、实际观察和定向测试。
- [试运行报告](docs/trial.md)、[预先登记](docs/validation/trial-plan.md)、[脱敏回执](docs/validation/trial.json) 与[数据准备](tools/trial/README.md) 记录一次实际调查。
- [资源边界核验](docs/validation/resources.md) 附三套预先锁定的判定题及四次定向判定。
- [第三方材料](THIRD_PARTY.md) 及[项目许可](LICENSE) 说明各部分的来源和使用条件。
