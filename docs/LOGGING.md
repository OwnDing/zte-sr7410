# 有限日志与持久诊断

用于处理长时间运行时标准输出日志不断占用 `/var` RAM 的风险，以及保留间歇性断网前的数值指标。日志增长风险的修复不等于已经证明或解决某一台设备的断网根因。

## 容量与空间保护

| 内容 | 位置 | 每份上限 | 最多份数 | 数据总上限 |
| --- | --- | --- | --- | --- |
| Larktun 标准输出与错误 | `/var/sr7410-larktun/daemon.log`、`.1` | 128 KiB | 2 | 256 KiB |
| SSH 标准输出与错误 | `/var/sr7410-ssh/ssh.log`、`.1` | 32 KiB | 2 | 64 KiB |
| 持久数值诊断 | `/Plugin/sr7410-larktun/diagnostics/metrics.log`、`.1` | 64 KiB | 2 | 128 KiB |

轮转在写入前按字节检查；超长单行会截断。重新启动不增加归档编号，只保留当前文件和 `.1`。既有超限旧日志会在日志写入器启动时清空，所以维护工具先在电脑保存原日志。直接手动替换脚本前也应自行备份。

诊断数据之外只有一个小的归属标记和本项目脚本；文件系统元数据也有少量开销。诊断每 300 秒采样一次，默认保留最近约数天，实际时长取决于记录长度。写入前要求 `/Plugin` 至少有 4352 KiB 可用空间，为数据及元数据保留余量；低于该阈值便暂停写入，之后每个采样周期重新检查。它不能限制其他软件的磁盘占用。

程序在 RAM 中的解压副本不是日志，仍需要原来的空间。其他系统组件和 Larktun 自带日志机制不计入上述两个标准输出日志的上限。

## 记录内容与隐私

诊断只保存 ASCII 数值，每条记录包括：

| 字段 | 含义 |
| --- | --- |
| `v` | 记录格式版本，当前为 1 |
| `t`、`up` | 设备 Unix 时间及启动后秒数；校时前以 `up` 为参考 |
| `avail` | MemAvailable，KiB |
| `unrec`、`slab` | 不可回收 Slab、总 Slab，KiB |
| `cpu`、`idle` | 全 CPU 累计时间及空闲/I/O 等待时间；相邻记录作差计算负载 |
| `load` | 1 分钟平均负载 |
| `rss`、`threads` | Larktund RSS（KiB）及线程数；进程未运行时为 0 |
| `log` | 当前 daemon.log 的字节数 |
| `varfree`、`flashfree` | `/var`、`/Plugin` 可用空间，KiB |
| `ct` | 连接跟踪条目数 |

不读取配置 XML、密码、密钥、账号、节点列表、MAC、SSID 或流量内容。原始运行日志仍可能含节点信息，和纯数值诊断不同，不能直接贴到公开 Issue。

持久诊断目录权限为 0700，数据文件为 0600。进程锁和 PID 位于 `/var`，重启后自动消失，已有数值记录会继续保留。诊断失败或闪存空间不足不会停止 Larktun。没有自动重启路由器、杀进程释放内存或清理其他软件文件的逻辑。

## 已有安装升级

新安装自动使用有限日志并启动诊断。**仅 git pull 不会更改路由器上的既有脚本。** 通过局域网连接，并准备好已解锁的 SSH 私钥后运行：

```bash
python scripts/update_logging.py --client-dir private/ssh
```

维护工具会：

1. 要求当前连接到路由器的 LAN SSH，且 Larktun 正在 Running。
2. 在电脑 `private/maintenance/` 的新目录保存原脚本、偏好、原始节点状态、身份字段、Serve 配置和原日志；状态备份包含私密身份材料，不能上传。这些私有备份不进入 Git。
3. 上传并语法检查新脚本，只替换本项目启动、日志及诊断脚本。二进制、状态文件、主机密钥、客户端公钥、认证方式和开机入口不替换。
4. 短暂重启 Larktun 和 SSH 监听进程，保留原端口和监听地址；不重启路由器或无线服务。
5. 核对节点身份、全部偏好和 Serve 配置及诊断进程；脚本应用失败会尝试回退，应用后状态校验失败会启动回退。回退也可能失败，工具不会把它宣称为成功；回退失败或未能确认完成时保留 RAM 暂存及电脑备份供排查。

新安装版和最初试装版的目录不同。只有确认设备仍是原始 `/Plugin/larktun` 布局时，才能显式使用：

```bash
python scripts/update_logging.py --legacy --ssh-alias my-router
```

`my-router` 是用户自己配置并固定主机密钥的 LAN SSH 别名。该模式只识别原始脚本的已知启动尾部，保留原环境、PTY、监听和认证参数；无法识别启动尾部时会拒绝修改。不要用普通安装命令覆盖已安装目录。

维护前至少需要 4.5 MiB 可用闪存。备份保存在电脑，路由器不保留一整套额外安装包或旧程序。失败时先查看电脑备份的 `deployment.json`、`apply.log` 和原脚本，勿直接删除未知锁、运行库链接或状态文件。

## 查看、停止与导出

```bash
python scripts/larktun_tool.py diagnostics-status
python scripts/larktun_tool.py diagnostics-export --output-dir private/diagnostics-check
```

导出目录必须不存在。导出最多读取两份各 64 KiB 的数值文件，并检查字段和数值格式；不导出原始日志或完整状态。旧文件在 `metrics.log.1`，最新文件是 `metrics.log`，跨重启时 `up` 会归零。

```bash
python scripts/larktun_tool.py diagnostics-stop
python scripts/larktun_tool.py diagnostics-start
```

停止 Larktun 本身不会停止诊断，便于对照观察；诊断记录此时 `rss=0`。再次运行 Larktun 启动脚本会确保诊断运行；完整卸载会先停止诊断，再删除本工具的数据目录。

原始试装布局可通过自己的可信 SSH 执行 `/Plugin/larktun/diagnostics.sh status`，或读取该目录 `diagnostics/` 下的两份数值文件；通用管理 CLI 的默认路径仍是整理版目录。

## 实现与验证边界

`run-logged.sh` 将前台服务交给 `log-writer.sh`，PID 文件保存真实服务 PID，而不是日志读取进程。服务退出时发送仅本次管道识别的结束标记，读取器退出并释放锁；这也覆盖旧 SSH 会话仍持有标准错误管道的情况。停止脚本等待日志管理进程清理。没有依赖 `mkfifo`、`tail`、`logrotate` 或新下载的日志守护程序。

容量、UTF-8 字节计数、超长行、坏路径/符号链接、并发写入、真实 PID、低空间暂停及升级回退使用合成数据测试。另在原厂 BusyBox 的临时目录验证日志轮转、前台进程 PID 和诊断启停。短期测试不能代替数周稳定性观察；发生故障后需要读取最后一段持久诊断，再判断内存、内核分配或存储是否异常。
