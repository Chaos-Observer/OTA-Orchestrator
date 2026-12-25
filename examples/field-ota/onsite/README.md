# 现场五类实例

这个目录把设备协议留在现场程序中，框架只负责编排和协议 2.0 回执。默认提供三种模式。

- live 使用 inspect_device.py 读取已安装版本，所有 verify_installed 都是只读核验
- delivery 使用 stage_release.py 校验制品、原子发布版本目录和 current.json 指针
- deb-lab 使用 deb_lab.py 在 ARM64 bubblewrap 隔离根中执行 dpkg，不访问宿主服务和内核

## 生成配置

从资料根目录生成现场配置。live 需要一份不入库的 targets YAML，填写已确认的接口、串口和资源。

    python examples/field-ota/onsite/prepare_nodes.py --source <材料目录> --output <live目录> --targets <私有targets.yaml>
    python examples/field-ota/onsite/prepare_nodes.py --source <材料目录> --output <delivery目录> --delivery
    python examples/field-ota/onsite/prepare_nodes.py --source <材料目录> --output <deb-lab目录> --deb-lab

把生成目录复制到 Linux 节点时要保留工具的可执行位。不能保留时，在节点上执行下面的修复命令，再运行 `workspace check`：

    find <workspace>/config/scripts -path '*/tools/*' -type f -exec chmod 700 {} +

targets.example.yaml 只提供字段和安全占位符。不要把真实账号、令牌、序列号、私有 IP 或串口身份提交到仓库。

## 现场程序契约

程序通过 stdin 接收一个 JSON 对象，通过 stdout 返回一个 JSON 对象。返回必须包含 task_id、operation_id、protocol_version、timestamp、nonce 和 status。终态成功还必须返回 current_version 和 self_accept_result.passed。框架不会解释 CAN、UART、USB、DEB 或网络协议。

## Web

现场 Web 通常由另一台运维机器访问。推荐使用下面的启动脚本绑定现场节点的可达地址，并把工作空间令牌放在文件中。

    ssh -L 8767:127.0.0.1:<web端口> <现场用户>@<现场主机>

浏览器打开 http://127.0.0.1:8767。首次请求会显示令牌登录框。令牌位于现场用户有权读取的 <工作空间>/web.token，只存当前浏览器标签页。不要把令牌放进命令历史或截图。

公开 API 只有 /api/ota/...。/api/health 等旧路径应返回 404。写服务必须显式启用 writable，并且仍需要 Bearer token。

## 验收顺序

1. workspace check --home <workspace>
2. GET /api/ota/health 和 GET /api/ota/workspace
3. GET /api/ota/devices 查看活跃状态
4. POST /api/ota/devices/probe 只做现场版本读取
5. POST /api/ota/runs/preview 检查目标、清单和策略
6. 只对已审核的现场程序提交 POST /api/ota/runs
7. 级联使用 campaign/preview、轮询 campaign?group=...，确认 READY 后才 campaign/confirm
8. 检查运行单终态、任务 execution.data、级联消息和 audit
9. 现场结束后停止本次 transient units

探测结果的 result=ok 表示观测已写入。online=false 仍是离线结果。busy、changed、expired 和 failed 都不能当作在线成功。设备版本不在同一命名域时返回 version_comparable=false，清单中的 version_matches 会保持 null。

## 安全边界

本示例不会对真实设备刷写固件。CAN 无回包、USB 版本高于档案、DEB 宿主版本不一致和网口版本映射未确认时都会拒绝。要接入真实刷写，必须单独审核每类设备的 precheck、stage/apply、verify、failure 和 rollback 入口。

deb_lab.py 仅用于 ARM64 的隔离验收。它使用 --unshare-all、无网络、独立 dpkg 数据库和只读宿主 libc。禁止把该流程改成宿主 dpkg -i。


## 标准脚本集接口

业务协议由脚本集实现，编排器只负责调度、并发、租约、重试、回执校验和级联聚合。推荐在 script.yaml 中声明 commands，每个逻辑入口都可以指向独立脚本或可执行文件：

~~~yaml
protocol_version: "2.0"
workflow:
  switch: [verify_installed, stage, apply, verify]
