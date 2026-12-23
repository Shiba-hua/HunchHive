# 验证资源判定

`assess(limits, options)` 判断研究者能否完成对完整主张的验证。返回含
`status` 和中文 `reasons` 的字典。状态为 `feasible`、`infeasible` 或
`unknown`。调查预算与立项后的验证预算分别管理，此处只使用后者。

## 输入

`limits` 可包含以下字段。缺失或 `None` 表示尚未确定。

- `gpus` 是可同时使用的 GPU 数，为非负整数。
- `gpu_hours` 是可用卡时，为非负有限数。
- `hours` 是墙钟时间上限，单位为小时。
- `assets` 是有权使用的资产名称列表。空列表表示明确没有可用资产。

每个方案可包含 `name`、`gpus`、`gpu_hours`、`hours`、`assets` 和
`sufficient`。资源字段表示该方案的总需求，资产名称按原文匹配。
`sufficient` 为布尔值，表示该方案能否检验完整主张。缩小规模后若只能
支持部分主张，应填 `False`，并在研究记录中说明可支持的范围。缺失或
`None` 表示未知。卡时不能超过卡数与墙钟小时的乘积。

`validate_limits(limits)` 只校验已提供的预算字段，允许部分填写。
未知字段、错误类型、负数、非有限数及自相矛盾的方案会引发
`ValueError`。布尔值不作为数字。输入错误须修正后重新判定。

## 判定

预算上限包含等号。任一方案足以检验完整主张且所有必要资源均满足时，
结果为 `feasible`。若每个方案都已确定无法满足要求，结果为
`infeasible`。其余情况为 `unknown`，原因列出待核查项目。`options: null` 表示尚未调查验证路径，返回 `unknown`。
`options: []` 表示已明确没有可用的检验办法，返回 `infeasible`，只针对当前列出的路径。即使有未知项，明确超出预算或缺少必要资产仍可排除
该方案。每一维的容量上界取预算与方案中已知值的最小值。卡数或时长的上界任一为零时，容量上界为零，即使另一维未知。两维上界均已知时，容量上界为两者乘积。其余情况无法仅凭这两维确定容量上界。所需卡时超过容量上界时排除该方案。方案自身填写零卡数或零时长且要求正卡时属于矛盾输入，会触发 `ValueError`。

浮点比较容忍相对误差 `1e-12`，避免诸如 `0.1 + 0.2` 与 `0.3` 的
表示差异。正数与零的比较及 GPU 整数计数严格比较。此容差仅用于数值比较，
实际预算规划应留出余量。

```python
from hunchhive.resources import assess

limits = {"gpus": 1, "gpu_hours": 2, "hours": 2, "assets": ["公开数据"]}
options = [
    {"name": "完整训练", "gpus": 2, "gpu_hours": 4, "hours": 2,
     "assets": ["公开数据"], "sufficient": True},
    {"name": "复算", "gpus": 0, "gpu_hours": 0, "hours": 1,
     "assets": ["公开数据"], "sufficient": True},
]
print(assess(limits, options)["status"])  # feasible
```
