import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from kubernetes import client, config
from kubernetes.client.rest import ApiException

APP_NAMESPACE = os.getenv("JOB_NAMESPACE", "agentos")
RUNNER_IMAGE = os.getenv("RUNNER_IMAGE", "python:3.12-alpine")
RUNTIME_CLASS = os.getenv("SANDBOX_RUNTIME_CLASS", "").strip() or None

app = FastAPI(title="Mini AgentOS Sandbox", version="0.1.0")


class ExecuteRequest(BaseModel):
    code: str = Field(min_length=1, max_length=8000)
    timeout_seconds: int = Field(default=10, ge=1, le=60)


class ExecuteResponse(BaseModel):
    job_name: str
    phase: str
    logs: str = ""
    message: Optional[str] = None


def kube_clients():
    try:
        config.load_incluster_config()
    except config.ConfigException:
        # 便于在本机运行 API 做开发调试；集群内运行时使用 Pod ServiceAccount。
        config.load_kube_config()
    return client.BatchV1Api(), client.CoreV1Api()


def safe_job_name() -> str:
    suffix = uuid.uuid4().hex[:10]
    return f"py-sandbox-{suffix}"


def build_job(code: str, timeout_seconds: int) -> client.V1Job:
    name = safe_job_name()

    container = client.V1Container(
        name="runner",
        image=RUNNER_IMAGE,
        image_pull_policy="IfNotPresent",
        # 使用 argv 数组传参，不拼接 shell 命令，避免 shell 注入。
        command=["python", "-I", "-c", code],
        security_context=client.V1SecurityContext(
            run_as_non_root=True,
            run_as_user=10001,
            allow_privilege_escalation=False,
            read_only_root_filesystem=True,
            capabilities=client.V1Capabilities(drop=["ALL"]),
            seccomp_profile=client.V1SeccompProfile(type="RuntimeDefault"),
        ),
        resources=client.V1ResourceRequirements(
            requests={"cpu": "100m", "memory": "64Mi"},
            limits={"cpu": "500m", "memory": "128Mi"},
        ),
    )

    pod_spec = client.V1PodSpec(
        restart_policy="Never",
        automount_service_account_token=False,
        containers=[container],
        security_context=client.V1PodSecurityContext(
            run_as_non_root=True,
            run_as_user=10001,
            run_as_group=10001,
            seccomp_profile=client.V1SeccompProfile(type="RuntimeDefault"),
        ),
    )
    if RUNTIME_CLASS:
        pod_spec.runtime_class_name = RUNTIME_CLASS

    pod_template = client.V1PodTemplateSpec(
        metadata=client.V1ObjectMeta(
            labels={"app": "agentos-sandbox", "sandbox-job": name}
        ),
        spec=pod_spec,
    )

    job_spec = client.V1JobSpec(
        backoff_limit=0,
        active_deadline_seconds=timeout_seconds,
        ttl_seconds_after_finished=60,
        template=pod_template,
    )

    return client.V1Job(
        api_version="batch/v1",
        kind="Job",
        metadata=client.V1ObjectMeta(
            name=name,
            namespace=APP_NAMESPACE,
            labels={"app": "agentos-sandbox"},
        ),
        spec=job_spec,
    )


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/execute", response_model=ExecuteResponse)
def execute(request: ExecuteRequest):
    batch_api, core_api = kube_clients()
    job = build_job(request.code, request.timeout_seconds)
    job_name = job.metadata.name

    try:
        batch_api.create_namespaced_job(namespace=APP_NAMESPACE, body=job)
    except ApiException as exc:
        raise HTTPException(status_code=502, detail=f"Kubernetes API error: {exc.reason}")

    # 教学版轮询。生产环境建议使用 watch、异步任务状态和独立结果存储。
    deadline = time.monotonic() + request.timeout_seconds + 8
    phase = "Running"
    pod_name = None

    while time.monotonic() < deadline:
        try:
            current = batch_api.read_namespaced_job(name=job_name, namespace=APP_NAMESPACE)
            status = current.status
            if status.succeeded:
                phase = "Succeeded"
                break
            if status.failed:
                phase = "Failed"
                break

            pods = core_api.list_namespaced_pod(
                namespace=APP_NAMESPACE,
                label_selector=f"sandbox-job={job_name}",
            ).items
            if pods:
                pod_name = pods[0].metadata.name
                pod_phase = pods[0].status.phase
                if pod_phase:
                    phase = pod_phase
        except ApiException:
            phase = "Unknown"
            break
        time.sleep(0.5)

    if pod_name is None:
        try:
            pods = core_api.list_namespaced_pod(
                namespace=APP_NAMESPACE,
                label_selector=f"sandbox-job={job_name}",
            ).items
            if pods:
                pod_name = pods[0].metadata.name
        except ApiException:
            pass

    logs = ""
    if pod_name:
        try:
            logs = core_api.read_namespaced_pod_log(
                name=pod_name,
                namespace=APP_NAMESPACE,
                container="runner",
                tail_lines=200,
            )
        except ApiException as exc:
            logs = f"(暂时无法读取日志：{exc.reason})"

    message = None
    if phase not in ("Succeeded", "Failed"):
        message = "任务仍在运行或等待调度；请使用 job_name 查询集群状态。"

    return ExecuteResponse(
        job_name=job_name,
        phase=phase,
        logs=logs,
        message=message,
    )