commands:
  verify_installed:
    file: inspect_device.py
    args: ["--entry", "verify_installed", "--port", "\${parameters.port}"]
    env:
      OTA_DEVICE_ID: "\${device_id}"
  apply:
    file: vendor_loader
    args: ["--device", "\${device_id}", "--artifact-dir", "\${artifact_dir}"]
~~~

参数以数组传递，编排器不经过 shell。支持的变量包括 device_id、instance_id、target_version、artifact_dir、work_dir 和 parameters.<name>。任何未解析变量都会在执行前拒绝。脚本从 stdin 读取统一 JSON 请求，从 stdout 返回统一 JSON 回执。真实设备协议、厂商工具和刷写动作都放在脚本或可执行文件中。

capabilities 仍可用于只需要一个文件、没有参数的入口。新脚本集优先使用 commands，文件摘要和命令定义会一起写入运行快照，迁移实例时可以复现同一套入口。

## CAN 示例范围

targets.example.yaml 只保留一个 glove-left 示例。确认第二个控制器的接口、地址和资源后，再复制该条目。当前现场验证只读取版本和链路状态，没有执行 CAN 刷写，也不能把双 CAN 视为已支持能力。

## 从另一台机器访问 Web

现场 Web 默认监听 0.0.0.0，因此可以由同网段机器访问。建议使用：

~~~bash
python examples/field-ota/onsite/serve_web.py <workspace> 28741 --host 0.0.0.0
~~~

脚本从 <workspace>/web.token 读取令牌，令牌不会出现在进程参数中。生产环境应放在 HTTPS 反向代理后。临时运维可以使用 SSH 隧道：

~~~bash
ssh -L 8767:127.0.0.1:28741 <field-user>@<field-host>
~~~

浏览器访问 http://127.0.0.1:8767/ 后输入令牌。远程直连必须携带 Authorization: Bearer <token>，未认证的 /api/ota/... 请求返回 401。


## CAN 只读探针的现场约束

CAN 示例使用 `can1`、`tx_id: 18` 和 `rx_id: 18`。真实设备在 `0x012` 上回应版本请求，资料目录中的旧 `mcu_version` 二进制与当前源码和现场报文不一致，因此脚本集改用自带的 `tools/can_probe.py`。探针只发送停止周期上报帧和版本查询帧，不发送 `OTA_FUNC_START`、固件包或任何刷写命令，也不会修改 `/opt/mcu/ota.log`。协议细节见 [CAN_PROTOCOL.md](CAN_PROTOCOL.md)。

部署前先在目标节点检查 `ip -details link show can1` 和 `candump -L can1`。现场 `can0` 处于 `ERROR-PASSIVE` 时不能据此判断设备无响应，也不能把它加入已验证目标。


## 一次性调取任意级联层级设备信息

运维页面的“级联探测”会创建一次只读探测请求。请求从当前节点沿级联同步链路逐级下发，每个节点只探测自己的启用设备，然后返回按节点聚合的结果。它不会创建 OTA 切换单，也不会发送刷写命令。

API 用法如下。

```bash
TOKEN=$(cat <workspace>/web.token)
curl -sS -X POST \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"scope":"all","timeout_sec":30,"operator":"ops"}' \
  http://<root-host>:<web-port>/api/ota/cascade/devices/probe
```

返回中的 `request_id` 可以查询一次性结果。

```bash
curl -sS -H "Authorization: Bearer $TOKEN" \
  'http://<root-host>:<web-port>/api/ota/cascade/devices/probe?request_id=<request-id>'
```

`scope` 支持 `all`，也支持按 `node_ids`、绝对 `levels`、`instance_ids` 和 `device_ids` 筛选。返回 `tree` 是节点聚合列表，节点的 `path` 从本次请求根节点开始并以当前节点结束。每个节点包含设备版本、在线状态、版本匹配结果、探针结果和设备属性。`status` 为 `complete` 时表示所有已连接的直属下级都返回了结果，`pending_children` 表示仍在等待的直属下级。超时后结果仍保留，状态会标为 `timeout`，已经收到的节点结果不会丢失。
