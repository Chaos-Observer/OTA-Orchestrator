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

targets.example.yaml 只提供字段和安全占位符。不要把真实账号、令牌、序列号、私有 IP 或串口身份提交到仓库。

## 现场程序契约

程序通过 stdin 接收一个 JSON 对象，通过 stdout 返回一个 JSON 对象。返回必须包含 task_id、operation_id、protocol_version、timestamp、nonce 和 status。终态成功还必须返回 current_version 和 self_accept_result.passed。框架不会解释 CAN、UART、USB、DEB 或网络协议。

## Web

服务建议绑定 127.0.0.1，并从 SSH 建本地隧道。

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
