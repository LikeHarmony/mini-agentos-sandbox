# 核心流程图

配合 `VERIFICATION.md` 使用：图 1 看完整调用链，图 2 看分支与异常，图 3 看 `kubectl get pods -w` 的状态变化，最后是适合白板讲授的简化版。

## 图 1：完整调用链（时序图）

```mermaid
sequenceDiagram
    autonumber
    actor C as 客户端
    participant API as FastAPI Pod<br/>ServiceAccount agentos-api
    participant APIS as kube-apiserver / etcd
    participant JC as Job Controller
    participant SCH as kube-scheduler
    participant KUB as kubelet / CRI<br/>containerd → OCI runtime
    participant SB as Sandbox Pod<br/>UID 10001 / 只读根文件系统
    participant TTL as TTL Controller

    C->>API: POST /execute<br/>{code, timeout_seconds}
    API->>API: Pydantic 参数校验<br/>build_job(): 安全上下文 / 资源限额 / 超时 / TTL
    API->>APIS: create_namespaced_job(namespace=agentos)<br/>RBAC: Role agentos-api
    APIS->>APIS: 校验并持久化 Job 到 etcd
    APIS-->>JC: 观察到新 Job
    JC->>APIS: 创建 Pod（py-sandbox-xxxx-xxxxx）
    Note over SB: 标签 app=agentos-sandbox<br/>命中 NetworkPolicy 默认拒绝入站/出站
    APIS-->>SCH: 未绑定节点的 Pod
    SCH->>APIS: 将 Pod 绑定到节点 orbstack
    APIS-->>KUB: 节点上的 Pod 分配到本机
    KUB->>KUB: 创建沙箱与容器<br/>镜像 python:3.12-alpine（IfNotPresent）
    KUB->>SB: 启动 python -I -c "code"<br/>非 root / drop ALL / seccomp / 只读根文件系统
    loop API 每 0.5 秒轮询，最长 timeout_seconds + 8 秒
        API->>APIS: read_namespaced_job 读取 Job 状态
        API->>APIS: list_namespaced_pod 列出 Pod
    end
    SB-->>KUB: Python 进程退出
    KUB->>APIS: 更新 Pod 状态 Completed / Error
    APIS-->>API: Job 状态 Succeeded / Failed
    API->>APIS: read_namespaced_pod_log 读取容器日志
    API-->>C: ExecuteResponse {job_name, phase, logs, message}
    Note over APIS,TTL: Job 完成后约 60 秒<br/>TTL Controller 删除 Job 与 Pod
```

要点：

- **API Pod 使用 ServiceAccount `agentos-api`**，Role 只授予 `jobs` 的 `create/get`、`pods` 的 `get/list`、`pods/log` 的 `get`。
- **Sandbox Pod 不挂载 ServiceAccount Token**（`automountServiceAccountToken: false`），避免用户代码拿到集群凭据。
- **API 同步轮询**：客户端请求会一直等到 Job 成功、失败或轮询超时后才返回。
- **清理**：`ttlSecondsAfterFinished: 60` 到期自动删除 Job/Pod，这也是请求后很快查不到资源的原因。

## 图 2：分支与异常（流程图）

```mermaid
flowchart TD
    A["客户端 POST /execute"] --> B["FastAPI 参数校验<br/>code 1~8000 字符<br/>timeout 1~60 秒"]
    B -.->|参数不合法| X["返回 422 校验错误"]
    B --> C["组装 batch/v1 Job<br/>backoffLimit=0<br/>activeDeadlineSeconds=timeout_seconds<br/>ttlSecondsAfterFinished=60"]
    C --> D["调用 Kubernetes API 创建 Job<br/>Namespace: agentos<br/>SA: agentos-api"]
    D -.->|RBAC 不足或 API 异常| Y["返回 502 Kubernetes API error"]
    D --> E["Job Controller 创建 Pod"]
    E --> F["kube-scheduler 绑定到节点 orbstack"]
    F --> G["kubelet → CRI → containerd → OCI runtime<br/>创建沙箱和容器"]
    G --> H{"容器内执行<br/>python -I -c code"}
    H -->|退出码 0| I["Pod: Completed<br/>Job: Succeeded"]
    H -->|退出码非 0| J["Pod: Error<br/>Job: Failed"]
    H -->|超过 activeDeadlineSeconds| K["Job 被终止<br/>Pod：Failed / DeadlineExceeded"]
    I --> L["API 读取 Pod 日志"]
    J --> L
    K --> L
    L --> M["返回 ExecuteResponse<br/>{job_name, phase, logs, message}"]
    M --> N["60 秒后 TTL Controller<br/>删除 Job 和 Pod"]
```

