# Codex 运行时

默认路线见 [Desktop 原生派工](desktop.md)。宿主负责创建、联系和回收子代理，`hh` 在本地保留任务和证据。桌面端没有返回的模型身份和用量不得由协调者补写。

## 仅在明确选择 CLI 时

以下登录检查、子进程组、工具关闭及 JSONL 事件规则仅适用于 `--backend cli`。当前原生路线不运行这些进程。

`hunchhive.runtime.call(prompt, model, *, effort="medium", timeout=180.0, on_start=..., cancelled=...)` 适用于 macOS 和 Linux，要求 Python 3.11 或更新版本。运行时从 `PATH` 的绝对目录查找 Codex，在私有临时工作目录中运行，每次调用使用独立会话。

## 登录检查与执行

每次调用先执行只读的 `codex login status`。只有命令成功退出且返回 `Logged in using ChatGPT` 才启动推理。检查和推理使用同一份精简环境，保留 Codex 定位现有登录状态所需的目录和可执行文件搜索路径。保留不含用户信息、路径参数或查询字符串的网络代理设置，便于在受管网络中连接。API 密钥和端点覆盖不会传入。运行时通过 CLI 查询登录方式，无需访问凭据文件、选择凭据存储或更改登录。参见 [Codex 登录状态实现](https://github.com/openai/codex/blob/main/codex-rs/cli/src/login.rs)。

推理使用内置 OpenAI 提供方和默认服务档位，以 `codex exec --ignore-user-config --ephemeral --skip-git-repo-check --sandbox read-only` 启动。提示词以 UTF-8 原样写入 stdin。命令参数和配置由运行时组装，禁用审批升级、命令执行、联网搜索、插件、连接器、钩子、记忆和子代理。临时工作目录与项目配置隔离，exec 跳过用户配置，不转发上层进程的 MCP 连接环境变量。Codex 仍受系统和组织托管配置约束。部署端需确保这些配置不会额外加载 MCP 或钩子，并确保状态检查与 exec 选中同一 ChatGPT 登录。参见 [Codex 配置层](https://developers.openai.com/zh-Hans/docs/config-file/config-basic)。

`on_start(pid)` 在推理进程创建后立即调用，先于写入提示词。登录状态检查和推理共用单调时钟测量的超时预算。运行时启动前检查 `cancelled()`，等待进程时每 0.3 秒检查一次。回调应快速返回。取消、超时、中断或处理出错时，运行时终止对应的进程组并回收其主进程。

## 结果契约

- `status` 为 `complete`、`failed`、`cancelled` 或 `timeout`。`reason` 是固定诊断码，例如 `ok`、`subscription_login_required`、`invalid_final_json` 或 `timeout`。
- `result` 只在成功时有值。运行时要求单个完整回合、一次最终消息以及退出码 0。最终消息必须整段为一个 JSON 对象，可含 JSON 空白。显式标记为 `commentary` 的消息和推理项在验证事件结构后丢弃。无阶段标记的已完成助手消息按最终消息处理。
- 重复键、非有限数值、无效 UTF-8、尾随正文、代码围栏、多个最终消息、工具事件、未知事件和事件顺序错误均使该次调用失败。单条事件上限 2 MiB，整个事件流上限 8 MiB。运行时不记录提示词、原始 JSONL、标准错误或登录检查的输出。
- `thread` 为已验证的线程 ID，`usage` 为已报告且通过结构验证的 token 计数。调用方可据此记账。没有可用信息时分别为 `None` 和空字典。
- `requested_model` 记录传给 CLI 的模型。`actual_model` 只取受支持的线程或回合事件显式报告的 `model` 字段，缺失时为 `None`。探针格式的常规 JSONL 可能省略该字段。参见 [Codex JSONL 事件定义](https://github.com/openai/codex/blob/main/codex-rs/exec/src/exec_events.rs)。
- `elapsed` 以秒计。`returncode` 为运行时取得的推理进程退出码，未取得时为 `None`。引擎负责校验最终对象的业务字段。

运行时测试通过 `PATH` 注入假 Codex，覆盖登录检查、启动约束、事件校验和进程清理。

```sh
python3 -m unittest discover -s tests -p test_runtime.py
```

## 模型身份

`requested_model` 是实际申请的标识。`actual_model` 缺失时，账本标明 `unverified`。这种回执可以用于不比较模型身份的普通调查，不能据此证明特定型号的表现。将 `require_identity` 设为 true 时，无明确模型标识的回执也不会获采信。只要回执明确报告的模型与申请不同，无论这个开关如何设置都拒绝采信，并把该次调用计入预算。

新派出的内部任务还记录 `code_version`，取已安装包根目录所有 Python 模块的文件名与内容摘要，再对按键排序的 JSON 计算 SHA-256。它与实际发出的提示、任务版本及运行回执分别保存。早期记录没有这一字段。

## 已完成任务的凭据

初读、讨论和评审会产生任务输入与答复两份原件。提名或重新生成目录时，程序沿条目实际引用的任务、评审及讨论查回原件，对照任务号、版本、上下文、模型记录和答复内容。缺少原件、指纹改变或者复测结果不能复算时，停止使用相应意见。请按报错中的任务号恢复原始备份，无法恢复时另行复核。与本条目无关的原件可通过 `verify` 全账检查。

新任务另记派工和回执的关联摘要。旧记录只核对当时已有的字段。上述核验能发现丢失、错配及意外改写，不能抵抗同时有权改写所有原件、账本和校验记录的人。
