# 设计说明

## 进程隔离与清理

每个 MCP server 启动时，在权限为 `0700` 的私有目录池 `<runtime_root>/lyx-mcp-<uid>/` 中取得一个槽位。持久的 `<slot>.lock` 文件通过非阻塞的独占 `flock` 锁定整个会话。并发实例使用不同槽位，后续会话复用首个空闲槽位，并先清理其中的旧内容。锁文件位于槽位 runtime 目录之外，清理时保留。LyX 继承锁描述符，槽位会一直保留到 MCP server 和 LyX 子进程均释放该描述符。

每个槽位包含私有 runtime 和 userdir，设置独立的 `\serverpipe "$$UserDir/run/lyxserver"`，并以 `lyx --no-remote -userdir ...` 和 `QT_QPA_PLATFORM=offscreen` 启动 LyX。所有工具共享一个 LyXServer client ID 和一把异步锁。LyX 内部重启沿用同一槽位，重建 profile、管道、日志、缓存和编译临时文件，并保留导出文件与回滚快照直至会话结束。

正常退出时，server 先请求 LyX 退出，再向该 LyX 子进程的独立进程组发送 `SIGTERM`。如果该进程组在三秒宽限期结束后仍存活，则发送 `SIGKILL`。Linux 启动器会在执行 LyX 前设置父进程死亡信号，确保 MCP server 突然终止时，LyX 子进程也随之退出。正常退出会在释放锁前删除槽位内容，异常退出的残留会在该槽位下次被取得时清理。槽位数量随并发使用峰值增长。

如果 `/tmp` 使用 tmpfs，可以将 `runtime_root` 指向磁盘上的可写目录。旧版本创建的随机名称 `lyx-mcp-*` 目录应在对应实例停止后单独清理。

多个实例可以同时编辑不同文件。对于同一文件，请先保存并关闭桌面 LyX 中的缓冲区。server 会拒绝较新的 `#file.lyx#` 自动保存副本、已知的磁盘 SHA 变化以及事务期间检测到的外部修改。

## 早期设计记录

以下记录基于 LyX 2.4.4，当前支持的版本见 [README](../README.zh-CN.md#前置条件)。`lyx/` 是当时验证使用的本机源代码。

1. `lyx/src/LyX.cpp` 中长期运行的 `Server` 在 GUI event loop 路径创建。`-batch` 执行命令后退出，不能作为 FIFO 后端。本机已验证 `QT_QPA_PLATFORM=offscreen`、`--no-remote`、独立 `-userdir` 下的 hello 和 LFUN 往返。
2. `lyx/src/LyXRC.cpp` 会把 `\serverpipe` 中的 `$$UserDir` 展开为该实例的 userdir。内置最小 profile 使用 Preferences Format 38。
3. `lyx/src/Server.cpp` 的协议按换行分帧，参数不能含实际换行；hello 会注册 client，client 数量有限。一个进程使用一个长期有效的 ID，而不是每个请求换 ID。所有 LFUN 序列受全局锁保护。
4. `lyx/src/BufferView.cpp` 中 `word-find-forward` 的参数是大小写不敏感、非整词；旧 LFUN 文字说明不应作为唯一依据。先在 LyX 导出的文本中定位并消歧，再执行搜索。最终导出文本必须等于编辑计划的预期文本，否则回滚。
5. `lyx/src/LyXAction.cpp` 中 `changes-track` 是 toggle。编辑前读取文档 header，仅在 false 时切换，保存后再检查 true。快照发生在首次切换之前，以便失败时恢复原始字节；`output_changes` 不可改变。
6. `lyx/src/frontends/qt/GuiView.cpp` 的 GUI 导出路径可能异步运行。收到 `INFO` 之后还需等待新产物稳定。本机测试证明：TeX 报 `Undefined control sequence` 时，LyX 仍可能留下一个带 `%%EOF` 的 PDF。因此 PDF 除检查文件头尾，还必须找到本次生成的 TeX `.log`，排除 `!` 错误并确认 `Output written on`。普通编辑只能经 LFUN；直接写 `.lyx` 仅用于快照恢复。
7. 独立进程不代表可以安全地同时编辑同一文档。已知 SHA、较新的 autosave 和事务内 SHA 能检测一部分冲突。读取前若磁盘 SHA 已变，应强制 LyX buffer 重新载入，避免把过期 buffer 当作新内容。桌面实例未保存的内存修改仍不可见。

当前落地的顺序是：独立 runtime → FIFO 协议和生命周期 → 路径与 header 检查 → 普通文本编辑和事务 → PDF/checker gate → MCP v2 stdio 接口 → 本机集成测试。后续应分别验证多文件 master/child、Xvfb fallback、复杂 inset 与跨段编辑，不能把这些能力直接归入 V1 保证范围。

参考：[LyXServer 协议](https://wiki.lyx.org/LyX/LyXServer)、[MCP Python SDK v2](https://github.com/modelcontextprotocol/python-sdk)、[MCPServer 运行方式](https://py.sdk.modelcontextprotocol.io/run/)。
