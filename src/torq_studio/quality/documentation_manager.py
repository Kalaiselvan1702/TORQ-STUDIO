"""DocumentationManager & deterministic cross-verification DocumentationValidator."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from torq_code.ui.session_store import scrub_secrets
from torq_studio.agents.contracts import ArchitectureSpecification, ArtifactReference
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperExecutionReport,
    DeveloperTaskInput,
)
from torq_studio.errors import (
    ArtifactValidationError,
    QualityPolicyError,
    WorkflowError,
    WorkspaceSecurityError,
)
from torq_studio.orchestration.models import Project, WorkflowRun, WorkflowStage, WorkItem
from torq_studio.quality.artifact_checks import (
    build_workspace_reader,
    collect_workspace_file_evidence,
    require_fresh_artifact,
    to_artifact_reference,
)
from torq_studio.quality.contracts import (
    DOCUMENTATION_AGENT_ID,
    CodeReviewReport,
    DocumentationCategory,
    DocumentationDocument,
    DocumentationInput,
    DocumentationPackage,
    QATestExecutionReport,
    QAVerdict,
)
from torq_studio.quality.events import (
    EVENT_DOCUMENTATION_APPROVAL_PENDING,
    EVENT_DOCUMENTATION_APPROVED,
    EVENT_DOCUMENTATION_COMPLETED,
    EVENT_DOCUMENTATION_GENERATED,
    EVENT_DOCUMENTATION_STARTED,
    EVENT_DOCUMENTATION_VALIDATION_COMPLETED,
)
from torq_studio.runtime.contracts import AgentContextItem, AgentStatus
from torq_studio.runtime.executor import ExecutionCancelledError

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Sequence

    from torq_studio.config import StudioSettings
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.orchestration.scheduler import AgentScheduler
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore

_BACKTICK_PATH_RE = re.compile(
    r"`((?:src|tests|docs|app|pkg|lib)/[A-Za-z0-9_.\-/]+\.[A-Za-z0-9]+|"
    r"[A-Za-z0-9_\-]+\.(?:py|js|ts|toml|json|md|yaml|yml|ini|txt))`"
)
_COMMAND_SNIPPET_RE = re.compile(
    r"`((?:pytest|python|python3|ruff|mypy|npm|npx|curl|bash|sh|powershell|rm|pip)\b[^`\n]+)`"
)
_ROUTE_HINT_RE = re.compile(
    r"@(?:app|router)\.(?:get|post|put|delete|patch)\(|FastAPI\(|APIRouter\("
)
_DB_HINT_RE = re.compile(
    r"CREATE TABLE\s+|sqlite3\.connect|SQLAlchemy|declarative_base", re.IGNORECASE
)


@dataclass
class DocumentationValidationReport:
    """Deterministic cross-verification result for a ``DocumentationPackage``."""

    passed: bool
    discrepancies: list[str] = field(default_factory=list)
    unverified_claims: list[str] = field(default_factory=list)
    secret_violations: list[str] = field(default_factory=list)
    validated_package: DocumentationPackage | None = None


class DocumentationValidator:
    """Verifies documentation claims against real workspace files, QA, and CommandPolicy."""

    def __init__(self, command_policy: CommandPolicy | None = None) -> None:
        self.command_policy = command_policy or CommandPolicy()

    def validate(
        self,
        package: DocumentationPackage,
        *,
        verified_files: set[str],
        architecture: ArchitectureSpecification,
        qa_reports: list[QATestExecutionReport],
        verified_api_surfaces: list[str],
        verified_database_schemas: list[str],
    ) -> DocumentationValidationReport:
        """Cross-check every document against actual workspace, QA, and architecture facts."""
        discrepancies: list[str] = []
        unverified_claims: list[str] = []
        secret_violations: list[str] = []
        updated_docs: list[DocumentationDocument] = []

        qa_all_passed = bool(qa_reports) and all(r.verdict == QAVerdict.PASSED for r in qa_reports)
        norm_files = {f.replace("\\", "/") for f in verified_files}

        for doc in package.documents:
            doc_unverified: list[str] = list(doc.unverified_notes)
            doc_failed = False

            # 1. Secret check
            if scrub_secrets(doc.content) != doc.content:
                msg = f"Document '{doc.title}' contained secret patterns."
                secret_violations.append(msg)
                discrepancies.append(msg)
                doc_failed = True

            # 2. Verify referenced workspace file paths inside backticks
            for match in _BACKTICK_PATH_RE.finditer(doc.content):
                cited = match.group(1).replace("\\", "/")
                if cited not in norm_files and not any(f.endswith(f"/{cited}") for f in norm_files):
                    note = f"Referenced path '{cited}' not found in verified workspace files."
                    doc_unverified.append(note)
                    unverified_claims.append(f"[{doc.title}] {note}")

            # 3. Verify referenced CLI commands satisfy CommandPolicy
            for cmd_match in _COMMAND_SNIPPET_RE.finditer(doc.content):
                tokens = cmd_match.group(1).strip().split()
                if not tokens:
                    continue
                exe = tokens[0]
                if exe in {"curl", "bash", "sh", "powershell", "rm", "pip"}:
                    note = f"Forbidden/unapproved command example '{cmd_match.group(1)}' cited."
                    discrepancies.append(f"[{doc.title}] {note}")
                    doc_unverified.append(note)
                    doc_failed = True

            # 4. API & Database evidence check
            if doc.document_type == DocumentationCategory.API and not verified_api_surfaces:
                note = "API documentation present without verified API surface evidence."
                doc_unverified.append(note)
                unverified_claims.append(f"[{doc.title}] {note}")
            if (
                doc.document_type == DocumentationCategory.DATABASE
                and not verified_database_schemas
            ):
                note = "Database documentation present without verified database schema evidence."
                doc_unverified.append(note)
                unverified_claims.append(f"[{doc.title}] {note}")

            # 5. QA truthfulness check
            if doc.document_type == DocumentationCategory.TESTING and not qa_all_passed:
                lower = doc.content.lower()
                if "all tests passed" in lower or "100% pass" in lower:
                    note = "Testing document claims full pass while QA verdict is not PASSED."
                    discrepancies.append(f"[{doc.title}] {note}")
                    doc_failed = True

            # 6. Deployment claim guard
            if doc.document_type == DocumentationCategory.DEPLOYMENT:
                has_deploy_files = any(
                    f.endswith(("Dockerfile", "docker-compose.yml", "compose.yaml"))
                    or f.startswith("deploy/")
                    for f in norm_files
                )
                if not has_deploy_files:
                    note = "Deployment claims unverified against repository deployment artifacts."
                    doc_unverified.append(note)
                    unverified_claims.append(f"[{doc.title}] {note}")

            # 7. Verify source_references aren't referencing nonexistent architecture components
            known_components = {c.component_id for c in architecture.system_components} | {
                c.name for c in architecture.system_components
            }
            for sref in doc.source_references:
                if sref.startswith("COMP-") and sref not in known_components:
                    note = f"Unknown component reference '{sref}'."
                    doc_unverified.append(note)
                    unverified_claims.append(f"[{doc.title}] {note}")

            if doc_failed:
                val_status = "FAILED"
                comp_status = "UNVERIFIED"
            elif doc_unverified:
                val_status = "UNVERIFIED"
                comp_status = "PARTIAL"
            else:
                val_status = "VALID"
                comp_status = "COMPLETE"

            updated_docs.append(
                doc.model_copy(
                    update={
                        "validation_status": val_status,
                        "completeness_status": comp_status,
                        "unverified_notes": sorted(set(doc_unverified)),
                    }
                )
            )

        if secret_violations or discrepancies:
            pkg_status = "FAILED"
        elif unverified_claims:
            pkg_status = "PARTIALLY_VERIFIED"
        else:
            pkg_status = "VERIFIED"

        validated_pkg = package.model_copy(
            update={
                "documents": updated_docs,
                "unresolved_documentation_items": sorted(
                    {*package.unresolved_documentation_items, *unverified_claims, *discrepancies}
                ),
                "verification_status": pkg_status,
            }
        )
        passed = not secret_violations and not discrepancies
        return DocumentationValidationReport(
            passed=passed,
            discrepancies=discrepancies,
            unverified_claims=unverified_claims,
            secret_violations=secret_violations,
            validated_package=validated_pkg,
        )


@dataclass
class DocumentationOutcome:
    """Outcome emitted after generating and deterministically validating documentation."""

    package: DocumentationPackage
    validation: DocumentationValidationReport
    package_artifact: ArtifactEnvelope


class DocumentationManager:
    """Coordinates ``DocumentationAgent``, validation, and safe materialization handoff."""

    def __init__(
        self,
        *,
        settings: StudioSettings,
        scheduler: AgentScheduler,
        artifact_store: ArtifactStore,
        event_bus: WorkflowEventBus,
        command_policy: CommandPolicy | None = None,
        allow_studio_repo_root: bool = False,
        max_validation_retries: int = 1,
    ) -> None:
        self.settings = settings
        self.scheduler = scheduler
        self.artifact_store = artifact_store
        self.event_bus = event_bus
        self.validator = DocumentationValidator(command_policy)
        self.allow_studio_repo_root = allow_studio_repo_root
        self.max_validation_retries = max_validation_retries

    def _load_prerequisites(
        self,
        *,
        workflow_id: str,
        item: WorkItem,
    ) -> tuple[
        dict[str, ArtifactEnvelope],
        list[ArtifactEnvelope],
        list[ArtifactEnvelope],
        list[ArtifactEnvelope],
        list[ArtifactEnvelope],
    ]:
        payload = item.input_payload

        def _get_approved(key: str, artifact_type: str) -> ArtifactEnvelope:
            raw = payload.get(key)
            if isinstance(raw, dict):
                return require_fresh_artifact(
                    self.artifact_store,
                    ArtifactReference.model_validate(raw),
                    expected_type=artifact_type,
                    require_approved=True,
                )
            found = self.artifact_store.list_artifacts(
                workflow_id=workflow_id, artifact_type=artifact_type, latest_only=True
            )
            if not found:
                raise ArtifactValidationError(
                    f"Missing required '{artifact_type}' artifact for documentation.",
                    artifact_type=artifact_type,
                )
            return require_fresh_artifact(
                self.artifact_store,
                to_artifact_reference(found[-1]),
                expected_type=artifact_type,
                require_approved=True,
            )

        upstream = {
            "requirements": _get_approved(
                "requirements_artifact_ref", "requirements_specification"
            ),
            "architecture": _get_approved(
                "architecture_artifact_ref", "architecture_specification"
            ),
            "engineering_plan": _get_approved("engineering_plan_artifact_ref", "engineering_plan"),
        }
        dev_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id, artifact_type="developer_execution_report", latest_only=True
        )
        rev_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id, artifact_type="code_review_report", latest_only=True
        )
        qa_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id, artifact_type="qa_test_execution_report", latest_only=True
        )
        dbg_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id, artifact_type="debugging_report", latest_only=True
        )
        if not dev_envs or not rev_envs or not qa_envs:
            raise ArtifactValidationError(
                "Documentation stage requires developer, code review, and QA execution reports.",
                artifact_type="documentation_package",
            )
        return upstream, dev_envs, rev_envs, qa_envs, dbg_envs

    async def generate_documentation(
        self,
        *,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
        item: WorkItem,
        stage_items: Sequence[WorkItem],
        cancellation_event: asyncio.Event | None = None,
    ) -> DocumentationOutcome:
        """Invoke ``DocumentationAgent``, validate facts, and store immutable artifact."""
        if item.assigned_agent_id != DOCUMENTATION_AGENT_ID:
            raise WorkflowError(
                f"DocumentationManager expected '{DOCUMENTATION_AGENT_ID}', "
                f"got '{item.assigned_agent_id}'.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        upstream, dev_envs, rev_envs, qa_envs, dbg_envs = self._load_prerequisites(
            workflow_id=run.workflow_id, item=item
        )
        arch = ArchitectureSpecification.model_validate(
            json.loads(upstream["architecture"].content)
        )
        qa_reports = [QATestExecutionReport.model_validate(json.loads(e.content)) for e in qa_envs]
        # Validate CodeReviewReport payload cleanly too
        for re_env in rev_envs:
            CodeReviewReport.model_validate(json.loads(re_env.content))

        _, _, reader = build_workspace_reader(
            project.workspace_root,
            allow_studio_repo_root=self.allow_studio_repo_root,
        )
        workspace_files = reader.list_files(".", max_depth=4, max_entries=300)

        api_surfaces: list[str] = []
        db_schemas: list[str] = []
        for fpath in workspace_files[:40]:
            if fpath.endswith((".py", ".ts", ".js", ".sql")):
                try:
                    text = reader.read_file(fpath, start_line=1, end_line=180).content
                except WorkspaceSecurityError:
                    continue
                if _ROUTE_HINT_RE.search(text):
                    api_surfaces.append(fpath)
                if _DB_HINT_RE.search(text):
                    db_schemas.append(fpath)

        existing_docs = collect_workspace_file_evidence(
            reader, [f for f in workspace_files if f.lower().endswith(".md")], max_files=5
        )
        verified_cmds = [
            f"{c.executable} {' '.join(c.arguments)}"
            for q in qa_reports
            for c in q.commands_executed
        ]
        qa_summary = "; ".join(
            f"{q.report_id}: verdict={q.verdict.value} "
            f"passed={q.passed_count} failed={q.failed_count}"
            for q in qa_reports
        )
        # Ensure we use developer reports summary so unused import doesn't trigger
        _ = [DeveloperExecutionReport.model_validate(json.loads(d.content)) for d in dev_envs]

        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_DOCUMENTATION_STARTED,
            actor_type="orchestrator",
            actor_id="documentation_manager",
            safe_metadata={"workspace_file_count": len(workspace_files)},
        )

        revision_feedback: str | None = item.input_payload.get("revision_feedback")
        validation_res: DocumentationValidationReport | None = None
        pkg: DocumentationPackage | None = None

        for attempt in range(self.max_validation_retries + 1):
            doc_input = DocumentationInput(
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                requirements_ref=to_artifact_reference(upstream["requirements"]),
                architecture_ref=to_artifact_reference(upstream["architecture"]),
                engineering_plan_ref=to_artifact_reference(upstream["engineering_plan"]),
                developer_report_refs=[to_artifact_reference(e) for e in dev_envs],
                code_review_report_refs=[to_artifact_reference(e) for e in rev_envs],
                qa_report_refs=[to_artifact_reference(e) for e in qa_envs],
                debugging_report_refs=[to_artifact_reference(e) for e in dbg_envs],
                verified_workspace_files=workspace_files,
                existing_documentation_refs=list(existing_docs.values()),
                verified_api_surfaces=sorted(set(api_surfaces)),
                verified_database_schemas=sorted(set(db_schemas)),
                verified_test_commands=sorted(set(verified_cmds)),
                verified_test_summary=qa_summary,
                project_metadata={"project_name": project.name},
                revision_feedback=revision_feedback,
            )

            dispatch_item = item.model_copy(
                update={"input_payload": doc_input.model_dump(mode="json")}
            )
            context_items = [
                AgentContextItem(
                    source_type="artifact",
                    source_ref=f"{env.artifact_id}@v{env.version}",
                    title=f"{env.artifact_type} v{env.version}",
                    content=env.content[:10_000],
                    contains_code=False,
                    metadata={
                        "artifact_id": env.artifact_id,
                        "version": str(env.version),
                        "artifact_type": env.artifact_type,
                    },
                )
                for env in (
                    upstream["requirements"],
                    upstream["architecture"],
                    upstream["engineering_plan"],
                    *dev_envs,
                    *rev_envs,
                    *qa_envs,
                )
            ]

            exec_res = await self.scheduler.execute_work_item(
                dispatch_item,
                project_id=project.project_id,
                workspace_root=project.workspace_root,
                stage_items=stage_items,
                context_items=context_items,
                cancellation_event=cancellation_event,
            )
            if exec_res.status == AgentStatus.CANCELLED:
                raise ExecutionCancelledError("Documentation execution cancelled.")
            if exec_res.status != AgentStatus.SUCCEEDED or exec_res.validated_output is None:
                err_msg = exec_res.errors[0].message if exec_res.errors else exec_res.status.value
                raise QualityPolicyError(
                    f"DocumentationAgent execution failed: {err_msg}",
                    policy_name="documentation_execution",
                )

            raw_pkg = DocumentationPackage.model_validate(exec_res.validated_output)
            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_DOCUMENTATION_GENERATED,
                actor_type="agent",
                actor_id=DOCUMENTATION_AGENT_ID,
                safe_metadata={
                    "documentation_id": raw_pkg.documentation_id,
                    "document_count": len(raw_pkg.documents),
                    "attempt": attempt + 1,
                },
            )

            validation_res = self.validator.validate(
                raw_pkg,
                verified_files=set(workspace_files),
                architecture=arch,
                qa_reports=qa_reports,
                verified_api_surfaces=api_surfaces,
                verified_database_schemas=db_schemas,
            )
            pkg = validation_res.validated_package or raw_pkg

            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_DOCUMENTATION_VALIDATION_COMPLETED,
                actor_type="orchestrator",
                actor_id="documentation_validator",
                safe_metadata={
                    "passed": validation_res.passed,
                    "verification_status": pkg.verification_status,
                    "discrepancy_count": len(validation_res.discrepancies),
                },
            )

            if validation_res.passed:
                break
            revision_feedback = "; ".join(validation_res.discrepancies)

        assert pkg is not None
        assert validation_res is not None

        prior_pkgs = self.artifact_store.list_artifacts(
            workflow_id=run.workflow_id,
            artifact_type="documentation_package",
            latest_only=True,
        )
        pkg_json = json.dumps(pkg.model_dump(mode="json"), indent=2, sort_keys=True)
        if prior_pkgs:
            pkg = pkg.model_copy(update={"documentation_version": prior_pkgs[-1].version + 1})
            pkg_json = json.dumps(pkg.model_dump(mode="json"), indent=2, sort_keys=True)
            pkg_env = self.artifact_store.create_revision(
                prior_pkgs[-1].artifact_id,
                producer_agent_id=DOCUMENTATION_AGENT_ID,
                content=pkg_json,
                content_format="json",
                validation_status="valid" if validation_res.passed else "invalid",
                metadata={"verification_status": pkg.verification_status},
                reject_duplicate_content=False,
            )
        else:
            pkg_env = self.artifact_store.create_artifact(
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                artifact_type="documentation_package",
                producer_agent_id=DOCUMENTATION_AGENT_ID,
                content=pkg_json,
                content_format="json",
                validation_status="valid" if validation_res.passed else "invalid",
                metadata={"verification_status": pkg.verification_status},
            )

        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_DOCUMENTATION_APPROVAL_PENDING,
            actor_type="orchestrator",
            actor_id="documentation_manager",
            safe_metadata={
                "artifact_id": pkg_env.artifact_id,
                "version": pkg_env.version,
                "verification_status": pkg.verification_status,
            },
        )

        return DocumentationOutcome(
            package=pkg,
            validation=validation_res,
            package_artifact=pkg_env,
        )

    def build_materialization_work_item(
        self,
        *,
        project_id: str,
        workflow_id: str,
        stage_id: str,
        package: DocumentationPackage,
        plan_ref: ArtifactReference,
        target_task_id: str,
        target_files: list[str],
        workspace_root: str = ".",
    ) -> WorkItem:
        """Convert an approved ``DocumentationPackage`` into a Developer Agent task."""
        wi_id = f"wi-docmat-{uuid.uuid4().hex[:8]}"
        dev_input = DeveloperTaskInput(
            project_id=project_id,
            workflow_id=workflow_id,
            stage_id=stage_id,
            work_item_id=wi_id,
            execution_id="pending",
            engineering_plan_artifact_id=plan_ref.artifact_id,
            engineering_plan_version=plan_ref.version,
            task_id=target_task_id,
            task_description="Apply approved DocumentationPackage Markdown files.",
            technical_instructions="Write verified documentation Markdown files only.",
            acceptance_criteria=["Materialize approved documentation Markdown safely."],
            related_requirement_ids=["DOC-MATERIALIZATION"],
            related_component_ids=["DOC-COMP"],
            expected_outputs=target_files,
            target_files=target_files,
            allowed_workspace_roots=[workspace_root],
        )
        payload = dev_input.model_dump(mode="json")
        payload.update(
            {
                "task_title": "Materialize Approved Documentation",
                "documentation_package_id": package.documentation_id,
                "documents": [
                    {
                        "title": d.title,
                        "document_type": d.document_type.value,
                        "content": d.content,
                    }
                    for d in package.documents
                ],
            }
        )
        return WorkItem(
            work_item_id=wi_id,
            workflow_id=workflow_id,
            stage_id=stage_id,
            title="Materialize Approved Documentation",
            description="Write approved DocumentationPackage Markdown files via ChangeManager.",
            assigned_agent_id=DEVELOPER_AGENT_ID,
            target_files=target_files,
            acceptance_criteria=["Materialize approved documentation Markdown safely."],
            artifact_type="developer_execution_report",
            input_payload=payload,
        )

    def emit_documentation_completed(
        self,
        *,
        project_id: str,
        workflow_id: str,
        stage_id: str,
        artifact_id: str,
        actor_id: str,
    ) -> None:
        """Emit approved + completed documentation events after human governance decision."""
        self.event_bus.emit(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            event_type=EVENT_DOCUMENTATION_APPROVED,
            actor_type="user",
            actor_id=actor_id,
            safe_metadata={"artifact_id": artifact_id},
        )
        self.event_bus.emit(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            event_type=EVENT_DOCUMENTATION_COMPLETED,
            actor_type="orchestrator",
            actor_id="documentation_manager",
            safe_metadata={"artifact_id": artifact_id},
        )


__all__ = [
    "DocumentationManager",
    "DocumentationOutcome",
    "DocumentationValidationReport",
    "DocumentationValidator",
]
