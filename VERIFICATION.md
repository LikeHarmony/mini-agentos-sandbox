# 验证结果

验证日期：2026-12-24

## 结论摘要

- **核心执行链路已跑通**：`/execute` 请求触发了 Kubernetes Job，Job 创建 Pod，Pod 经历 `Pending → ContainerCreating → Running → Completed`，说明 API → Kubernetes API → Job/Pod → 调度 → kubelet → 容器运行时 → Python 进程这条链路可工作。
- **安全边界尚未完成验证**：现有记录证明安全配置（非 root、只读根文件系统、drop ALL、seccomp）没有阻碍正常执行，但不等于证明了这些限制和 NetworkPolicy 在实际运行时生效。
- **部分证据仍需补齐**：容器输出 `3`、HTTP 响应中的 `phase: Succeeded`、TTL 自动清理现象，未包含在本次 watch 输出截取中，需要补验后才能作为完整闭环证据。
- 本次验证符合项目“最小可运行教学 Demo”的初衷，但不足以证明它是安全沙箱，更不是生产级隔离。

## 环境与部署状态

| 检查项 | 结果 |
| --- | --- |
| 集群 | OrbStack Kubernetes（k3s） |
| `kubectl config current-context` | `orbstack` |
| 节点 | `orbstack`，`Ready`，`v1.36.5+orb1` |
| kubectl 版本 | Client `v1.38.0`，Server `v1.36.5+orb1`（存在版本偏斜警告，可正常使用） |
| API 镜像 | `mini-agentos-api:0.1` |
| API Pod | `agentos-api-55574858bc-cqx5s`，`1/1 Running` |
| API Service | `agentos-api`，ClusterIP `192.168.194.204:8000` |
| ServiceAccount | `agentos-api`（及 namespace 默认 `default`） |
| RBAC | Role / RoleBinding `agentos-api` 已创建 |
| NetworkPolicy | `sandbox-default-deny`，selector `app=agentos-sandbox` 已创建 |

## 执行链路观察记录

### Watch 输出

终端 C 执行：

```bash
kubectl -n agentos get pods -w
```

观察到：

```text
NAME                           READY   STATUS    RESTARTS   AGE
agentos-api-55574858bc-cqx5s   1/1     Running   0          15m
py-sandbox-8410ec568e-rbr2t    0/1     Pending   0          0s
py-sandbox-8410ec568e-rbr2t    0/1     Pending   0          0s
py-sandbox-8410ec568e-rbr2t    0/1     ContainerCreating   0          1s
py-sandbox-8410ec568e-rbr2t    0/1     ContainerCreating   0          1s
py-sandbox-8410ec568e-rbr2t    1/1     Running             0          1s
py-sandbox-8410ec568e-rbr2t    0/1     Completed           0          2s
py-sandbox-8410ec568e-rbr2t    0/1     Completed           0          4s
py-sandbox-8410ec568e-rbr2t    0/1     Completed           0          5s
py-sandbox-8410ec568e-rbr2t    0/1     Completed           0          6s
```

### Job / Pod 配置快照

| 项目 | 值 |
| --- | --- |
| Job | `py-sandbox-8410ec568e` |
| Pod | `py-sandbox-8410ec568e-rbr2t` |
| 镜像 | `python:3.12-alpine` |
| 命令 | `python -I -c "print(1 + 2)"` |
| `ttlSecondsAfterFinished` | `60` |
| `activeDeadlineSeconds` | `10s` |
| `backoffLimit` | `0` |
| `restartPolicy` | `Never` |
| requests / limits | `100m / 64Mi`、`500m / 128Mi` |
| 安全配置 | `runAsNonRoot: true`、`runAsUser: 10001`、`readOnlyRootFilesystem: true`、`allowPrivilegeEscalation: false`、`capabilities.drop: [ALL]`、`seccompProfile: RuntimeDefault`、`automountServiceAccountToken: false` |

Pod 首次抓取时处于 `ContainerCreating`，describe 事件显示已 `Scheduled`、镜像已 `Pulled`（镜像在本地已存在）；此时读取 logs 报容器尚未启动，属于正常时序。

## 逐项解读

| 观察到的现象 | 能说明什么 | 证明边界 |
| --- | --- | --- |
| `Pending` | Pod 已创建，等待调度或容器创建 | 不能仅凭这一行判断调度耗时 |
| `ContainerCreating` | kubelet 开始创建容器；本地已有镜像，因此很快 | 不能证明镜像来自本地仓库还是已缓存镜像 |
| `Running` | 容器已启动，`python -I -c ...` 开始执行 | 尚未证明代码输出内容 |
| `Completed` | 容器主进程正常退出，退出码为 0 | 未直接展示 stdout；需读取 logs 确认输出 `3` |
| `READY 0/1` 且 `Completed` | 容器已结束且 `restartPolicy: Never`，不再重启 | 正常现象，不是故障 |
| 多行重复 `Completed` | watch 在 Pod 状态/metadata 更新时重复推送同一终态 | 不代表重复执行 |
| `AGE` 约 2 秒到 `Completed` | 该次执行从创建到结束约 2 秒 | 无法精确拆分调度、拉镜像、启动、执行各自耗时 |

