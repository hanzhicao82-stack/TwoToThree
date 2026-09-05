# 分布式算力网络稳定性治理计划

> 编写：Codely CLI（基于 2026-09-04/05 开发服与正式服多轮联调观察）
> 状态：评审中 · 计划基线：`d746a44`
> 范围：GPU 节点（自注册/SSH）、控制面（dev=Mac 容器 / prod=ECS）、数据面（OSS/CDN）、打印机 LAN

---

## 1. 目标与范围

把「节点↔控制面」分布式算力网络从"能跑但靠运气"提升为"可治理、可验收、自愈优先"：

1. 任何节点接入前必须通过**真实环境自检**，杜绝假能力导致的白跑。
2. 调度只信任健康节点，网络类失败自动重试并惩罚坏节点，单次抖动不整单失败。
3. 数据面大文件走 OSS/CDN 稳定通道，节点↔控制面只承担信令与命令。
4. Agent 以**后台无窗口服务**常驻并可自愈，不出弹窗、不掉线即死。
5. dev/prod 节点隔离，避免同机多 agent 抢卡/互踢；通道选择遵循"能 SSH 用 SSH"。

## 2. 网络拓扑与通道判定

```
浏览器 ─▶ 控制面(dev: 3d.6.lovesun.top→Mac容器 :8000 / prod: 8.153.36.240)
             │ 信令  ▲ 大文件数据面
             │       │
    ┌────────▼────────┴──────────┐
    │ 阿里云 OSS print-3d        │  ← 内容寻址 artifacts/ + 短时签名下载
    │ 前缀: two-to-three[/dev]   │     内网端点上传(同地域) / 公网签名
    └────────────────────────────┘
             │
   ┌─────────┴──────────┬──────────────────┐
   │ SSH 主机(首选)      │ selfreg 节点(仅NAT)│
   │  3060 LAN direct    │  4060→ECS(prod)   │
   │  scp+校验/重试       │  WS 心跳+命令通道   │
   └────────────────────┴──────────────────┘
```

| 链路 | 通道 | 判定 |
|---|---|---|
| Mac ↔ 3060 | Tailscale **direct**(同 LAN) / SSH | ✅ 最稳，dev 首选 |
| 3060 ↔ 3060 本地打印/分件 | SSH scp | ✅ LAN |
| 4060 ↔ ECS(prod) | 公网直连 :8000 | ⚠️ 需稳定出口（PulseVPN 已停） |
| 4060 ↔ Mac(dev) | Tailscale **relay hkg** | ❌ 实测抖动致任务失败，弃用 |
| 控制面 ↔ OSS | oss2 内网/公网 | ✅ 稳定，数据面主线 |
| 控制面 ↔ A1 打印机 | FTPS:990 + MQTT:8883(LAN) | ✅ LAN；启动需切片 gcode + 设备确认 |

## 3. 风险矩阵（观察事实 → 缓解 → 状态）

| # | 风险 | 观察事实 | 缓解 | 状态 |
|---|---|---|---|---|
| R1 | **假能力上报**：只查文件在不在 | 3060 权重在但缺 hy3dgen，agent 仍报 hunyuan3d=True → 派发即 ModuleNotFoundError 整单白跑 | Agent 环境自检（真 import hy3dgen/torch、真跑 blender --version、磁盘阈值），caps 由自检推导，health 分级 | ✅ `4716027` `665db77` `af453ea` |
| R2 | **调度派给假能力/坏节点** | 多次秒败 | 调度健康门禁：health=broken/磁盘<5GB 不派；失败连击≥3 停 10min | ✅ `4716027` `157ad80` |
| R3 | **网络抖动整单失败**（无重试） | 4060 relay 抖动，生成 100% 完成后回传断→任务 failed | NETWORK_RETRY 自动退避回队重派，保留 attempt/版本 | ✅ `157ad80` |
| R4 | **relay/公网通道不稳** | Mac↔4060 relay hkg、4060↔公网 wss 均抖 | 通道选择：能 SSH 用 SSH（LAN direct）；dev 弃 4060 relay；数据面走 OSS | ✅ 收敛 + 文档 |
| R5 | **大文件长传脆弱** | 产物回传/输入下发 5-30min 常被打断 | 数据面切 OSS（内容寻址+校验），信令/数据分离 | ✅ `7083c88`+设置 oss |
| R6 | **黑框/前台进程** | agent 执行任务弹控制台窗 | pythonw + CREATE_NO_WINDOW + agent_service.ps1 模板 | ✅ `3613efa` 等 |
| R7 | **agent 挂死无自愈** | agent 进程偶发退出，dev/prod 掉线 | schtasks 每分钟 watchdog（dev 3060/4060；prod 4060） | 🔶 待补 prod watchdog 文档 |
| R8 | **同机多 agent 抢卡/互踢** | 4060 dev+prod 双 agent | dev/prod 分机（dev=3060、prod=4060）；启动脚本幂等互杀 | ✅ 收敛 |
| R9 | **磁盘写爆无保护** | — | 自检 diskFree 上报 + 调度<5GB 禁派 + agent MIN_FREE_GB | ✅ |
| R10 | **打印机启动协议脆弱** | MQTT ok=true 但设备不启动 | 已走"切片 gcode.3mf + 文件 md5 + 设备确认/状态回读"正规化（见 PRINT_WORKFLOW 计划） | ✅ 外部提交 |
| R11 | **凭据与 token 泄漏面** | 脚本明文 token、dev .env 曾含 prod OSS 凭据 | env 注入 + compose 环境变量 + 密钥外置目录；文档标注最小化 | 🔶 治理项 G4 |

