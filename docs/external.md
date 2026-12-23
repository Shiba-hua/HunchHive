# 可选外审

Kimi Code、ZCode 和 DeepSeek Harness 默认走手动外审。用户也可以为所选服务安装并隔离自己的外审桥接程序。两种方式都要求操作者先脱敏，再批准发送本次材料。HunchHive 无法判断材料是否已经脱敏。

## 手动外审

1. 调用 `prepare(provider, packet)`。缺少服务配置时返回 `manual_required`，`text` 是可以复制的预览。已配置桥接程序时，也可用 `prepare(provider, packet, manual=True)` 导出手动预览。
2. 核对材料和接收方后，将预览粘贴到全新会话。使用已确认禁用工具的会话，或使用限制仓库、主机文件及其他服务访问的操作系统级隔离环境。若无法确认这些条件，保持外审未完成。
3. 调用 `import_review(provider, text, actual_model=...)` 导入答复。只有服务明确报告实际模型标识时才填写 `actual_model`。操作者负责核对答复来源。

官方 Kimi Code、ZCode 和 dsh CLI 的非交互模式在 HunchHive v0.1 中尚未通过无工具、无工作区访问、无继承凭据的验证。直接使用这些官方 CLI 时须走手动流程。本项目未随附任何已验证的厂商桥接程序。

## 用户配置

在操作系统账户主目录下创建 `~/.config/hunchhive/external.json`。以下是格式示例，请将示例路径替换为实际绝对路径。账户数据库决定主目录位置。项目文件、`HOME` 和 `XDG_CONFIG_HOME` 无法指定配置来源。

```json
{
  "version": 1,
  "providers": {
    "kimi-code": "/absolute/account-home/.config/hunchhive/bridges/review-kimi"
  }
}
```

`providers` 可含任意子集，键为 `kimi-code`、`zcode` 或 `dsh`。配置值是位于 `~/.config/hunchhive/bridges/` 下的单个绝对文件路径。配置格式只接受版本和服务映射。账户须拥有主目录、配置目录及相关文件，且这些位置不能允许组或其他用户写入。使用普通文件，配置文件和可执行文件均不接受符号链接或硬链接。可以将配置设为 `0600`，桥接程序设为 `0700`。

## 桥接协议

- HunchHive 直接执行已核对字节的临时副本。程序须能从临时位置启动。使用原生可执行文件，或使用绝对路径指定可信的非 shell 解释器。程序的依赖、目标服务和隔离策略由安装者固定并审查。
- 进程从 stdin 读取一个 UTF-8 JSON 对象。对象恰好包含 `claim`、`evidence` 和 `limitations` 三个字符串字段。评审指令由桥接程序固定，字段值作为研究材料处理。启动时没有额外命令参数，工作目录和 `HOME`、`TMPDIR` 指向新的临时目录，`PATH` 固定为系统目录。进程不继承父进程环境、终端或额外文件描述符。
- 只有退出码为零且 stdout 为一个符合协议的 UTF-8 JSON 对象时才完成外审。示例为 `{"text":"审阅意见","actual_model":"observed-model-id"}`。`text` 必须是非空白字符串，`actual_model` 可省略。评审意见应按不可信文本显示。stderr 不返回给调用方。
- 新工作目录和干净环境只约束启动时传入的内容。启用桥接前，安装者须用操作系统级隔离限制其对仓库、真实主目录、系统凭据和无关网络服务的访问，并审查任何显式授权的凭据、固定依赖及请求目标。桥接不得启动脱离本次调用的后台任务。若无法落实隔离或确认服务行为，使用手动流程。

桥接输入和输出各限 256 KiB，配置文件限 16 KiB，可执行文件限 32 MiB。桥接超时默认为 180 秒，接受 1 至 3600 秒的整数。

## CLI 接入

`provider` 使用上面的服务标识。`kimi` 和 `Kimi Code` 也可作为调用接口的别名。

1. 调用 `prepare(provider, packet)`。配置可用时返回 `status="unavailable"`、`reason="approval_required"`、`approval_digest` 和 `transport`。此时 `text` 是将发送的完整 JSON。将 `text` 与 `transport` 在本地展示给操作者，其中包括服务、桥接文件路径、文件 SHA-256 和协议版本。
2. 操作者确认本次脱敏材料、接收方和桥接程序后，调用 `run(provider, packet, approved=True, approval_digest=preview["approval_digest"], timeout=180)`。摘要绑定预览的输入字节和传输描述。每次调用都应取得操作者明确同意。摘要本身是可重复计算的，不能代替同意。项目数据或环境变量不得作为批准来源。
3. 只将 `status="complete"` 记录为已完成。超时、桥接失败或返回错误时保持外审未完成。调用不会自动重试，也不会自动转发到其他渠道。

`run` 仍返回 `status`、`provider`、`text`，按需带 `reason` 或 `actual_model`。缺少批准时返回 `approval_required`。已批准但没有本服务配置时返回 `manual_required`。材料、服务或桥接程序有变化时，`approval_mismatch` 要求重新预览和批准。配置错误、超时、启动或退出失败以及输出异常会返回相应原因，`text` 为空。