## 与项目初衷的对照

| 项目目标 | 当前证据 | 状态 |
| --- | --- | --- |
| FastAPI 接收请求并校验参数 | 已发起 `/execute` 并成功创建 Job | 部分验证（请求/响应原文待补） |
| FastAPI 调用 Kubernetes API 创建 Job | 观察到 `py-sandbox-8410ec568e` Job 与对应 Pod | 已观察 |
| kube-apiserver 校验并持久化资源 | Job、Pod、RBAC、NetworkPolicy 均已创建并可查询 | 已观察 |
| kube-scheduler 为 Pod 选择节点 | describe Events 出现 `Scheduled`；`get pods -o wide` 应显示节点 `orbstack` | 部分验证（watch 本身不显示节点） |
| kubelet → CRI/containerd → OCI runtime → Python 进程 | Pod 从 `ContainerCreating` 进入 `Running` 并 `Completed` | 已观察（底层运行时细节需节点侧验证） |
| 返回 Job 状态和容器日志 | Job/Pod 配置已抓取；日志和最终 `phase` 需在 Pod 完成后补抓 | 待补验 |
| Job 安全配置 | Pod YAML 中安全字段齐全，且未阻碍执行 | 仅证明配置存在且可运行，未证明运行时限制生效 |
| 网络隔离（NetworkPolicy） | YAML 已创建 | 未验证实际生效 |
| RBAC 最小权限 | Role/RoleBinding 已创建 | 未做越权/缺权负向验证 |
| 可选 gVisor RuntimeClass | 未安装/未配置 `runsc` | 未验证（可选扩展） |
| `ttlSecondsAfterFinished` 清理 | Watch 截取到 `Completed` 6s 为止；此前出现查询 Job 为空 | 推断成立，建议补看删除事件 |
| 超时与失败路径 | 当前仅验证正常执行 `print(1 + 2)` | 未验证 |

## 对既有结论的校正

1. **“完整执行链路已跑通”成立，但需区分证据层级**：watch 直接证明的是 Pod 生命周期；FastAPI 创建 Job、scheduler 调度、日志回传需要结合 API 响应、Job describe 和 logs 才能闭环。
2. **“代码真的被执行了”目前可证明到“容器正常退出”**：`Completed` 说明进程退出码为 0；要证明 `print(1 + 2)` 输出 `3`，还需在 Pod 完成前抓到 logs，或从 `/execute` 响应中的 `logs` 字段确认。
3. **“调度 <1s / 创建容器 ~1s / 执行 <1s”属于近似估算**：watch 的 `AGE` 只有 1 秒粒度，且行间存在重复推送，不能据此做精确分阶段耗时结论。
4. **“TTL 清理机制在工作”是合理推断，非本段 watch 直接证明**：watch 输出只到 `Completed 6s`，未展示 Pod 在 60s 后被删除。此前 `get jobs` 返回空、jsonpath 越界可作为旁证。
5. **“安全隔离配置没有阻碍执行”成立；“隔离有效”尚未证明**：普通容器共享宿主机内核，NetworkPolicy 依赖 CNI，且 `allowPrivilegeEscalation`、`readOnlyRootFilesystem`、非 root 身份等都需要专门实验验证。

## 待补验清单

```bash
# 1. 确认代码输出与最终 phase（请求后尽快抓，或请求前挂 watch）
kubectl -n agentos get pods -w
curl -s http://127.0.0.1:8000/execute \
  -H 'Content-Type: application/json' \
  -d '{"code":"print(1 + 2)","timeout_seconds":10}'

# 2. Pod 完成后读取日志
kubectl -n agentos logs <pod-name>

# 3. 验证非 root 身份与只读根文件系统
curl -s http://127.0.0.1:8000/execute \
  -H 'Content-Type: application/json' \
  -d '{"code":"import os; print(os.getuid())"}'
curl -s http://127.0.0.1:8000/execute \
  -H 'Content-Type: application/json' \
  -d '{"code":"open(\"/tmp/x\",\"w\").write(\"hi\")"}'

# 4. 验证超时与失败路径
curl -s http://127.0.0.1:8000/execute \
  -H 'Content-Type: application/json' \
  -d '{"code":"import time; time.sleep(20)","timeout_seconds":2}'

# 5. 验证 NetworkPolicy 是否生效（以 CNI 实际支持为准）
curl -s http://127.0.0.1:8000/execute \
  -H 'Content-Type: application/json' \
  -d '{"code":"import urllib.request; print(urllib.request.urlopen(\"https://example.com\", timeout=3).status)","timeout_seconds":8}'

# 6. 观察 TTL 清理
kubectl -n agentos get pods -w
```

## 最终判断

本次验证证明了该项目作为“最小 Kubernetes 沙箱执行链路教学 Demo”的主流程可用：请求能创建受控 Job，Pod 能在安全上下文约束下启动、运行并正常完成。它**尚未**证明安全隔离策略实际生效，也尚未完成失败路径、日志回传和可选 gVisor 扩展的验证。后续应完成“待补验清单”，再据此判断安全边界是否符合预期。
