# 线索遴选记录

`selection.snapshot(lead)` 返回一份可写入 JSON 的单版本快照。它包含线索编号、版本、标题、当时的主张及状态。

| 比较方面 | 快照字段 | 内容 |
| --- | --- | --- |
| 影响 | `impact` | 逐份保留科学意义、工程用途、两者取高的分数、理由及任务编号 |
| 属实可能性 | `subjective_chance` | 逐份保留评分员的主观概率、理由及任务编号 |
| 新颖性 | `novelty` | 资料员给出的分类、结论、引文定位及理由 |
| 证据质量 | `evidence_quality` | 原有证据与直接实验的引用、核查意见、反证、复测冲突和结构化外审异议 |

`independent_reviews` 保留当前版本的独立核查明细，包括结论、理由和已登记的比较结果。`external` 保留所有本版本外审回执，纯文本提出的异议可直接阅读。带 `verdict="challenge"` 的外审也会列在 `evidence_quality.external_challenges`。`calibration` 逐次注明盲评是否使用人工示例以及示例来源。此标记只描述示例使用情况。四项信息由研究者并列比较，系统未设置合成分、权重或分数门槛。

`selection.slate(p)` 按编号返回当前委托中可比较线索的同样快照，包含低分、未评分、搁置和否决项。已失效的线索和归并从项可在项目账本查阅。快照供本地遴选使用，其中可能含有尚未公开的材料、意见和证据。

## 提名前后

运行 `hh slate P001` 可并列查阅。工作台的线索详情展示同一版本上的证据、盲评与反证。每次提名、采纳和确认发现时，程序在同一事务中记录当时的四方面快照、其他候选及版本、实际决定及理由。后来的判断不能覆盖旧快照。

已经取得完整外审答复的版本，先由研究者阅读。研究者明确表示没有异议时用 `hh adjudicate P001 HH-001 1 回执编号 no-objection 理由 --human`，有异议改用 `challenge`。尚未处置的答复或反证会阻止提名。意见仍是该版原始记录的一部分。

## 可选的研究者评价

`selection.appraise(store, pid, lid, version, payload, human=True)` 对应 `hh appraise P001 HH-001 1 评价.json --human`，在账本追加研究者明确提供的评价，返回已保存的记录。入口应根据研究者的明确指示传入 `human=True`。评价者应在形成意见时独立于盲评员的评分及意见，并在 `independent` 声明这一点。账本记录该声明，身份核实和独立性由调用方落实。

```json
{
  "independent": true,
  "rationale": "现有分组对照显示差异，仍需在相同条件下配对比较后再决定是否继续。",
  "scientific": 2,
  "technical": 3,
  "probability": 0.4,
  "novelty": "已有相关比较，本版本提出了不同的适用条件。",
  "evidence_quality": "分组记录有出处，尚缺配对对照。"
}
```

必填项为 `independent` 和对该版本的具体 `rationale`。其余字段按实际判断填写。两个影响分各取 1 至 5 的整数，`probability` 取 0 至 1，`novelty` 和 `evidence_quality` 接受文字。记录出现在 `human_appraisals`，保留版本与时间。采纳等决定仍通过原决定入口记录。

## 可选的受控抽查

`selection.record_audit(store, pid, lid, version, payload)` 对应 `hh record-audit P001 HH-001 1 抽检.json`，记录完成的交叉核查。调用方按本次审计协议选择高分线索及较低分样本，提供 `cohort`（`high-rated` 或 `sampled-lower-rated`）、`selection_reason` 和 `review_tasks`。选择理由可注明分组规则、样本池、抽取方法和批次。复查任务须为这个版本已完成的独立核查，初始盲评任务也会随记录保存，供回查当次分组。审计选取、派工及盲法由审计执行方安排。
