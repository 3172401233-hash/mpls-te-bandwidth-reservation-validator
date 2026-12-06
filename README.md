# MPLS-TE 带宽账本与抢占验证器

面向 MPLS-TE / RSVP-TE 场景的**离线**带宽账本（bandwidth ledger）与抢占
验证器。针对“同一条链路被多条 LSP 预留、LSP 已修改 bandwidth 但 RSVP
reservation 仍按旧值计算、高优先级 LSP 抢占后残余预留未释放”等问题，按时间片
（tick）对账并输出异常报告。

## 重要说明：不发送任何 RSVP 报文

本工具只做**账本计算与校验**，不与路由器交互、不建立任何网络连接、不发送
Path / Resv / PathTear / ResvTear 等 RSVP-TE 报文，也不会修改设备配置。
输入全部来自调用方提供的事件序列，输出为内存中的报告对象，可用于审计、
回归测试或离线排障。测试中通过 mock `socket.socket` 断言全程无套接字创建。

## 模型

每条链路维护两本账：

- **实际 RSVP 账（actual）**：链路上观察到的全部 RSVP reservation，包含重复、
  双边、过期残留等异常条目，逐条求和。
- **合法意图账（legal）**：按当前 LSP 配置应得的带宽。make-before-break 期间
  旧 path 与新 path 在共享链路上按 Shared-Explicit 风格合并，只计一次。

每个时间片对两本账做对账，输出每条链路的：

- `capacity`、`actual_reserved`、`legal_reserved`
- `available = capacity - actual_reserved`（可能为负）
- `over_reserved` / `over_amount`（实际账超过合法账的部分）

## 支持的事件

| 事件 | 含义 |
| --- | --- |
| `Setup` | 建立 LSP 并安装 RSVP reservation，可注入与配置不一致的 `rsvp_bandwidth` |
| `Modify` | 修改 bandwidth；`rsvp_bandwidth` 模拟 RSVP 实际值，`rollback=True` 模拟被拒绝的容量回退 |
| `RerouteBegin` / `RerouteEnd` | make-before-break 双边预留；支持提交失败回退、`release_old=False` 模拟旧 path 残留 |
| `Preempt` | 高优先级 LSP 抢占；`release_reservations=False` 模拟抢占后残余预留 |
| `Teardown` | 删除 LSP，可选是否释放 reservation |
| `RsvpReserve` / `RsvpRelease` / `RsvpResize` | 观察到的原始 RSVP 事件，用于故障注入 |

## 异常类型（FindingKind）

- `OVER_CAPACITY`：RSVP 预留总和超过链路物理容量
- `OVER_RESERVATION`：实际账超过合法意图账
- `DOUBLE_BOOKING`：同一 LSP 在一条链路上存在双边/重复预留（MBB 共享链路等）
- `STALE_BANDWIDTH`：LSP 已改 bandwidth，RSVP 仍按旧值预留
- `STALE_RESIDUAL`：旧 path 或已拆除 LSP 的 reservation 未释放
- `MISSING_RESERVATION`：LSP 活跃但缺少或短少 RSVP reservation
- `WRONG_PREEMPTION`：抢占优先级不合法或抢占并非必要
- `RESIDUAL_AFTER_PREEMPT`：抢占成功后 RSVP 残留未清理

## 抢占校验规则

1. 抢占方 `setup_priority`（数值越小越强）必须严格优于受害方 `hold_priority`；
2. 抢占必须**必要**：不回收受害方带宽时，抢占方在其 path 的某条链路上无法容纳；
3. 抢占后受害方 reservation 必须全部释放，否则报告残余；
4. 恢复顺序（`recovery_plan`）：setup 优先级高者先恢复，同级按带宽从大到小、
   再按 LSP id 排序。

## 快速上手

```python
from mpls_te import SimulationEngine, Setup, Modify, Preempt

engine = SimulationEngine({"A-B": 100.0, "B-C": 100.0})
reports = engine.run([
    (1, Setup("lsp-a", ("A-B", "B-C"), 60.0, setup_priority=5, hold_priority=5)),
    # 配置改成 80，但 RSVP 仍旧按 60 预留 -> MISSING_RESERVATION
    (2, Modify("lsp-a", new_bandwidth=80.0, rsvp_bandwidth=60.0)),
    (3, Setup("lsp-hi", ("A-B", "B-C"), 50.0, setup_priority=1, hold_priority=1)),
    (4, Preempt("lsp-hi", ["lsp-a"])),
])

for report in reports:
    print(report.tick, {link: r.available for link, r in report.links.items()})
    print([f.kind.value for f in report.findings])
```

## 运行测试

要求 Python 3.8.2+，仅使用标准库：

```bash
python -m unittest
```

测试覆盖：合法/非法/不必要抢占、抢占后残余、恢复顺序、make-before-break
双边预留、共享链路 SE 合并、旧 path 残留、路径切换失败回退、带宽修改的
RSVP 陈旧值、容量回退（rollback）以及全程无 socket 调用。

## 代码结构

```
mpls_te/
  model.py      # 事件、LSP 状态、reservation 与报告数据模型
  ledger.py     # 双账本维护、事件应用与每时间片对账
  validator.py  # 抢占合法性/必要性、残余检测、恢复顺序
  engine.py     # 按 tick 驱动的模拟引擎
tests/          # unittest 用例
```
