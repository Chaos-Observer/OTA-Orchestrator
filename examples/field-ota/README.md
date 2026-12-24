# 五类现场 OTA 实例

`build_instances.py` 把 `E:\备份\OTA版本档资料` 转换为五类可审查、可迁移的 OTA 实例。它只复制版本档并生成清单，不会运行资料中的 `install.sh`、Python 脚本或 ELF 程序。

```powershell
python examples/field-ota/build_instances.py `
  --source 'E:\备份\OTA版本档资料' `
  --output dist/field-ota `
  --devices 1 `
  --run
```

生成结果包括 `config/instances/`、`config/manifests/`、`config/archives/`、五类共享的模拟适配器、`field-profile.json` 和 `rehearsal-report.json`。`--run` 只调用标准输入/输出模拟适配器，验证建单、设备任务、阶段回传、验收、关闭和审计链。

## 五类抽象

| 实例 | 设备类型 | 设备参数 | 当前资料状态 |
|---|---|---|---|
| `field-glove-can` | `mcu_firmware` | `can0/can1`、TX/RX ID | 有 `install.sh`，脚本把版本号写死，需改成由上下文传入 |
| `field-gripper-uart` | `mcu_firmware` | 串口、波特率、Ymodem | 有 Python 业务脚本，需加 stdin/stdout 适配层 |
| `field-puppeteer-deb` | `linux_package` | SSH 主机、dpkg、服务名 | 只有 deb，缺安装适配脚本，标记 `production_adapter_ready: false` |
| `field-glove-usb` | `mcu_firmware` | DFU VID/PID、应用地址 | 有 Python 业务脚本，需加 stdin/stdout 适配层 |
| `field-aiplc-network` | `network_bundle` | 主机、协议、端口 | 有若干二进制和命令说明，缺完整网络适配脚本，标记 `production_adapter_ready: false` |

核心框架不识别这些传输细节。它只接收实例参数和统一的程序回传。真实接入时将 `script_ref.script_dir` 替换为现场适配器目录，适配器负责把 JSON 上下文转换为原有业务命令，并把结果转换回 JSON。真实适配器必须先在隔离设备上通过 `ota script-selftest` 和 `ota instance-check`。

## 级联归属

资料中的建议层级是一级节点承载 CAN、UART、DEB，二级节点承载 USB、网口。生成器不把 SSH 凭据写入配置。节点连接信息应在工作空间或受控传输层配置，设备目标参数中的 `host`、`port`、串口号需要现场确认后再启用。


The generated profile reports `production_adapter_ready: false` for all five categories. It also reports `simulation_adapter_ready: true` for the shared contract-only rehearsal runner. These fields intentionally keep simulation evidence separate from production adapter qualification.
