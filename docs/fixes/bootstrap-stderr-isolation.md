# 工作区启动失败：私有生命周期通道被 stderr 污染

## 现象

设备日志中，工作区启动在引擎加载阶段失败：

```text
Rejected private report frame: [codex-bootstrap] loading runtime modules
Malformed private lifecycle report
java.lang.IllegalStateException: Native session refused or stopped ... transportFailed:true
native_session_unavailable
Native owner exited without cleanup; retiring Android runtime process group
```

## 根因

`AppNativeSpawn.launch()` 在 fork 后把四个管道映射为固定 fd：

```text
fd 0 = stdin
fd 1 = stdout
fd 2 = report   (私有生命周期协议)
fd 3 = control
```

Python bootstrap 的 `report()` 直接 `os.write(2, ...)`，C 侧 `refuse()` 也写 fd 2。但 fd 2 同时是整个进程及子进程的 stderr。引擎加载时打印的 `[codex-bootstrap] loading runtime modules` 因此进入协议管道，被 `SessionState.report()` 的严格解析器拒绝，观察线程退出，owner 被保留，App 随后杀掉 `:runtime` 进程组。

## 修复原则

不放宽协议校验；把协议从 stderr 上挪走，把 stderr 还给诊断输出。

- 复制 fd 2 为独立的 close-on-exec 协议描述符；
- 将 fd 2 重定向到应用私有日志（无法打开时退回 `/dev/null`）；
- `report()` 改为写该协议描述符；
- 在导入任何运行时模块之前完成切换。