补充说明：

- 如果 API 的轮询窗口（`timeout_seconds + 8` 秒）先到期但 Job 还没有终态，响应中的 `phase` 可能是 `Running` / `Pending` 等非终态，并附带 `message`，此时**不代表容器已经停止**。
- 容器还在创建时读取日志可能失败，返回 `(暂时无法读取日志：...)`，属正常时序。

## 图 3：`kubectl get pods -w` 状态流转

```mermaid
stateDiagram-v2
    [*] --> Pending: Job Controller 创建 Pod
    Pending --> ContainerCreating: scheduler 绑定节点，kubelet 开始创建容器
    ContainerCreating --> Running: 容器启动，执行 python -I -c
    Running --> Completed: 退出码 0
    Running --> Error: 退出码非 0
    Running --> Failed: 超时被终止
    Pending --> Failed: 调度失败或创建失败
    ContainerCreating --> Failed: 拉镜像或启动容器失败
    Completed --> [*]: 约 60 秒后随 Job 被 TTL 清理
    Error --> [*]: 约 60 秒后随 Job 被 TTL 清理
    Failed --> [*]: 约 60 秒后随 Job 被 TTL 清理
```

实测观察到的正常路径：

```text
Pending → ContainerCreating → Running → Completed
```

- `Completed` 时 `READY` 显示 `0/1` 是正常现象（`restartPolicy: Never`，容器结束后不再重启）。
- watch 会因 Pod 状态更新重复打印同一终态，不代表重复执行。
- `AGE` 只有秒级粒度，不能据此精确拆分调度、创建容器、执行各自的耗时。

## 白板简化版（讲授时手绘）

```text
客户端
  │ POST /execute {code, timeout_seconds}
  ▼
FastAPI（API Pod，SA: agentos-api）
  │ 校验参数 + 组装 Job 安全配置
  ▼
kube-apiserver / etcd ──▶ Job Controller ──▶ 创建 Pod
                                              │
                                              ▼
                                   kube-scheduler 绑定节点 orbstack
                                              │
                                              ▼
                              kubelet → containerd → OCI runtime
                                              │
                                              ▼
                            Sandbox Pod：python -I -c "code"
                            （UID 10001 / 只读根文件系统 /
                              drop ALL / seccomp RuntimeDefault）
                                              │
                              ┌───────────────┴───────────────┐
                              ▼                               ▼
                        退出码 0：Completed            非 0 或超时：Error / Failed
                              │                               │
                              └───────────────┬───────────────┘
                                              ▼
                         API 读取 Pod 日志，返回 {phase, logs}
                                              │
                                              ▼
                              60 秒后 TTL 清理 Job / Pod
```

## 讲授提纲

1. **入口**：客户端把代码和超时时间提交给 FastAPI，Pydantic 做参数校验。
2. **创建资源**：FastAPI 以 `agentos-api` ServiceAccount 身份调用 Kubernetes API 创建 `batch/v1` Job。
3. **控制面接力**：Job Controller 创建 Pod，scheduler 将 Pod 分配到节点，kube-apiserver/etcd 记录状态。
4. **节点执行**：kubelet 通过 CRI 调用 containerd，由 OCI runtime 按安全上下文启动容器，执行 `python -I -c`。
5. **结果回传**：FastAPI 轮询 Job/Pod 状态，读取日志并返回 `phase` 和 `logs`。
6. **清理**：TTL Controller 在任务完成约 60 秒后删除 Job/Pod。
7. **安全边界**：沙箱 Pod 不挂载 ServiceAccount Token，受限安全上下文 + NetworkPolicy 默认拒绝；但普通容器共享宿主机内核，本次实测也未验证 NetworkPolicy/只读文件系统等策略的实际拦截效果（见 `VERIFICATION.md`）。