## 4. 已落地代码/配置对照

| 提交 | 内容 |
|---|---|
| `7083c88` | 制品内容寻址落 OSS + 签名交付 + 内网/公网端点 + 设置页存储后端配置化(auto/oss/cdn) |
| `a525620` | 监控页重新开始 + 传输/存储后端设置项 |
| `157ad80` | selfreg 网络失败 NETWORK_RETRY 自动重试 + 主机失败惩罚 |
| `b04e095` | 打印分件/3MF 导出兼容 selfreg（prepare+run） |
| `4716027` `665db77` `af453ea` | 节点真实自检 + 调度健康门禁 + SSH 深检 + websockets 懒加载 |
| `3613efa` `799d13d` `24acef4` | agent 无窗口后台化 + agent_service.ps1 模板 |
| `4622d58` | 打印上色引导 |
| 外部(zhaojun) `814d469`…`d746a44` | 打印切片文件流程/设备确认/验收工具 |

## 5. 本计划落地项（本次执行）

| # | 动作 | 产出 | 验收 |
|---|---|---|---|
| T1 | 编写本治理计划 | `design/NETWORK_STABILITY_GOVERNANCE_PLAN.md` | 文档齐备、风险有主 |
| T2 | 节点健康验收脚本 | `scripts/verify_agent_health.py`：对 base 逐个主机做探测/深检，输出 JSON；broken/离线→非零退出 | 脚本跑通并返回结构化结果 |
| T3 | 调度健康门禁回归 | `tests/test_scheduler_health_gate.py`：broken/磁盘不足/惩罚不派 | pytest 通过 |
| T4 | 全量自测闭环 | `pytest tests/` + `npm run build` | 全绿 |
| T5 | 提交 | 单 commit 聚合 T1-T4 | 提交说明覆盖 |

## 6. 运维规范（治理落地为常例）

1. **节点准入**：新机器先跑 `server.agent` 环境自检（或 SSH 深检），health=ok 才入调度；degraded 需明确缺失项后再启用。
2. **通道选择**：有 SSH 直连（LAN/固定 IP）一律注册 SSH 主机；仅 NAT/CGNAT 机器用 selfreg。
3. **Agent 运行**：统一 `deploy/gpu-node/agent_service.ps1`（pythonw 无窗 + 日志落盘），建议 schtasks 每分钟托管自愈；每机单 agent、dev/prod 分机。
4. **数据面**：大文件传输固定 OSS（生产强制），dev 同策略以对齐行为；浏览器下载走短时签名。
5. **发布验收**：部署后运行 `scripts/verify_*`（健康/打印/网络）作为发布门槛；失败即回滚。
6. **故障复盘**：任何任务失败先看 error_code 分类（NETWORK_RETRY/TRANSFER_FAILED/COMPUTE_FAILED…）再定位，禁止"重试碰运气"。

## 7. 验收标准

- [x] Agent 上报 caps 由真实自检推导（3060 缺 2mv 权重即 degraded，不再误报 hunyuan3dMultiview）。
- [x] SSH 3060 深检 17s 全真通过（hy3dgen import、blender --version 5.2.1）。
- [x] SSH 通道端到端：dev 单图任务 job_3acbeaf1c5234cc6 completed（hunyuan3d）。
- [x] 网络失败自动重试 + 失败惩罚有单测覆盖（test_network_retry）。
- [ ] 3060 完成 hy3dgen 环境补齐后 health=ok（待 3060 加 2mv 权重/或单图足够）— 见附注。
- [x] pytest 全量、前端构建通过。
- [x] 全部提交入库（printworld-all）。

> 附注（3060 现状）：3060 单图 hunyuan3d + blender 均通过自检且已完成一条真实任务；2mv 因缺
> `Hunyuan3D-2mv-model-v2` 权重呈 degraded（调度不会派 2mv 到它）。补齐该权重即可 health=ok，
> 属可选增强，不影响单图/打印链路。

## 8. 回滚方式

本计划为文档 + 验收脚本 + 测试，无运行行为变更；如需回滚删除：
`git revert <本计划提交>`（仅删脚本/测试/文档，不影响已合并的功能提交）。
生产功能改动（自检/门禁/重试/无窗）均有独立提交，可单独 revert。
