# 材料权限与匿名初读

同一工作区的所有委托共用材料指纹。每次登记或共享时，系统将原件和视图的 SHA-256 与已有原件、视图交叉比对。文件名、网址、版本、角色和材料编号的改变都不能让同一内容获得更宽的权限。长度在 120 万字节内的 UTF-8 材料还会比对去掉首尾空白后的文本，以覆盖实际派工时的处理。

- `local` 仅限本地。即使提供了匿名视图，也不能派给模型。
- `authorized` 允许在获准的委托中交给 Codex。其他委托使用同一内容需另获授权。
- `public` 可通过 `share` 共享。系统逐项检查上游材料，保留原件、视图、制备说明和父项映射。[外审](external.md)另需批准。

初次登记时，操作者负责核实来源、版本、许可和实际使用范围。未核实的材料登记为 `unknown`，核实后另登记 `active` 版本。已有权限仍然适用。派生材料的权限不能超过显式父项。共享或在其他委托重新登记前，须检查取得许可的对象和用途。

## 最小示例：对已登记的原件取得新授权

假设委托 `P001` 正在运行。用两份虚构的文本文件演示，`rows.csv` 内容为 `Ada,3`，`view.csv` 为 `R1,3`。保留本地映射，第一行的 Ada 对应 R1。先用以下 `local.json` 登记原件。

```json
{"name":"演示记录","uri":"urn:example:rows","version":"v1","kind":"record","license":"仅限本地","verification":"已核实本地使用范围","access":"local","status":"active"}
```

```sh
./hh source P001 local.json rows.csv
```

取得新的独立许可后，核实它涵盖该委托、该版本原件和拟发送的视图。把许可凭据保存在本地文件 `permission.pdf`，另备 `approved.json`。示例中只准向当前委托的 Codex 提供脱敏数据。

```json
{"name":"演示记录","uri":"urn:example:rows","version":"v1","kind":"record","license":"仅本委托的脱敏视图","verification":"已核对许可和逐行映射","access":"authorized","status":"active","transformation":"保留原行序，用行号替换姓名，数值不变"}
```

```sh
./hh source P001 approved.json rows.csv --view view.csv --masked --authorization permission.pdf --human
```

用返回的新编号改写下例的 `S002`。在 `job.json` 中写入下面的任务，执行预览。核对提示最后的材料只有 `R1,3`。预览不会调用模型。

```json
{"role":"observer","model":"fixture","sources":["S002"]}
```

```sh
./hh show P001 S002
./hh run P001 job.json
```

原记录仍保留原权限。新增记录的 `grant` 保存凭据摘要、批准范围摘要、委托号和所涉限制的编号。范围绑定委托、URI、版本、原件和视图指纹、材料类型、匿名标记与权限。凭据内容由操作者保管，系统只登记摘要。同一凭据不能在工作区内重复用于新登记。只改 `license`、`verification`、传入编号或单独使用 `--human` 均不足以放宽权限。只有研究者确已批准并核实独立凭据后，才可使用这两个参数。

## 初读和工具核验

`observer` 只接受独立的 `raw` 或 `record`。须同时提供 `--masked`、不同于原件的文本视图和 `transformation` 说明。请在本地保存可逆查的行号或位置映射。程序检查已登记的类型、父项、原件与视图的对应关系，以及账本中已知的任务答复、评分和讨论等完整内容。改名、掉换原件与视图或删去父项不能将已知分析结果变成原始记录。已有分析用 `revisit`。

`compare` 使用 `tool-output`。父项至少包含一份实际输入、一份 `code` 程序和一份独立核验记录。输入可为 `raw`、`record`、`benchmark` 或 `experiment`。字段 `code` 指向程序，`benchmark` 指向类型为 `benchmark`、`record` 或 `experiment` 的核验记录。材料不能互为副本，检验材料与目标输入须独立。操作者检查程序和实测依据后方可声明 `check=passed`。登记不会执行程序。

## 收紧权限和撤回

后来登记的更严格权限会隔离原有越权副本及受影响的下游材料。撤稿或撤回还会沿可识别的 DOI、arXiv 版本、字节副本和父子关系传播。相关线索、任务与讨论失效，在途工作请求停止。新授权不能解除撤回。请核实在途工作确已退出，另行处理已发出的数据和离线副本。

这些检查依赖可信的本地操作者。软件无法验证批准人的身份、凭据真伪、脱敏是否充分、不同内容的语义等价性或实验是否真正独立。改写、截取、重新编码、不同工作区和未登记的来源关系都可能超出自动识别范围。发现遗漏应主动补记并复查。
