from __future__ import annotations

import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Protocol

from app.config import Settings
from app.domain.models import ArchitecturePlanPack, DeploymentRun, DeploymentRunRequest, DeploymentStep, utc_now
from app.runtime.store import SessionStore


class ExecutionProvider(Protocol):
    name: str

    async def execute(
        self,
        request: DeploymentRunRequest,
        plan_pack: ArchitecturePlanPack,
        existing_run: DeploymentRun | None = None,
    ) -> DeploymentRun: ...


class UnsupportedExecutionProvider:
    def __init__(self, name: str, summary: str) -> None:
        self.name = name
        self._summary = summary

    async def execute(
        self,
        request: DeploymentRunRequest,
        plan_pack: ArchitecturePlanPack,
        existing_run: DeploymentRun | None = None,
    ) -> DeploymentRun:
        now = utc_now()
        run_id = existing_run.id if existing_run else uuid.uuid4().hex
        return DeploymentRun(
            id=run_id,
            session_id=request.session_id,
            provider=self.name,
            mode=request.mode,
            status="unsupported",
            summary=self._summary,
            target_regions=request.target_regions or list(plan_pack.blueprint.regions),
            approval_required=False,
            created_at=existing_run.created_at if existing_run else now,
            updated_at=now,
            steps=[
                DeploymentStep(
                    name="provider-check",
                    status="failed",
                    detail=self._summary,
                    started_at=now,
                    completed_at=now,
                )
            ],
            logs=[self._summary],
            artifacts=dict(existing_run.artifacts) if existing_run else {},
        )


