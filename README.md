# Mini AgentOS Sandbox

一个用于学习 AgentOS 不可信代码执行链路的最小 Kubernetes Demo。

## 架构

Client -> FastAPI -> Kubernetes API -> Job/Pod -> Scheduler -> Worker kubelet
-> CRI/containerd -> OCI runtime -> Python process

Kubernetes 节点上的 CNI 负责 Pod 网络；CSI 在需要挂载持久卷时参与，本 Demo 不创建 PVC。
普通容器使用 Linux namespaces、cgroups、rootfs 等机制隔离；这不等于强安全沙箱。

## 目录

- `app/main.py`：接收代码、创建 Kubernetes Job、等待结果、读取日志
- `k8s/`：Namespace、RBAC、Deployment、Service、NetworkPolicy
- `Dockerfile`：构建 AgentOS API 镜像
- `prompt.md`：可交给 AI Coding Agent 的项目开发 Prompt
- `VERIFICATION.md`：本机 OrbStack 实测结果与待补验清单
- `FLOWCHART.md`：核心流程流程图与讲授提纲（Mermaid）

## 前置条件

- 一个可用的 Kubernetes 集群（本地可用 OrbStack、kind 或 minikube）
- kubectl 已连接集群
- Docker 或兼容镜像构建工具

使用 OrbStack 时（本机实测）：

```bash
orb config set k8s.enable true
orb start k8s          # 开启后若未立即就绪，用该命令拉起 k3s 并生成 kubeconfig
kubectl config current-context   # 期望输出 orbstack
kubectl get nodes                # 期望节点 orbstack 为 Ready
```

OrbStack 的 Kubernetes 与 Docker 共享镜像库，`docker build` 出的镜像无需 `kind load` / `minikube image load`。

## 1. 构建镜像

修改 `k8s/api-deployment.yaml` 中的 `image` 为你的镜像地址。

```bash
docker build -t mini-agentos-api:0.1 .
```

如果使用 kind：

```bash
kind load docker-image mini-agentos-api:0.1
```

如果使用 minikube：

```bash
minikube image load mini-agentos-api:0.1
```

## 2. 部署

```bash
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/rbac.yaml
kubectl apply -f k8s/network-policy.yaml
kubectl apply -f k8s/api-deployment.yaml
kubectl -n agentos get pods
```

## 3. 提交代码

```bash
kubectl -n agentos port-forward svc/agentos-api 8000:8000
```

另开终端：

```bash
curl -s http://127.0.0.1:8000/execute \
  -H 'Content-Type: application/json' \
  -d '{"code":"print(1 + 2)","timeout_seconds":10}'
```

查看 API 文档： http://127.0.0.1:8000/docs

## 4. 观察 Kubernetes 执行过程

提交任务时另开终端观察（`kubectl get` 的 `-w` 一次只能 watch 一种资源类型，不能写 `get jobs,pods -w`）：

```bash
kubectl -n agentos get pods -w
```

请求返回或 Pod 完成后，用真实名称查询（`<pod-name>` 这类占位符在 zsh 中会被当作输入重定向，导致 `parse error near '\n'`；真实名称可用 `kubectl -n agentos get jobs,pods` 获取）：

```bash
kubectl -n agentos get jobs,pods
kubectl -n agentos describe job <job-name>
kubectl -n agentos describe pod <pod-name>
kubectl -n agentos logs <pod-name>
kubectl get nodes -o wide
```

`/execute` 是同步接口，`curl` 会阻塞到任务结束；想边请求边观察，可把请求放到后台并重定向输出：

```bash
curl -s http://127.0.0.1:8000/execute \
  -H 'Content-Type: application/json' \
  -d '{"code":"print(1 + 2)","timeout_seconds":10}' > /tmp/exec_resp.json &
```

注意 Job 设置了 `ttlSecondsAfterFinished: 60`，完成后约 60 秒会自动清理。要观察完整过程，应在请求发出前先挂好 watch，或请求返回后尽快查询；需要更长观察窗口时可临时调大该值。

查看调度节点：

```bash
kubectl -n agentos get pods -o wide
```

查看 Pod 安全配置：

```bash
kubectl -n agentos get pod <pod-name> -o yaml
```

## 5. 可选：启用 gVisor

只有在集群节点已安装并配置 gVisor `runsc` RuntimeClass 后，才设置：

```yaml
sandbox:
  runtime_class_name: runsc
```

当前代码通过环境变量 `SANDBOX_RUNTIME_CLASS` 控制。默认留空，使用集群默认 OCI Runtime。
RuntimeClass 的名称必须与你集群中实际创建的 RuntimeClass 一致：

```bash
kubectl get runtimeclass
```

## 安全边界与限制

这是教学 Demo，不是生产级代码执行服务：

1. API 没有实现身份认证、租户隔离、配额、审计和速率限制。
2. 代码通过 Kubernetes Job 的 command 参数传递，有长度限制；生产环境应使用受控对象存储或短期 ConfigMap，并做好清理。
3. NetworkPolicy 是否生效取决于集群 CNI 是否支持 NetworkPolicy。
4. 本 Demo 的默认网络策略只限制 sandbox Pod 的网络，不会自动隔离 API Pod。
5. `activeDeadlineSeconds` 是 Job 层面的截止时间；API 轮询超时不代表容器一定已经立即停止。
6. 普通容器共享宿主机内核。运行真正不可信的多租户代码，应优先评估 gVisor、Kata Containers 或专门的隔离执行平台，并进行逃逸与侧信道风险评估。
7. 不要把 Docker socket、宿主机目录、ServiceAccount Token 或 Kubernetes 凭据挂载给 Sandbox Pod。
8. 不要在生产环境中允许用户指定镜像、命令、挂载、RuntimeClass 或安全上下文。

## 常见问题

- `kubectl config current-context` 报 `current-context is not set` / `kubectl get nodes` 连 `localhost:8080` 被拒：OrbStack 的 k3s 未启动，kubeconfig 未生成（`orbctl status` 显示 `Running` 只代表 VM/Docker 层在跑）。执行 `orb start k8s`，确认 `kubectl get --raw /readyz` 返回 `ok`。
- `kubectl config use-context orbstack` 报 no context：同上，context 尚未写入，先启动集群。
- `kubectl get jobs,pods -w` 报 `you may only specify a single resource type`：改为只 watch `pods`，或分开执行。
- `describe job <job-name>` 报 zsh `parse error near '\n'`：替换占位符为真实名称，不要直接粘贴尖括号。
- `jsonpath` 报 `array index out of bounds: index -1, length 0` / 后续报 `resource name may not be empty`：Job 已被 `ttlSecondsAfterFinished: 60` 清理，重新提交并在请求前挂好 watch。
- 首次抓取 Pod 时处于 `ContainerCreating`、logs 提示容器未启动：属正常时序，等 Pod `Completed` 后再取一次 logs 即可看到输出和 `Succeeded`。

## 推荐学习实验

- 改变 `requests` / `limits`，观察调度和 OOMKilled。
- 把 `timeout_seconds` 设为 2，执行 `import time; time.sleep(20)`。
- 执行 `print(open('/etc/passwd').read())`，观察容器内非 root 身份。
- 尝试创建文件，观察只读 root filesystem 的效果。
- 执行网络请求，观察 NetworkPolicy（需要支持 NetworkPolicy 的 CNI）。
- 安装 gVisor 后配置 RuntimeClass，对比普通容器与 gVisor Pod 的启动和兼容性。
