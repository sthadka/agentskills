# Containers & Infrastructure-as-Code Checklist Module

Apply when `Dockerfile`, `docker-compose*.yml`, Kubernetes/Helm manifests, Terraform (`.tf`), or deployment configs are present.

| ID | Check | Default Severity |
|----|-------|-----------------|
| OPS1 | Container least privilege: non-root `USER`, minimal base image (distroless/alpine/slim), read-only root filesystem where feasible, no unnecessary debug/shell tools in runtime image | High |
| OPS2 | No secrets baked into image layers, build args (`ARG`), Helm defaults, or committed Terraform state/tfvars | Critical |
| OPS3 | Multi-stage Dockerfile separates build toolchain/credentials from runtime stage; `.dockerignore` excludes `.git`, `.env`, local caches, and secrets | Medium |
| OPS4 | Base images, Helm charts, Terraform providers, and CI actions pinned to immutable versions/digests (not floating `:latest`) | Medium |
| OPS5 | Runtime resource limits & probes: CPU/memory requests & limits, liveness/readiness probes, and termination grace period align with app graceful shutdown | Medium |
| OPS6 | Network & IAM least privilege: no overly broad security groups (`0.0.0.0/0` on internal ports) or wildcard IAM roles (`*` on actions/resources) | High |