class AwsExecutionProvider:
    name = "aws"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _workspace(self, run_id: str) -> Path:
        if self._settings.deployment_workdir:
            base = Path(self._settings.deployment_workdir)
        else:
            base = Path(tempfile.gettempdir()) / "autocloud-execution"
        workspace = base / run_id
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace

    def _existing_workspace(self, run: DeploymentRun) -> Path | None:
        workspace_hint = run.artifacts.get("workspace")
        if not workspace_hint:
            return None
        return Path(workspace_hint)

    def _write_bundle(self, workspace: Path, plan_pack: ArchitecturePlanPack) -> dict[str, str]:
        for terraform_file in plan_pack.terraform_draft.files:
            target = workspace / terraform_file.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(terraform_file.content, encoding="utf-8")
        workflow_target = workspace / plan_pack.deployment_plan.workflow_path
        workflow_target.parent.mkdir(parents=True, exist_ok=True)
        workflow_target.write_text(plan_pack.deployment_plan.workflow_yaml, encoding="utf-8")
        placeholder = workspace / "placeholder.zip"
        if not placeholder.exists():
            placeholder.write_bytes(b"placeholder")
        return {
            "workspace": str(workspace),
            "terraformRoot": str(workspace),
            "workflowPath": str(workflow_target),
        }

    def _run_command(self, command: list[str], cwd: Path) -> tuple[bool, str]:
        completed = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
        output = "\n".join(part for part in [completed.stdout.strip(), completed.stderr.strip()] if part).strip()
        return completed.returncode == 0, output or "command completed without output"

    @staticmethod
    def _replace_or_append_step(run: DeploymentRun, step: DeploymentStep) -> None:
        for index, existing_step in enumerate(run.steps):
            if existing_step.name == step.name:
                run.steps[index] = step
                return
        run.steps.append(step)

    async def execute(
        self,
        request: DeploymentRunRequest,
        plan_pack: ArchitecturePlanPack,
        existing_run: DeploymentRun | None = None,
    ) -> DeploymentRun:
        now = utc_now()
        if existing_run:
            run = existing_run
            run.mode = request.mode
            run.status = "running"
            run.summary = "Approval received. Continuing Terraform apply from the prepared workspace."
            run.target_regions = request.target_regions or run.target_regions or list(plan_pack.blueprint.regions)
            run.approval_required = False
            workspace = self._existing_workspace(run)
            if not workspace or not workspace.exists():
                run.status = "awaiting-input"
                run.summary = "The prepared deployment workspace is missing. Preview the deployment again to rebuild it before you retry apply."
                self._replace_or_append_step(
                    run,
                    DeploymentStep(
                        name="approval-gate",
                        status="awaiting-input",
                        detail="The previously prepared Terraform workspace could not be found, so the apply step is paused until a fresh preview is prepared.",
                        started_at=now,
                        completed_at=utc_now(),
                    ),
                )
                run.logs.append("Approval was received, but the execution workspace is missing. Re-run preview deployment to prepare a fresh workspace before applying again.")
                run.updated_at = utc_now()
                return run
            self._replace_or_append_step(
                run,
                DeploymentStep(
                    name="approval-gate",
                    status="completed",
                    detail="Operator approval received. Terraform apply is continuing in the prepared workspace.",
                    started_at=now,
                    completed_at=utc_now(),
                ),
            )
            run.logs.append(f"Approval token accepted. Resuming Terraform apply in workspace {workspace}.")
        else:
            run = DeploymentRun(
                id=uuid.uuid4().hex,
                session_id=request.session_id,
                provider=self.name,
                mode=request.mode,
                status="running",
                summary="Preparing AWS deployment workspace.",
                target_regions=request.target_regions or list(plan_pack.blueprint.regions),
                approval_required=False,
                created_at=now,
                updated_at=now,
            )
            workspace = self._workspace(run.id)
            run.artifacts = self._write_bundle(workspace, plan_pack)
            run.steps.append(
                DeploymentStep(
                    name="materialize-bundle",
                    status="completed",
                    detail="Terraform bundle and workflow draft were materialized for execution.",
                    started_at=now,
                    completed_at=utc_now(),
                )
            )
            run.logs.append(f"Execution workspace prepared at {workspace}.")

            terraform = shutil.which("terraform")
            if not terraform:
                run.status = "awaiting-input"
                run.summary = "Terraform CLI is missing on the execution host. Install it, then preview the deployment again."
                run.steps.append(
                    DeploymentStep(
                        name="terraform-cli",
                        status="failed",
                        detail="Terraform CLI was not found on the execution host.",
                        started_at=utc_now(),
                        completed_at=utc_now(),
                    )
                )
                run.logs.append("Terraform CLI not found on PATH.")
                run.logs.append("Install Terraform on this machine. On Windows, the fastest path is: winget install Hashicorp.Terraform")
                run.logs.append("After installation, restart the terminal or desktop app so terraform is available on PATH, then run terraform version to confirm.")
                run.logs.append("Once Terraform is available, return to the deployment screen and preview the deployment again.")
                run.updated_at = utc_now()
                return run

            init_started = utc_now()
            init_ok, init_output = self._run_command([terraform, "init", "-backend=false"], workspace)
            run.steps.append(
                DeploymentStep(
                    name="terraform-init",
                    status="completed" if init_ok else "failed",
                    detail="Terraform init completed." if init_ok else "Terraform init failed.",
                    command="terraform init -backend=false",
                    started_at=init_started,
                    completed_at=utc_now(),
                )
            )
            run.logs.append(init_output)
            if not init_ok:
                run.status = "awaiting-input"
                run.summary = "Terraform init failed during deployment preparation. Review the error, fix it, and then preview again."
                run.updated_at = utc_now()
                return run

            validate_started = utc_now()
            validate_ok, validate_output = self._run_command([terraform, "validate"], workspace)
            run.steps.append(
                DeploymentStep(
                    name="terraform-validate",
                    status="completed" if validate_ok else "failed",
                    detail="Terraform validate completed." if validate_ok else "Terraform validate failed.",
                    command="terraform validate",
                    started_at=validate_started,
                    completed_at=utc_now(),
                )
            )
            run.logs.append(validate_output)
            if not validate_ok:
                run.status = "awaiting-input"
                run.summary = "Terraform validation failed during execution. Review the validation error, fix it, and then preview again."
                run.updated_at = utc_now()
                return run

            plan_started = utc_now()
            plan_ok, plan_output = self._run_command(
                [terraform, "plan", "-input=false", "-lock=false", "-refresh=false"],
                workspace,
            )
            run.steps.append(
                DeploymentStep(
                    name="terraform-plan",
                    status="completed" if plan_ok else "failed",
                    detail="Terraform plan completed." if plan_ok else "Terraform plan failed.",
                    command="terraform plan -input=false -lock=false -refresh=false",
                    started_at=plan_started,
                    completed_at=utc_now(),
                )
            )
            run.logs.append(plan_output)
            if not plan_ok:
                run.status = "awaiting-input"
                run.summary = "Terraform plan failed during execution. Review the planning error, fix it, and then preview again."
                run.updated_at = utc_now()
                return run

        if request.mode != "apply":
            run.status = "completed"
            run.summary = "Terraform plan completed successfully. Execution remained in non-mutating plan mode."
            run.updated_at = utc_now()
            return run

        terraform = shutil.which("terraform")
        if not terraform:
            run.status = "awaiting-input"
            run.summary = "Terraform CLI is not available on the execution host. Install it, then retry the deployment."
            self._replace_or_append_step(
                run,
                DeploymentStep(
                    name="terraform-cli",
                    status="failed",
                    detail="Terraform CLI was not found on the execution host while preparing to apply changes.",
                    started_at=utc_now(),
                    completed_at=utc_now(),
                ),
            )
            run.logs.append("Terraform CLI not found on PATH while preparing the apply step.")
            run.logs.append("Install Terraform on this machine, restart the platform host, and then retry the deployment approval.")
            run.updated_at = utc_now()
            return run

        if not self._settings.allow_cloud_mutation:
            run.status = "awaiting-input"
            run.summary = "Terraform plan is ready, but platform-controlled AWS writes are still disabled."
            run.approval_required = False
            self._replace_or_append_step(
                run,
                DeploymentStep(
                    name="approval-gate",
                    status="awaiting-input",
                    detail="Cloud mutation is disabled in platform settings, so the apply step is paused until platform writes are enabled.",
                    started_at=utc_now(),
                    completed_at=utc_now(),
                ),
            )
            run.logs.append("ALLOW_CLOUD_MUTATION is false; apply was not executed.")
            run.logs.append("Enable ALLOW_CLOUD_MUTATION=true in the platform .env file, restart the backend, and then retry the apply step.")
            run.updated_at = utc_now()
            return run

        if not request.approval_token:
            run.status = "awaiting-approval"
            run.summary = "Terraform plan is ready. Waiting for your approval before AWS changes continue."
            run.approval_required = True
            self._replace_or_append_step(
                run,
                DeploymentStep(
                    name="approval-gate",
                    status="awaiting-input",
                    detail="The deployment is paused at Terraform apply until an operator approves AWS changes.",
                    started_at=utc_now(),
                    completed_at=None,
                ),
            )
            run.logs.append("Apply paused at the approval gate because no approval token was supplied.")
            run.logs.append("Approve the deployment from the platform workspace to continue the prepared Terraform apply step.")
            run.updated_at = utc_now()
            return run

        apply_started = utc_now()
        apply_ok, apply_output = self._run_command([terraform, "apply", "-auto-approve"], workspace)
        self._replace_or_append_step(
            run,
            DeploymentStep(
                name="terraform-apply",
                status="completed" if apply_ok else "failed",
                detail="Terraform apply completed." if apply_ok else "Terraform apply failed.",
                command="terraform apply -auto-approve",
                started_at=apply_started,
                completed_at=utc_now(),
            )
        )
        run.logs.append(apply_output)
        if not apply_ok:
            run.logs.append("The apply step is paused until you fix the issue above and retry the deployment from this workspace.")
        run.status = "completed" if apply_ok else "awaiting-input"
        run.summary = (
            "Terraform apply completed successfully."
            if apply_ok
            else "Terraform apply failed. Review the execution evidence, fix the issue, and then retry the deployment."
        )
        run.updated_at = utc_now()
        return run


