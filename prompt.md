# AI Coding Agent Prompt：实现 Mini AgentOS Sandbox

你是一名熟悉 Kubernetes、Linux 容器运行时和 Python 后端的高级工程师。请帮助我实现一个用于学习的 Mini AgentOS Sandbox。

## 一、目标

构建一个最小可运行的“不可信 Python 代码执行平台”。用户通过 HTTP 提交 Python 代码，后端使用 Kubernetes Python Client 创建一个独立 Kubernetes Job 执行代码，并返回 Job 状态和容器日志。

重点是帮助开发者理解以下调用链：

1. FastAPI 接收执行请求并校验参数。
2. FastAPI 使用 Kubernetes API 创建 batch/v1 Job。
3. kube-apiserver 校验并持久化资源状态到 etcd。
4. kube-scheduler 为尚未绑定节点的 Pod 选择节点。
5. 目标节点 kubelet 观察到 Pod 后，通过 CRI 请求 containerd。
6. containerd 配合 OCI runtime（例如 runc）创建容器。
7. CNI 为 Pod 配置网络；如果使用持久卷，CSI 负责存储挂载。
8. 容器进程执行用户代码，日志由 API 收集并返回。

## 二、技术栈

- Python 3.12
- FastAPI
- Kubernetes Python Client
- Kubernetes Job
- Dockerfile
- Kubernetes YAML

## 三、API 设计

实现：

POST /execute

请求：

{
  "code": "print(1 + 2)",
  "timeout_seconds": 10
}

响应：

{
  "job_name": "py-sandbox-xxxx",
  "phase": "Succeeded",
  "logs": "3"
}

GET /health 返回健康状态。

## 四、Job 安全配置

每次请求创建一个独立 Job，必须包含：

- restartPolicy: Never
- backoffLimit: 0
- activeDeadlineSeconds
- ttlSecondsAfterFinished
- CPU requests/limits
- Memory requests/limits
- runAsNonRoot: true
- 固定非 root UID
- allowPrivilegeEscalation: false
- readOnlyRootFilesystem: true
- capabilities.drop: ["ALL"]
- seccompProfile.type: RuntimeDefault
- automountServiceAccountToken: false
- 不挂载 Docker socket
- 不挂载宿主机敏感目录
- 不允许客户端指定镜像、命令、挂载和安全上下文

不要通过 shell 拼接用户代码。优先使用容器 command/args 数组，并说明参数长度限制和生产环境替代方案。

## 五、网络隔离

为 Sandbox Pod 配置默认拒绝入站和出站流量的 NetworkPolicy。
说明 NetworkPolicy 依赖 CNI 插件支持，不要声称所有 Kubernetes 集群默认都能实现网络隔离。

## 六、RBAC

为 API 创建独立 ServiceAccount 和最小权限 Role：
- 创建、读取 Job
- 查询 Pod
- 读取 Pod Logs

Sandbox Pod 不得使用 API 服务的 ServiceAccount。

## 七、强沙箱扩展

提供可选 RuntimeClass 配置入口，支持管理员预先安装 gVisor 后，通过环境变量指定 RuntimeClass。
不要假设 gVisor 或 Kata 已自动安装。
解释普通容器与 gVisor/Kata 在隔离边界上的差别。

## 八、交付要求

请输出：
1. 完整目录结构。
2. 每个文件的完整代码，不要省略。
3. Docker 构建命令。
4. Kubernetes 部署命令。
5. curl 测试命令。
6. kubectl 观察 Job、Pod、调度节点、事件和日志的命令。
7. 一次请求从 API 到容器进程的时序解释。
8. 普通容器、gVisor、Kata 的对比。
9. 明确列出教学 Demo 的安全限制和生产环境需要补充的措施。

代码应尽量简单、可运行、注释清晰。不要为了演示而实现复杂的自定义调度器或容器运行时。
