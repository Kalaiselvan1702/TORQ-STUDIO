"""Parent-workflow artifact lineage builder and version-integrity verifier."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from torq_studio.agents.contracts import ArtifactReference
from torq_studio.quality.artifact_checks import to_artifact_reference
from torq_studio.workflows.contracts import ArtifactLineageEntry, WorkflowLineageReport

if TYPE_CHECKING:
    from torq_studio.orchestration.approval_manager import ApprovalManager
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore


class ArtifactLineageService:
    """Reconstructs immutable artifact provenance trees without duplicating artifacts."""

    def __init__(
        self,
        store: FactoryStore,
        artifact_store: ArtifactStore,
        approval_manager: ApprovalManager,
    ) -> None:
        self.store = store
        self.artifact_store = artifact_store
        self.approvals = approval_manager

    @staticmethod
    def _extract_embedded_refs(env: ArtifactEnvelope) -> list[ArtifactReference]:
        if env.content_format != "json":
            return []
        try:
            data = json.loads(env.content)
        except json.JSONDecodeError:
            return []
        if not isinstance(data, dict):
            return []

        refs: list[ArtifactReference] = []
        for key in (
            "requirements_reference",
            "requirements_ref",
            "architecture_reference",
            "architecture_ref",
            "engineering_plan_reference",
            "engineering_plan_ref",
            "code_review_report_ref",
        ):
            val = data.get(key)
            if isinstance(val, dict) and val.get("artifact_id"):
                normalized = {"approval_status": "pending", **val}
                refs.append(ArtifactReference.model_validate(normalized))
        for key in (
            "developer_report_refs",
            "developer_execution_report_refs",
            "changeset_refs",
            "code_review_report_refs",
            "qa_report_refs",
            "implementation_report_references",
        ):
            val_list = data.get(key)
            if isinstance(val_list, list):
                for item in val_list:
                    if isinstance(item, dict) and item.get("artifact_id"):
                        normalized_item = {"approval_status": "pending", **item}
                        refs.append(ArtifactReference.model_validate(normalized_item))
        return refs

    def build_workflow_lineage(self, workflow_id: str) -> WorkflowLineageReport:
        """Build complete ordered artifact provenance report for a canonical parent workflow."""
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise ValueError(f"Workflow '{workflow_id}' not found for lineage inspection.")

        raw_children = run.metadata.get("child_workflow_ids", [])
        child_ids = [str(cid) for cid in raw_children] if isinstance(raw_children, list) else []
        scoped_workflows = [workflow_id, *child_ids]

        all_envelopes: list[ArtifactEnvelope] = []
        exec_inputs_by_wi: dict[str, list[ArtifactReference]] = {}
        latest_by_id: dict[str, ArtifactEnvelope] = {}

        for wf_id in scoped_workflows:
            envs = self.artifact_store.list_artifacts(
                workflow_id=wf_id, latest_only=False, verify_integrity=True
            )
            all_envelopes.extend(envs)
            for e in envs:
                prev = latest_by_id.get(e.artifact_id)
                if prev is None or e.version > prev.version:
                    latest_by_id[e.artifact_id] = e
            for ex in self.store.get_agent_executions(wf_id):
                wi_id = ex.get("work_item_id")
                in_raw = ex.get("input_artifacts_json")
                if not wi_id or not in_raw:
                    continue
                try:
                    parsed = json.loads(in_raw) if isinstance(in_raw, str) else in_raw
                except json.JSONDecodeError:
                    parsed = []
                if isinstance(parsed, list):
                    refs: list[ArtifactReference] = []
                    for r in parsed:
                        if isinstance(r, dict) and r.get("artifact_id") and r.get("version"):
                            refs.append(
                                ArtifactReference(
                                    artifact_id=str(r["artifact_id"]),
                                    version=int(r["version"]),
                                    artifact_type=str(r.get("artifact_type") or "artifact"),
                                    approval_status="approved",
                                )
                            )
                    if refs:
                        exec_inputs_by_wi[str(wi_id)] = refs

        issues: list[str] = []
        entries: list[ArtifactLineageEntry] = []

        # Map approvals per (artifact_id, version)
        approvals = self.approvals.get_approval_history(workflow_id)
        for apr in approvals:
            if apr.artifact_id and apr.artifact_version is not None:
                latest_env = latest_by_id.get(apr.artifact_id)
                if (
                    latest_env is not None
                    and apr.status.value == "approved"
                    and apr.artifact_version < latest_env.version
                    and latest_env.approval_status != "approved"
                ):
                    issues.append(
                        f"Approved gate '{apr.approval_id}' targets v{apr.artifact_version} "
                        f"of '{apr.artifact_id}', superseded by unapproved v{latest_env.version}."
                    )

        for env in all_envelopes:
            wi_id = env.metadata.get("work_item_id")
            in_refs = list(self._extract_embedded_refs(env))
            if wi_id and str(wi_id) in exec_inputs_by_wi:
                seen = {(r.artifact_id, r.version) for r in in_refs}
                for er in exec_inputs_by_wi[str(wi_id)]:
                    if (er.artifact_id, er.version) not in seen:
                        in_refs.append(er)

            # Verify referenced input artifacts actually exist in store
            for ref in in_refs:
                referenced = self.artifact_store.get_artifact(
                    ref.artifact_id, version=ref.version, verify_integrity=False
                )
                if referenced is None:
                    issues.append(
                        f"Artifact '{env.artifact_id}@v{env.version}' references missing input "
                        f"'{ref.artifact_id}@v{ref.version}'."
                    )

            entries.append(
                ArtifactLineageEntry(
                    artifact_id=env.artifact_id,
                    version=env.version,
                    artifact_type=env.artifact_type,
                    producer_agent_id=env.producer_agent_id,
                    workflow_id=env.workflow_id,
                    stage_id=env.stage_id,
                    work_item_id=str(wi_id) if wi_id else None,
                    input_artifact_refs=in_refs,
                    approval_status=env.approval_status,
                    validation_status=env.validation_status,
                    supersedes_artifact_id=env.supersedes_artifact_id,
                    content_hash=env.content_hash,
                )
            )

        return WorkflowLineageReport(
            workflow_id=workflow_id,
            project_id=run.project_id,
            workflow_definition_id=run.workflow_definition_id,
            child_workflow_ids=child_ids,
            artifacts=entries,
            lineage_valid=len(issues) == 0,
            lineage_issues=issues,
        )

    def summarize_approval_history(self, workflow_id: str) -> list[dict[str, Any]]:
        """Serialize ordered human approval audit entries for delivery reporting."""
        return [
            {
                "approval_id": apr.approval_id,
                "stage_id": apr.stage_id,
                "artifact_id": apr.artifact_id,
                "artifact_version": apr.artifact_version,
                "approval_type": apr.approval_type.value,
                "status": apr.status.value,
                "resolved_by": apr.resolved_by,
                "feedback": apr.feedback,
                "resolved_at": apr.resolved_at.isoformat() if apr.resolved_at else None,
            }
            for apr in self.approvals.get_approval_history(workflow_id)
        ]

    @staticmethod
    def latest_by_type(
        artifact_store: ArtifactStore,
        workflow_id: str,
    ) -> dict[str, ArtifactReference]:
        """Return latest ``ArtifactReference`` keyed by artifact_type."""
        latest = artifact_store.list_artifacts(workflow_id=workflow_id, latest_only=True)
        return {env.artifact_type: to_artifact_reference(env) for env in latest}


__all__ = ["ArtifactLineageService"]