class DeploymentExecutionService:
    def __init__(self, settings: Settings, store: SessionStore) -> None:
        self._settings = settings
        self._store = store
        self._providers: dict[str, ExecutionProvider] = {
            "aws": AwsExecutionProvider(settings),
            "gcp": UnsupportedExecutionProvider(
                "gcp",
                "GCP execution is not implemented yet. The provider abstraction exists, but only AWS is executable in this phase.",
            ),
            "azure": UnsupportedExecutionProvider(
                "azure",
                "Azure execution is not implemented yet. The provider abstraction exists, but only AWS is executable in this phase.",
            ),
        }

    async def execute(self, request: DeploymentRunRequest) -> DeploymentRun:
        session = await self._store.get_session(request.session_id)
        if not session or not session.plan_pack:
            raise KeyError(request.session_id)
        provider_name = (request.provider or session.plan_pack.blueprint.provider or self._settings.deployment_provider).lower()
        provider = self._providers.get(provider_name, UnsupportedExecutionProvider(provider_name, f"Provider '{provider_name}' is not registered."))
        existing_run: DeploymentRun | None = None
        if request.resume_run_id:
            existing_run = await self._store.get_deployment_run(request.resume_run_id)
            if not existing_run:
                raise ValueError("The deployment waiting for approval could not be found. Refresh the deployment page and try again.")
            if existing_run.session_id != request.session_id:
                raise ValueError("The selected approval run does not belong to this deployment session.")
            if existing_run.provider != provider_name:
                raise ValueError("The selected approval run uses a different deployment provider.")
            if existing_run.status != "awaiting-approval":
                raise ValueError("Only deployment runs that are waiting for approval can be resumed.")
            if request.mode != "apply":
                raise ValueError("Approval resume is only supported for apply mode.")
            if not request.approval_token:
                raise ValueError("An approval token is required before the apply step can resume.")
        run = await provider.execute(request, session.plan_pack, existing_run)
        return await self._store.save_deployment_run(run)

    async def get_run(self, run_id: str) -> DeploymentRun | None:
        return await self._store.get_deployment_run(run_id)

    async def list_runs(self, session_id: str | None = None) -> list[DeploymentRun]:
        return await self._store.list_deployment_runs(session_id)
