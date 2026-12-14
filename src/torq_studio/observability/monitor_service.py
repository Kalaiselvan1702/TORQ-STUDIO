"""Authoritative Execution Monitor aggregation, metric definitions & drill-down service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from torq_code.execution.docker_manager import DockerHealthManager
from torq_studio.orchestration.models import StageStatus, WorkItemStatus
from torq_studio.runtime.executor import count_provider_retry_metrics, merge_attempt_history

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.persistence.artifact_store import ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore
    from torq_studio.runtime.registry import AgentRegistry

METRIC_CONTRACT_VERSION = "2.0.0"

_TIME_WINDOWS: dict[str, timedelta | None] = {
    "all": None,
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}

_FAILED_EXECUTION_STATUSES = frozenset(
    {
        "failed",
        "model_failed",
        "budget_exhausted",
        "validation_failed",
        "authorization_failed",
        "timed_out",
    }
)

_EXECUTED_VALIDATION_STATUSES = frozenset({"valid", "repaired", "invalid", "failed", "rejected"})

METRIC_DEFINITIONS: dict[str, dict[str, str]] = {
    "agent_executions": {
        "label": "Agent Executions",
        "category": "execution",
        "definition": "Total logical agent execution dispatches persisted in agent_executions within scope.",
        "source": "agent_executions",
        "formula": "COUNT(DISTINCT execution_id)",
        "dedupe_rule": "Distinct by execution_id.",
        "scope_behavior": "Scoped to selected workflow, project, active workspace, or all workspaces.",
        "time_window_policy": "Filtered by started_at >= window_start when time_window != 'all'.",
        "missing_data_policy": "Returns 0 when zero executions match scope.",
    },
    "agent_reasoning_iterations": {
        "label": "Reasoning Iterations",
        "category": "execution",
        "definition": "Total model reasoning/tool-loop turns executed across scoped agent executions.",
        "source": "agent_executions.iterations_used",
        "formula": "SUM(iterations_used)",
        "dedupe_rule": "Summed once per distinct execution_id.",
        "scope_behavior": "Follows active workflow/project/workspace scope.",
        "time_window_policy": "Filtered by execution started_at.",
        "missing_data_policy": "Returns 0 when no executions exist.",
    },
    "provider_requests": {
        "label": "Provider Requests",
        "category": "provider",
        "definition": "Total unique HTTP provider inference calls across all turns and fallbacks (not logical executions).",
        "source": "agent_executions.failover_history",
        "formula": "COUNT(DISTINCT attempt_id across failover_history)",
        "dedupe_rule": "Deduplicated by attempt_id across multi-turn attempt logs.",
        "scope_behavior": "Follows active workflow/project/workspace scope.",
        "time_window_policy": "Attributed via parent execution started_at.",
        "missing_data_policy": "Falls back to 1 per executed legacy row with provider telemetry only when failover_history is empty.",
    },
    "provider_retry_attempts": {
        "label": "Provider Retries",
        "category": "retry",
        "definition": "Failed provider HTTP attempts retried on the same provider/model due to transient/rate-limit errors.",
        "source": "agent_executions.failover_history",
        "formula": "COUNT(failed HTTP attempts where provider+model did not switch)",
        "dedupe_rule": "Deduplicated by attempt_id; normal multi-turn LLM calls excluded.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Attributed via parent execution started_at.",
        "missing_data_policy": "Returns 0 if all HTTP calls succeeded.",
    },
    "provider_fallbacks": {
        "label": "Provider Fallbacks",
        "category": "retry",
        "definition": "Failed provider HTTP attempts that triggered routing to a fallback provider or model.",
        "source": "agent_executions.failover_history",
        "formula": "COUNT(failed HTTP attempts with error_category='failover' or provider/model switch)",
        "dedupe_rule": "Deduplicated by attempt_id.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Attributed via parent execution started_at.",
        "missing_data_policy": "Returns 0 if no fallbacks occurred.",
    },
    "tool_invocations": {
        "label": "Tool Executions",
        "category": "execution",
        "definition": "Model-level read/inspection tool calls executed during reasoning turns (distinct from Docker commands).",
        "source": "agent_executions.tool_calls_used",
        "formula": "SUM(tool_calls_used)",
        "dedupe_rule": "Summed once per distinct execution_id.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by execution started_at.",
        "missing_data_policy": "Returns 0 when zero tool calls occurred.",
    },
    "tool_retries": {
        "label": "Tool Retries",
        "category": "retry",
        "definition": "Duplicate or retried model tool calls detected inside reasoning turns.",
        "source": "agent_executions.timing_breakdown.budgets / agent.tool_call_completed",
        "formula": "SUM(budgets.duplicate_tool_calls) or COUNT(duplicate=true tool events)",
        "dedupe_rule": "Max of persisted budget counter or deduplicated event count per execution.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by execution started_at / event timestamp.",
        "missing_data_policy": "Returns null (Unavailable) if historical executions ran tools without budgets or tool-event telemetry.",
    },
    "command_executions": {
        "label": "Command Runs",
        "category": "execution",
        "definition": "Docker sandbox verification commands dispatched by DeveloperExecutionManager (separate from model read tools).",
        "source": "command_executions table + legacy developer.command_* workflow_events",
        "formula": "COUNT(DISTINCT command_exec_id) merged with unlinked legacy command events",
        "dedupe_rule": "Deduplicated by command_exec_id; legacy events keyed by event_id (never collapsing same command_id across attempts).",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by command started_at / event timestamp.",
        "missing_data_policy": "Separates passed, failed, and aborted/policy-rejected dispatches.",
    },
    "command_retries": {
        "label": "Command Retries",
        "category": "retry",
        "definition": "Re-executions of an identical command (executable + command_id) within an execution after failure.",
        "source": "command_executions.is_retry / repeated legacy command runs",
        "formula": "COUNT(is_retry=True) or SUM(max(0, count_per_exec_cmd - 1))",
        "dedupe_rule": "Separated from task-level correction_cycles.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by command started_at / event timestamp.",
        "missing_data_policy": "Returns 0 when every command dispatch ran at most once per signature.",
    },
    "correction_cycles": {
        "label": "Correction Cycles",
        "category": "retry",
        "definition": "Bounded developer feedback loops triggered when validation/commands fail on a work item.",
        "source": "workflow_events (developer.correction_started)",
        "formula": "COUNT(developer.correction_started events)",
        "dedupe_rule": "Distinct by event_id.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by event timestamp.",
        "missing_data_policy": "Returns 0 if tasks passed without correction iterations.",
    },
    "structured_output_corrections": {
        "label": "Schema Repairs",
        "category": "retry",
        "definition": "Bounded JSON/schema repair passes executed when structured model output failed Pydantic validation.",
        "source": "agent_executions.timing_breakdown.budgets.repairs_used / validation_status='repaired'",
        "formula": "SUM(repairs_used) or COUNT(validation_status=='repaired')",
        "dedupe_rule": "Single count per execution_id.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by execution started_at / event timestamp.",
        "missing_data_policy": "Returns 0 when no schema repairs were executed.",
    },
    "changeset_validation_attempts": {
        "label": "Changeset Validations",
        "category": "validation",
        "definition": "Deterministic patch/changeset proposals checked by PatchValidator.",
        "source": "workflow_events (developer.change_validated / developer.change_rejected)",
        "formula": "COUNT(change_validated + change_rejected events)",
        "dedupe_rule": "Distinct by event_id.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by event timestamp.",
        "missing_data_policy": "Returns 0 when no changesets were validated.",
    },
    "work_item_attempts": {
        "label": "Work-Item Attempts",
        "category": "execution",
        "definition": "Distinct agent execution attempts linked to work items within scope.",
        "source": "agent_executions (work_item_id, execution_id)",
        "formula": "COUNT(DISTINCT (work_item_id, execution_id))",
        "dedupe_rule": "Distinct execution pair.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by execution started_at.",
        "missing_data_policy": "Returns 0 when empty.",
    },
    "work_item_reexecutions": {
        "label": "Work-Item Re-Executions",
        "category": "retry",
        "definition": "Additional execution attempts on work items that ran more than once across stage retries/recoveries.",
        "source": "agent_executions grouped by work_item_id",
        "formula": "SUM(max(0, execs_for_wi - 1))",
        "dedupe_rule": "Distinct execution_id per work_item_id.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by execution started_at.",
        "missing_data_policy": "Returns 0 when each work item ran at most once.",
    },
    "worker_dispatch_attempts": {
        "label": "Worker Dispatches",
        "category": "scheduling",
        "definition": "Worker and specialist agent dispatch events within scope.",
        "source": "workflow_events (sequential/parallel.worker_started, agent.dispatched)",
        "formula": "COUNT(dispatch events)",
        "dedupe_rule": "Distinct by event_id.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by event timestamp.",
        "missing_data_policy": "Returns 0 when empty.",
    },
    "workflow_stage_retries": {
        "label": "Stage Auto-Retries",
        "category": "retry",
        "definition": "Admitted bounded automatic stage retries consumed across scoped stages.",
        "source": "workflow_stages.retry_count / stage.retry_requested",
        "formula": "SUM(stage.retry_count) for all-time, or COUNT(stage.retry_requested) within window",
        "dedupe_rule": "Excludes rejected preflight requests and manual recoveries.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Uses stage.retry_requested event timestamps when time_window != 'all'.",
        "missing_data_policy": "Returns 0 when no automatic stage retries ran.",
    },
    "manual_recovery_requests": {
        "label": "Manual Recovery Requests",
        "category": "retry",
        "definition": "User-confirmed manual recovery requests admitted past preflight validation.",
        "source": "workflow_events (stage.manual_recovery_requested) / workflow_stages.manual_retry_count",
        "formula": "COUNT(stage.manual_recovery_requested) (or stage.manual_retry_count if legacy events absent)",
        "dedupe_rule": "Preflight rejections are never emitted or counted.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by event timestamp when time_window != 'all'.",
        "missing_data_policy": "Returns 0 when no manual recovery was admitted.",
    },
    "manual_recovery_attempts": {
        "label": "Manual Recoveries",
        "category": "retry",
        "definition": "Admitted manual stage recovery executions consumed against the manual recovery budget.",
        "source": "workflow_stages.manual_retry_count / stage.manual_recovery_requested",
        "formula": "SUM(stage.manual_retry_count) for all-time, or COUNT(admitted manual events) in window",
        "dedupe_rule": "Counted once when execution is admitted; preflight rejections excluded.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by event timestamp when time_window != 'all'.",
        "missing_data_policy": "Returns 0 when no manual recovery was admitted.",
    },
    "cancellations": {
        "label": "Cancellations",
        "category": "lifecycle",
        "definition": "Deduplicated count of cancelled executions, workers, work items, and stage/workflow runs.",
        "source": "agent_executions / work_items / workflow_events (*cancel*)",
        "formula": "COUNT(DISTINCT cancelled entity IDs across agent, worker, workflow/stage)",
        "dedupe_rule": "One entity cancellation across layers counts once.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by timestamp.",
        "missing_data_policy": "Returns 0 when no cancellations occurred.",
    },
    "validations": {
        "label": "Validations",
        "category": "validation",
        "definition": "Executed schema or sandbox validations (excludes unrun 'not_run' & 'pending' rows).",
        "source": "agent_executions.validation_status / developer.validation_*",
        "formula": "MAX(COUNT(executed agent validations), COUNT(sandbox validation runs))",
        "dedupe_rule": "Excludes 'not_run' & 'pending' placeholders.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by timestamp.",
        "missing_data_policy": "Returns 0 when no validations executed.",
    },
    "failures": {
        "label": "Failures",
        "category": "lifecycle",
        "definition": "Deduplicated terminal execution/work-item/stage failures (never double-counting one failure across layers).",
        "source": "agent_executions / work_items / workflow_stages / failure_records",
        "formula": "failed_agent_executions + unattributed_failed_work_items + unattributed_failed_stages",
        "dedupe_rule": "Domain breakdown separated in failures_breakdown.",
        "scope_behavior": "Follows active scope.",
        "time_window_policy": "Filtered by timestamp.",
        "missing_data_policy": "Returns 0 when zero failures occurred.",
    },
    "artifacts": {
        "label": "Artifacts",
        "category": "lifecycle",
        "definition": "Unique artifacts and immutable versions produced within scope, grouped by approval & validation status.",
        "source": "artifacts + artifact_versions",
        "formula": "COUNT(DISTINCT artifact_id) alongside COUNT(immutable versions)",
        "dedupe_rule": "Latest version represents each unique artifact state; all immutable versions preserved.",
        "scope_behavior": "Follows active workflow/project/workspace scope.",
        "time_window_policy": "Filtered by version created_at when time_window != 'all'.",
        "missing_data_policy": "Returns 0 artifacts when empty.",
    },
}


def _parse_iso_dt(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=UTC)
    text = str(raw).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except Exception:
        return None


def validate_time_window(time_window: str | None) -> str:
    """Validate and normalize Execution Monitor ``time_window`` parameter."""
    cleaned = (time_window or "all").strip().lower()
    if cleaned not in _TIME_WINDOWS:
        allowed = ", ".join(_TIME_WINDOWS.keys())
        raise ValueError(f"Invalid time_window '{time_window}'. Expected one of: {allowed}.")
    return cleaned


class ExecutionMonitorService:
    """Computes scoped, mathematically non-overlapping Execution Monitor state & drill-downs."""

    def __init__(
        self,
        *,
        store: FactoryStore,
        artifact_store: ArtifactStore,
        registry: AgentRegistry,
        settings: StudioSettings,
        get_scope_sets_fn: Any,
        get_concurrency_snapshot_fn: Any,
    ) -> None:
        self.store = store
        self.artifact_store = artifact_store
        self.registry = registry
        self.settings = settings
        self._get_scope_sets_fn = get_scope_sets_fn
        self._get_concurrency_snapshot_fn = get_concurrency_snapshot_fn

    def _resolve_scope(
        self,
        *,
        workflow_id: str | None = None,
        project_id: str | None = None,
        scope: str = "all",
        workspace_root: str | None = None,
        time_window: str = "all",
    ) -> dict[str, Any]:
        clean_window = validate_time_window(time_window)
        delta = _TIME_WINDOWS[clean_window]
        window_start = (datetime.now(UTC) - delta) if delta is not None else None

        req_scope = (scope or "all").strip().lower()
        adapter_scope = "active" if req_scope == "workflow" or req_scope == "project" else req_scope
        clean_scope, active_root, _active_projs, scoped_proj_ids, _, _ = (
            self._get_scope_sets_fn(scope=adapter_scope, workspace_root=workspace_root)
        )
        all_runs_list, _ = self.store.list_workflow_runs(limit=200, offset=0)

        if workflow_id is not None:
            run_obj = self.store.get_workflow_run(workflow_id)
            target_runs = [run_obj] if run_obj is not None else []
            target_wf_ids = {workflow_id} if run_obj is not None else set()
            target_proj_ids = {run_obj.project_id} if run_obj is not None else set()
            scope_type = "workflow"
            scope_id = workflow_id
            scope_label = f"Workflow: {workflow_id}"
        elif project_id is not None:
            target_runs = [r for r in all_runs_list if r.project_id == project_id][:50]
            target_wf_ids = {r.workflow_id for r in target_runs}
            target_proj_ids = {project_id}
            proj_obj = self.store.get_project(project_id)
            scope_type = "project"
            scope_id = project_id
            scope_label = f"Project: {proj_obj.name if proj_obj else project_id}"
        else:
            restrict_ws = clean_scope != "all" or bool(workspace_root)
            if restrict_ws:
                target_runs = [r for r in all_runs_list if r.project_id in scoped_proj_ids][:50]
                target_proj_ids = set(scoped_proj_ids)
                ws_name = Path(active_root).name if active_root else "Active Workspace"
                scope_type = "workspace"
                scope_id = active_root or "active"
                scope_label = f"Workspace: {ws_name}"
            else:
                target_runs = all_runs_list[:50]
                target_proj_ids = {r.project_id for r in target_runs}
                scope_type = "all"
                scope_id = "all"
                scope_label = "All Workspaces (System Total)"
            target_wf_ids = {r.workflow_id for r in target_runs}

        return {
            "scope": clean_scope,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "scope_label": scope_label,
            "time_window": clean_window,
            "window_start": window_start,
            "workspace_root": active_root,
            "active_project_ids": set(scoped_proj_ids),
            "target_runs": target_runs,
            "target_wf_ids": target_wf_ids,
            "target_proj_ids": target_proj_ids,
            "workflow_id": workflow_id,
            "project_id": project_id,
        }

    def _collect_scoped_records(self, sc: dict[str, Any]) -> dict[str, Any]:
        wf_ids: set[str] = sc["target_wf_ids"]
        wf_id: str | None = sc["workflow_id"]
        target_runs = sc["target_runs"]
        win_start: datetime | None = sc["window_start"]

        def _in_window(raw_ts: Any) -> bool:
            if win_start is None:
                return True
            dt = _parse_iso_dt(raw_ts)
            return dt is not None and dt >= win_start

        executions: list[dict[str, Any]] = []
        stages: list[Any] = []
        work_items: list[Any] = []
        events: list[Any] = []
        batches: list[dict[str, Any]] = []
        leases: list[dict[str, Any]] = []
        heartbeats: list[dict[str, Any]] = []
        claims: list[dict[str, Any]] = []
        worktrees: list[dict[str, Any]] = []
        integrations: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        artifacts: list[Any] = []
        command_execs: list[dict[str, Any]] = []

        for r in target_runs:
            wid = r.workflow_id
            executions.extend(
                ex for ex in self.store.get_agent_executions(wid) if _in_window(ex.get("started_at"))
            )
            stages.extend(self.store.get_stages(wid))
            work_items.extend(self.store.get_work_items(wid))
            events.extend(
                ev for ev in self.store.get_workflow_events(wid) if _in_window(getattr(ev, "timestamp", None))
            )
            batches.extend(
                b for b in self.store.list_parallel_batches(workflow_id=wid) if _in_window(b.get("started_at"))
            )
            leases.extend(
                l_row for l_row in self.store.list_execution_leases(workflow_id=wid) if _in_window(l_row.get("acquired_at"))
            )
            heartbeats.extend(
                hb for hb in self.store.list_worker_heartbeats(workflow_id=wid, limit=100) if _in_window(hb.get("recorded_at"))
            )
            claims.extend(
                c for c in self.store.list_workspace_claims(workflow_id=wid) if _in_window(c.get("acquired_at"))
            )
            worktrees.extend(
                wt for wt in self.store.list_worktree_records(workflow_id=wid) if _in_window(wt.get("created_at"))
            )
            integrations.extend(
                it for it in self.store.list_integration_records(workflow_id=wid) if _in_window(it.get("created_at"))
            )
            conflicts.extend(
                cf for cf in self.store.list_conflict_reports(workflow_id=wid) if _in_window(cf.get("detected_at"))
            )
            artifacts.extend(
                art
                for art in self.artifact_store.list_artifacts(
                    workflow_id=wid, latest_only=False, verify_integrity=False
                )
                if _in_window(getattr(art, "created_at", None))
            )
            if hasattr(self.store, "list_command_executions"):
                command_execs.extend(
                    ce
                    for ce in self.store.list_command_executions(workflow_id=wid)
                    if _in_window(ce.get("started_at"))
                )

        reservations = self.store.list_resource_reservations(status=None)
        reservations = [
            r for r in reservations if str(r.get("workflow_id") or "") in wf_ids and _in_window(r.get("acquired_at"))
        ]

        workers = self.store.list_worker_instances()
        if wf_id is not None or sc["project_id"] is not None or sc["scope"] != "all":
            lease_workers = {
                str(l_row.get("worker_id")) for l_row in leases if l_row.get("worker_id")
            }
            workers = [w for w in workers if str(w.get("worker_id")) in lease_workers]

        failures_raw = self.store.list_failure_records(
            workflow_id=wf_id,
            project_id=sc["project_id"],
            limit=100,
        )
        recoveries_raw = self.store.list_recovery_attempts(
            workflow_id=wf_id,
            project_id=sc["project_id"],
            limit=100,
        )
        failures_raw = [
            f
            for f in failures_raw
            if (
                str(f.get("workflow_id") or "") in wf_ids
                or (sc["project_id"] is None and str(f.get("project_id") or "") in sc["target_proj_ids"])
            )
            and _in_window(f.get("occurred_at"))
        ]
        recoveries_raw = [
            rec
            for rec in recoveries_raw
            if (
                str(rec.get("workflow_id") or "") in wf_ids
                or (sc["project_id"] is None and str(rec.get("project_id") or "") in sc["target_proj_ids"])
            )
            and _in_window(rec.get("started_at"))
        ]

        return {
            "runs": target_runs,
            "executions": executions,
            "stages": stages,
            "work_items": work_items,
            "events": events,
            "batches": batches,
            "leases": leases,
            "heartbeats": heartbeats,
            "claims": claims,
            "worktrees": worktrees,
            "integrations": integrations,
            "conflicts": conflicts,
            "reservations": reservations,
            "workers": workers,
            "failure_records": failures_raw,
            "recovery_attempts": recoveries_raw,
            "artifacts": artifacts,
            "command_executions": command_execs,
        }

    @staticmethod
    def classify_work_items(
        work_items: list[Any],
        stages: list[Any],
    ) -> dict[str, list[Any]]:
        """Classify work items into active/queued vs waiting_dependency vs blocked_by_stage."""
        stage_by_key = {(st.workflow_id, st.stage_id): st for st in stages}
        wi_by_id = {wi.work_item_id: wi for wi in work_items}
        buckets: dict[str, list[Any]] = {
            "executing": [],
            "queued_ready": [],
            "waiting_dependency": [],
            "blocked_by_stage": [],
            "waiting_approval": [],
            "blocked": [],
            "failed": [],
            "completed": [],
            "cancelled": [],
        }
        for wi in work_items:
            st = stage_by_key.get((wi.workflow_id, wi.stage_id))
            st_status = st.status if st is not None else None
            if wi.status == WorkItemStatus.RUNNING:
                buckets["executing"].append(wi)
            elif wi.status == WorkItemStatus.SUCCEEDED:
                buckets["completed"].append(wi)
            elif wi.status == WorkItemStatus.FAILED:
                buckets["failed"].append(wi)
            elif wi.status == WorkItemStatus.BLOCKED:
                buckets["blocked"].append(wi)
            elif wi.status == WorkItemStatus.CANCELLED:
                buckets["cancelled"].append(wi)
            elif wi.status == WorkItemStatus.READY:
                if st_status in {None, StageStatus.READY, StageStatus.RUNNING}:
                    buckets["queued_ready"].append(wi)
                elif st_status == StageStatus.WAITING_FOR_APPROVAL:
                    buckets["waiting_approval"].append(wi)
                elif st_status in {StageStatus.BLOCKED, StageStatus.FAILED}:
                    buckets["blocked_by_stage"].append(wi)
                else:
                    buckets["waiting_dependency"].append(wi)
            else:
                if st_status == StageStatus.WAITING_FOR_APPROVAL:
                    buckets["waiting_approval"].append(wi)
                elif st_status in {StageStatus.BLOCKED, StageStatus.FAILED}:
                    buckets["blocked_by_stage"].append(wi)
                elif st_status in {StageStatus.READY, StageStatus.RUNNING}:
                    deps_met = all(
                        (
                            dep in wi_by_id
                            and wi_by_id[dep].status == WorkItemStatus.SUCCEEDED
                        )
                        for dep in (wi.dependencies or [])
                    )
                    if deps_met:
                        buckets["queued_ready"].append(wi)
                    else:
                        buckets["waiting_dependency"].append(wi)
                else:
                    buckets["waiting_dependency"].append(wi)
        return buckets

    @staticmethod
    def enrich_batches(
        batches: list[dict[str, Any]],
        stages: list[Any],
        *,
        runs: list[Any] | None = None,
        snapshot: dict[str, Any] | None = None,
        workspace_root: str | None = None,
        settings: StudioSettings | None = None,
        store: FactoryStore | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Sort batches chronologically & derive consistent sequential/parallel scheduler mode."""
        sorted_batches = sorted(
            batches,
            key=lambda b: (str(b.get("started_at") or ""), int(b.get("wave_index") or 0)),
        )
        prev_wave_idx_by_stage: dict[str, int] = {}
        inferred_attempt_by_stage: dict[str, int] = {}
        enriched: list[dict[str, Any]] = []
        seq_count = 0
        par_count = 0
        for b in sorted_batches:
            meta = dict(b.get("metadata") or {})
            sid = str(b.get("stage_id") or "")
            w_idx = int(b.get("wave_index") or 0)
            prev_w = prev_wave_idx_by_stage.get(sid)
            if "stage_attempt" in meta:
                attempt_num = int(meta["stage_attempt"])
                inferred_attempt_by_stage[sid] = attempt_num
            else:
                cur_att = inferred_attempt_by_stage.get(sid, 1)
                if prev_w is not None and w_idx <= prev_w:
                    cur_att += 1
                inferred_attempt_by_stage[sid] = cur_att
                attempt_num = cur_att
            prev_wave_idx_by_stage[sid] = w_idx

            peak = int(b.get("peak_concurrency") or 0)
            items_in_batch = list(b.get("work_item_ids") or [])
            is_parallel = bool(meta.get("parallel_mode", False)) and (
                peak > 1 or len(items_in_batch) > 1
            )
            mode_str = "parallel" if is_parallel else "sequential"
            if is_parallel:
                par_count += 1
            else:
                seq_count += 1
            row_copy = dict(b)
            row_copy["execution_mode"] = mode_str
            row_copy["parallel_mode"] = is_parallel
            row_copy["stage_attempt"] = attempt_num
            row_copy["display_label"] = (
                f"Parallel Wave {w_idx} (Attempt #{attempt_num})"
                if is_parallel
                else f"Sequential Step {w_idx} (Attempt #{attempt_num})"
            )
            enriched.append(row_copy)

        stage_attempt_total = (
            sum(int(s.retry_count or 0) + int(s.manual_retry_count or 0) for s in stages) + 1
            if stages
            else 1
        )
        cfg_devs = (
            int(settings.max_concurrent_developers)
            if settings is not None and settings.concurrency_enabled
            else 1
        )
        concurrency_enabled = bool(settings.concurrency_enabled) if settings is not None else True
        fallback_reasons = list((snapshot or {}).get("fallback_reasons") or [])
        impl_stages = [s for s in stages if str(s.stage_id) in {"implementation", "software_implementation"}]
        explicit_seq_stage = any("sequential" in str(s.name or "").lower() for s in impl_stages)
        non_git = False
        if runs and store is not None:
            for r in runs:
                proj = store.get_project(r.project_id)
                if proj is not None and not (Path(proj.workspace_root) / ".git").exists():
                    non_git = True
                    break
        elif workspace_root and not (Path(workspace_root) / ".git").exists():
            non_git = True

        if par_count > 0 and seq_count > 0:
            sched_mode = "hybrid"
            mode_reason = f"Observed {par_count} parallel wave(s) and {seq_count} sequential step(s)."
        elif par_count > 0:
            sched_mode = "parallel"
            mode_reason = f"Observed {par_count} parallel wave batch(es) with isolated worktree concurrency."
        elif enriched:
            sched_mode = "sequential"
            mode_reason = (
                "All recorded implementation batches ran sequentially (peak_concurrency<=1)."
            )
        elif not concurrency_enabled or cfg_devs <= 1 or fallback_reasons or non_git or explicit_seq_stage:
            sched_mode = "sequential"
            if explicit_seq_stage and non_git:
                mode_reason = "Scheduled Sequential Development active (non-git workspace disqualifies worktree parallelism)."
            elif not concurrency_enabled or cfg_devs <= 1:
                mode_reason = "Sequential scheduler configured by StudioSettings policy."
            elif non_git:
                mode_reason = "Sequential fallback active (target workspace is not a git repository)."
            else:
                mode_reason = "Sequential scheduler active."
        else:
            sched_mode = "parallel"
            mode_reason = "Parallel scheduler enabled (git worktree isolation ready)."

        effective_devs = 1 if sched_mode == "sequential" else cfg_devs
        summary = {
            "total_batches": len(enriched),
            "sequential_batches": seq_count,
            "parallel_batches": par_count,
            "scheduler_mode": sched_mode,
            "configured_mode": "parallel" if (concurrency_enabled and cfg_devs > 1) else "sequential",
            "effective_max_developers": effective_devs,
            "configured_max_developers": cfg_devs,
            "mode_reason": mode_reason,
            "stage_attempts_observed": max(
                [stage_attempt_total, *(int(b["stage_attempt"]) for b in enriched)],
            )
            if enriched
            else 1,
        }
        return enriched, summary

    @staticmethod
    def _reconcile_command_records(
        *,
        command_execs: list[dict[str, Any]],
        events: list[Any],
    ) -> dict[str, Any]:
        """Reconcile structured command_executions rows with legacy workflow_events without dropping shared command_ids."""
        records: list[dict[str, Any]] = []
        recorded_event_keys: set[str] = set()
        seen_signatures: dict[tuple[str, str, str], int] = {}

        for ce in command_execs:
            cmd_exec_id = str(ce.get("command_exec_id") or "")
            if cmd_exec_id:
                recorded_event_keys.add(cmd_exec_id)
            records.append(dict(ce))

        # Index new-style events already backed by command_executions
        completed_legacy: list[dict[str, Any]] = []
        started_legacy: list[dict[str, Any]] = []
        for ev in events:
            et = str(getattr(ev, "event_type", "") or "")
            meta = getattr(ev, "safe_metadata", None) or {}
            eid = str(meta.get("execution_id") or "")
            cid = str(meta.get("command_id") or "")
            ceid = str(meta.get("command_exec_id") or "")
            if ceid and ceid in recorded_event_keys:
                continue
            ev_ts = getattr(ev, "timestamp", None)
            ev_ts_iso = ev_ts.isoformat() if ev_ts is not None else None
            if et == "developer.command_completed":
                completed_legacy.append(
                    {
                        "command_exec_id": ceid or str(getattr(ev, "event_id", "")),
                        "workflow_id": getattr(ev, "workflow_id", None),
                        "stage_id": getattr(ev, "stage_id", None),
                        "work_item_id": getattr(ev, "work_item_id", None),
                        "execution_id": eid,
                        "command_id": cid or str(getattr(ev, "event_id", "")),
                        "executable": str(meta.get("executable") or "unknown"),
                        "sandbox_id": meta.get("sandbox_id"),
                        "exit_code": meta.get("exit_code"),
                        "duration_ms": meta.get("duration_ms"),
                        "validation_passed": meta.get("validation_passed"),
                        "status": "passed" if meta.get("validation_passed") is True else "failed",
                        "started_at": ev_ts_iso,
                        "source": "legacy_event",
                        "is_retry": bool(meta.get("is_retry", False)),
                    }
                )
            elif et == "developer.command_started":
                started_legacy.append(
                    {
                        "command_exec_id": ceid or str(getattr(ev, "event_id", "")),
                        "workflow_id": getattr(ev, "workflow_id", None),
                        "stage_id": getattr(ev, "stage_id", None),
                        "work_item_id": getattr(ev, "work_item_id", None),
                        "execution_id": eid,
                        "command_id": cid,
                        "executable": str(meta.get("executable") or "unknown"),
                        "started_at": ev_ts_iso,
                        "source": "legacy_event",
                    }
                )

        # Consume matched legacy started events 1:1 with legacy completed events (by execution_id + command_id + executable)
        remaining_started = list(started_legacy)
        for comp in completed_legacy:
            sig = (str(comp["execution_id"]), str(comp["command_id"]), str(comp["executable"]))
            prior_cnt = seen_signatures.get(sig, 0)
            seen_signatures[sig] = prior_cnt + 1
            if prior_cnt > 0 and not comp.get("is_retry"):
                comp["is_retry"] = True
            comp["attempt"] = prior_cnt + 1
            records.append(comp)
            for idx, st_ev in enumerate(remaining_started):
                if (
                    st_ev["execution_id"] == comp["execution_id"]
                    and st_ev["command_id"] == comp["command_id"]
                    and st_ev["executable"] == comp["executable"]
                ):
                    remaining_started.pop(idx)
                    break

        for st_left in remaining_started:
            records.append(
                {
                    **st_left,
                    "status": "aborted_or_rejected",
                    "validation_passed": False,
                    "exit_code": None,
                    "attempt": seen_signatures.get(
                        (str(st_left["execution_id"]), str(st_left["command_id"]), str(st_left["executable"])),
                        0,
                    ) + 1,
                    "is_retry": False,
                }
            )

        passed = sum(1 for r in records if r.get("status") == "passed" or r.get("validation_passed") is True)
        failed = sum(1 for r in records if r.get("status") == "failed")
        aborted = sum(1 for r in records if r.get("status") in {"aborted", "rejected", "aborted_or_rejected"})
        cmd_retries = sum(1 for r in records if bool(r.get("is_retry")))
        return {
            "records": records,
            "total": len(records),
            "passed": passed,
            "failed": failed,
            "aborted": aborted,
            "retries": cmd_retries,
        }

    @staticmethod
    def compute_lifecycle_metrics(
        *,
        executions: list[dict[str, Any]],
        stages: list[Any],
        work_items: list[Any],
        events: list[Any],
        failure_records: list[dict[str, Any]],
        artifacts: list[Any],
        classified_items: dict[str, list[Any]],
        command_execs: list[dict[str, Any]] | None = None,
        runs: list[Any] | None = None,
        time_window: str = "all",
    ) -> dict[str, Any]:
        """Compute non-overlapping operational counters & availability markers."""
        provider_requests = 0
        provider_succeeded = 0
        provider_retry_attempts = 0
        provider_fallbacks = 0
        tool_invocations = 0
        reasoning_iterations = 0
        tool_retries_count = 0
        tool_failures_count = 0
        has_tool_budget_telemetry = False
        has_repair_budget_telemetry = False
        structured_output_corrections = 0
        validated_executions = 0
        failed_executions = 0
        failed_exec_wi_ids: set[str] = set()
        failed_exec_stage_keys: set[tuple[str, str]] = set()
        cancelled_exec_ids: set[str] = set()
        seen_exec_work_pairs: set[tuple[str, str]] = set()
        executions_by_wi: dict[str, list[dict[str, Any]]] = {}

        for ex in executions:
            ex_id = str(ex.get("execution_id") or "")
            wi_id = str(ex.get("work_item_id") or "")
            wf_id = str(ex.get("workflow_id") or "")
            st_id = str(ex.get("stage_id") or "")
            if ex_id and wi_id:
                seen_exec_work_pairs.add((wi_id, ex_id))
            if wi_id:
                executions_by_wi.setdefault(wi_id, []).append(ex)

            fh = merge_attempt_history(ex.get("failover_history"), [])
            if fh:
                stats = count_provider_retry_metrics(fh)
                provider_requests += stats["provider_requests"]
                provider_succeeded += stats["provider_succeeded"]
                provider_retry_attempts += stats["provider_retry_attempts"]
                provider_fallbacks += stats["provider_fallbacks"]
            elif (ex.get("actual_provider") or ex.get("requested_provider")) and (
                int(ex.get("iterations_used") or 0) > 0 or ex.get("actual_provider")
            ):
                provider_requests += 1
                st_ex = str(ex.get("status") or "").lower()
                if st_ex == "succeeded":
                    provider_succeeded += 1
                elif ex.get("fallback_used"):
                    provider_fallbacks += 1
                elif st_ex in _FAILED_EXECUTION_STATUSES:
                    provider_retry_attempts += 1

            tool_invocations += int(ex.get("tool_calls_used") or 0)
            reasoning_iterations += int(ex.get("iterations_used") or 0)
            tb = ex.get("timing_breakdown") or {}
            budgets = tb.get("budgets") if isinstance(tb, dict) else None
            if isinstance(budgets, dict):
                has_tool_budget_telemetry = True
                has_repair_budget_telemetry = True
                tool_retries_count += int(budgets.get("duplicate_tool_calls") or 0)
                tool_failures_count += int(budgets.get("tool_calls_failed") or 0)
                structured_output_corrections += int(budgets.get("repairs_used") or 0)
            elif str(ex.get("validation_status") or "").lower() == "repaired":
                has_repair_budget_telemetry = True
                structured_output_corrections += 1

            val_st = str(ex.get("validation_status") or "").lower()
            if val_st in _EXECUTED_VALIDATION_STATUSES:
                validated_executions += 1

            ex_st = str(ex.get("status") or "").lower()
            if ex_st in _FAILED_EXECUTION_STATUSES:
                failed_executions += 1
                if wi_id:
                    failed_exec_wi_ids.add(wi_id)
                if st_id:
                    failed_exec_stage_keys.add((wf_id, st_id))
            elif ex_st == "cancelled" and ex_id:
                cancelled_exec_ids.add(ex_id)

        work_item_reexecutions = sum(max(0, len(lst) - 1) for lst in executions_by_wi.values())

        cmd_summary = ExecutionMonitorService._reconcile_command_records(
            command_execs=command_execs or [], events=events
        )
        correction_cycles = 0
        changeset_validation_events = 0
        worker_dispatches = 0
        event_tool_events_seen = False
        event_tool_duplicates = 0
        event_tool_failures = 0
        event_schema_repairs = 0
        worker_cancel_keys: set[str] = set()
        workflow_cancel_keys: set[str] = set()
        dev_validation_runs = 0
        dev_validation_failed = 0
        stage_retry_events = 0
        manual_req_events = 0
        stage_failed_events = 0
        workflow_failed_events = 0

        for ev in events:
            et = str(getattr(ev, "event_type", "") or "")
            meta = getattr(ev, "safe_metadata", None) or {}
            eid = str(meta.get("execution_id") or "")
            wi_id = str(getattr(ev, "work_item_id", None) or "")

            if et == "developer.correction_started":
                correction_cycles += 1
            elif et in {"developer.change_validated", "developer.change_rejected"}:
                changeset_validation_events += 1
            elif et == "developer.validation_passed":
                dev_validation_runs += 1
            elif et == "developer.validation_failed":
                dev_validation_runs += 1
                dev_validation_failed += 1
            elif et in {"sequential.worker_started", "parallel.worker_started", "agent.dispatched"}:
                worker_dispatches += 1
            elif et in {"agent.tool_call_completed", "agent.tool_call.completed"}:
                event_tool_events_seen = True
                if meta.get("duplicate") is True:
                    event_tool_duplicates += 1
                if meta.get("success") is False:
                    event_tool_failures += 1
            elif et in {"agent.output_validation_failed", "agent.output_validation.failed"}:
                has_repair_budget_telemetry = True
                event_schema_repairs += 1
            elif et in {"sequential.worker_cancelled", "parallel.worker_cancelled"}:
                worker_cancel_keys.add(eid or wi_id or str(getattr(ev, "event_id", "")))
            elif et in {"workflow.cancelled", "stage.cancelled"}:
                workflow_cancel_keys.add(str(getattr(ev, "event_id", "")))
            elif et == "agent.execution_cancelled" or et == "agent.execution.cancelled":
                if eid:
                    cancelled_exec_ids.add(eid)
            elif et == "stage.retry_requested":
                stage_retry_events += 1
            elif et == "stage.manual_recovery_requested":
                manual_req_events += 1
            elif et == "stage.failed":
                stage_failed_events += 1
            elif et == "workflow.failed":
                workflow_failed_events += 1

        if event_tool_events_seen:
            has_tool_budget_telemetry = True
        if event_tool_duplicates > tool_retries_count:
            tool_retries_count = event_tool_duplicates
        if event_tool_failures > tool_failures_count:
            tool_failures_count = event_tool_failures
        if event_schema_repairs > structured_output_corrections:
            structured_output_corrections = event_schema_repairs

        # Distinguish genuine 0 vs missing historical instrumentation for tool_retries/tool_failures
        if tool_invocations > 0 and not has_tool_budget_telemetry:
            tool_retries: int | None = None
            tool_failures: int | None = None
            tool_retry_avail = "unavailable"
            tool_retry_reason = (
                "Pre-Phase-4.5 execution logs recorded total tool_calls_used without "
                "per-tool duplicate/failure budget telemetry."
            )
        else:
            tool_retries = tool_retries_count
            tool_failures = tool_failures_count
            tool_retry_avail = "available"
            tool_retry_reason = ""

        cancelled_wi_ids_with_exec = {
            str(ex.get("work_item_id"))
            for ex in executions
            if str(ex.get("execution_id") or "") in cancelled_exec_ids and ex.get("work_item_id")
        }
        for wi in classified_items["cancelled"]:
            if (wi.execution_id and wi.execution_id in cancelled_exec_ids) or wi.work_item_id in cancelled_wi_ids_with_exec:
                continue
            worker_cancel_keys.add(str(wi.execution_id or wi.work_item_id))

        if time_window == "all":
            stage_retries = sum(int(st.retry_count or 0) for st in stages)
            manual_recoveries = sum(int(st.manual_retry_count or 0) for st in stages)
            manual_recovery_reqs = max(manual_recoveries, manual_req_events)
        else:
            stage_retries = stage_retry_events
            manual_recovery_reqs = manual_req_events
            manual_recoveries = manual_req_events

        total_cancellations = len(cancelled_exec_ids | worker_cancel_keys | workflow_cancel_keys)

        # Reconcile unique artifacts vs immutable versions cleanly
        latest_art_by_id: dict[str, Any] = {}
        art_versions_by_approval: dict[str, int] = {}
        for a in artifacts:
            aid = str(getattr(a, "artifact_id", ""))
            ver = int(getattr(a, "version", 1) or 1)
            st_key = str(getattr(a, "approval_status", "pending") or "pending")
            art_versions_by_approval[st_key] = art_versions_by_approval.get(st_key, 0) + 1
            prev = latest_art_by_id.get(aid)
            if prev is None or ver >= int(getattr(prev, "version", 0) or 0):
                latest_art_by_id[aid] = a
        art_by_approval: dict[str, int] = {}
        art_by_validation: dict[str, int] = {}
        for a in latest_art_by_id.values():
            ap_k = str(getattr(a, "approval_status", "pending") or "pending")
            va_k = str(getattr(a, "validation_status", "valid") or "valid")
            art_by_approval[ap_k] = art_by_approval.get(ap_k, 0) + 1
            art_by_validation[va_k] = art_by_validation.get(va_k, 0) + 1

        # Deduplicated failure metric + per-domain breakdown
        unattributed_failed_wis = sum(
            1 for wi in classified_items["failed"] if wi.work_item_id not in failed_exec_wi_ids
        )
        failed_stages_now = [st for st in stages if st.status == StageStatus.FAILED]
        unattributed_failed_stages = sum(
            1 for st in failed_stages_now if (st.workflow_id, st.stage_id) not in failed_exec_stage_keys
        )
        dedup_failures = failed_executions + unattributed_failed_wis + unattributed_failed_stages
        failed_runs_now = sum(1 for r in (runs or []) if str(getattr(r, "status", "")) == "WorkflowStatus.FAILED" or getattr(getattr(r, "status", None), "value", None) == "failed")

        validations_total = max(validated_executions, dev_validation_runs)
        retries_breakdown = {
            "provider_retry_attempts": provider_retry_attempts,
            "provider_fallbacks": provider_fallbacks,
            "tool_retries": tool_retries,
            "command_retries": cmd_summary["retries"],
            "correction_cycles": correction_cycles,
            "structured_output_corrections": structured_output_corrections,
            "work_item_reexecutions": work_item_reexecutions,
            "workflow_stage_retries": stage_retries,
            "manual_recovery_requests": manual_recovery_reqs,
            "manual_recovery_attempts": manual_recoveries,
            "documented_total": (
                provider_retry_attempts
                + provider_fallbacks
                + (tool_retries or 0)
                + cmd_summary["retries"]
                + structured_output_corrections
                + stage_retries
                + manual_recoveries
            ),
        }

        return {
            "agent_executions": len(executions),
            "agent_reasoning_iterations": reasoning_iterations,
            "provider_requests": provider_requests,
            "provider_requests_succeeded": provider_succeeded,
            "provider_requests_failed": max(0, provider_requests - provider_succeeded),
            "provider_retry_attempts": provider_retry_attempts,
            "provider_fallbacks": provider_fallbacks,
            "tool_invocations": tool_invocations,
            "tool_retries": tool_retries,
            "command_executions": cmd_summary["total"],
            "commands_passed": cmd_summary["passed"],
            "commands_failed": cmd_summary["failed"],
            "commands_aborted_or_rejected": cmd_summary["aborted"],
            "command_retries": cmd_summary["retries"],
            "correction_cycles": correction_cycles,
            "structured_output_corrections": structured_output_corrections,
            "changeset_validation_attempts": changeset_validation_events,
            "work_item_attempts": len(seen_exec_work_pairs) or len(executions),
            "work_item_reexecutions": work_item_reexecutions,
            "worker_dispatch_attempts": worker_dispatches,
            "workflow_stage_retries": stage_retries,
            "manual_recovery_requests": manual_recovery_reqs,
            "manual_recovery_attempts": manual_recoveries,
            "cancellations": total_cancellations,
            "cancellations_breakdown": {
                "total": total_cancellations,
                "agent": len(cancelled_exec_ids),
                "worker": len(worker_cancel_keys),
                "workflow_stage": len(workflow_cancel_keys),
            },
            "validations": validations_total,
            "validations_breakdown": {
                "executed_agent_validations": validated_executions,
                "sandbox_validation_runs": dev_validation_runs,
                "sandbox_validation_failures": dev_validation_failed,
            },
            "failures": dedup_failures,
            "failures_breakdown": {
                "deduplicated_total": dedup_failures,
                "agent_execution_failures": failed_executions,
                "provider_request_failures": max(0, provider_requests - provider_succeeded),
                "tool_failures": tool_failures,
                "command_failures": cmd_summary["failed"],
                "work_item_failures": len(classified_items["failed"]),
                "stage_failures": len(failed_stages_now),
                "stage_failure_events": stage_failed_events,
                "workflow_failures": failed_runs_now,
                "workflow_failure_events": workflow_failed_events,
                "classified_failure_records": len(failure_records),
                "failed_validations": dev_validation_failed,
            },
            "retries_breakdown": retries_breakdown,
            "artifact_summary": {
                "unique_artifacts": len(latest_art_by_id),
                "total_versions": len(artifacts),
                "total": len(artifacts),
                "by_approval_status": art_by_approval,
                "versions_by_approval_status": art_versions_by_approval,
                "by_validation_status": art_by_validation,
                "by_status": art_versions_by_approval,
            },
            "field_availability": {
                "tool_retries": tool_retry_avail,
                "tool_failures": tool_retry_avail,
                "structured_output_corrections": (
                    "available" if (has_repair_budget_telemetry or structured_output_corrections > 0 or not executions) else "partial"
                ),
            },
            "missing_reasons": {
                **({"tool_retries": tool_retry_reason, "tool_failures": tool_retry_reason} if tool_retry_reason else {}),
            },
        }

    async def get_execution_monitor(
        self,
        *,
        workflow_id: str | None = None,
        project_id: str | None = None,
        scope: str = "all",
        workspace_root: str | None = None,
        time_window: str = "all",
    ) -> dict[str, Any]:
        """Aggregate accurate scoped Execution Monitor payload preserving backwards compatibility."""
        sc = self._resolve_scope(
            workflow_id=workflow_id,
            project_id=project_id,
            scope=scope,
            workspace_root=workspace_root,
            time_window=time_window,
        )
        rec = self._collect_scoped_records(sc)
        classified = self.classify_work_items(rec["work_items"], rec["stages"])
        snapshot = self._get_concurrency_snapshot_fn(workflow_id=workflow_id)
        batches_enriched, scheduler_summary = self.enrich_batches(
            rec["batches"],
            rec["stages"],
            runs=rec["runs"],
            snapshot=snapshot if isinstance(snapshot, dict) else None,
            workspace_root=sc["workspace_root"],
            settings=self.settings,
            store=self.store,
        )
        lifecycle_metrics = self.compute_lifecycle_metrics(
            executions=rec["executions"],
            stages=rec["stages"],
            work_items=rec["work_items"],
            events=rec["events"],
            failure_records=rec["failure_records"],
            artifacts=rec["artifacts"],
            classified_items=classified,
            command_execs=rec["command_executions"],
            runs=rec["runs"],
            time_window=sc["time_window"],
        )

        docker_health = await DockerHealthManager.get_instance().check_health()

        leases = rec["leases"]
        claims = rec["claims"]
        worktrees = rec["worktrees"]
        heartbeats = rec["heartbeats"]
        integrations = rec["integrations"]
        conflicts = rec["conflicts"]
        reservations = rec["reservations"]
        workers = rec["workers"]

        active_leases = [row for row in leases if row.get("status") == "active"]
        expired_leases = [row for row in leases if row.get("status") == "expired"]
        revoked_leases = [row for row in leases if row.get("status") == "revoked"]
        released_leases = [row for row in leases if row.get("status") == "released"]
        active_claims = [c for c in claims if c.get("status") == "active"]

        hb_by_lease: dict[str, dict[str, Any]] = {}
        for hb in heartbeats:
            lid = str(hb.get("lease_id"))
            if lid not in hb_by_lease:
                hb_by_lease[lid] = hb

        wt_by_wi = {str(w.get("work_item_id")): w for w in worktrees if w.get("work_item_id")}
        claim_by_wi = {str(c.get("work_item_id")): c for c in claims if c.get("work_item_id")}
        integ_by_wi = {
            str(i.get("work_item_id")): i for i in integrations if i.get("work_item_id")
        }
        lease_by_wi = {str(l_row.get("work_item_id")): l_row for l_row in leases}

        execs_by_wi: dict[str, list[dict[str, Any]]] = {}
        for ex in rec["executions"]:
            wid_key = str(ex.get("work_item_id") or "")
            if wid_key:
                execs_by_wi.setdefault(wid_key, []).append(ex)

        running_items = classified["executing"]
        queued_ready_items = classified["queued_ready"]
        waiting_dep_items = classified["waiting_dependency"]
        blocked_stage_items = classified["blocked_by_stage"]
        waiting_approval_items = classified["waiting_approval"]
        blocked_items = classified["blocked"]
        failed_items = classified["failed"]
        completed_items = classified["completed"]
        cancelled_items = classified["cancelled"]

        card_candidates = [
            *running_items,
            *queued_ready_items[:12],
            *waiting_dep_items[:8],
            *blocked_stage_items[:8],
        ]
        task_cards: list[dict[str, Any]] = []
        now = datetime.now(UTC)
        stage_by_key = {(st.workflow_id, st.stage_id): st for st in rec["stages"]}
        for wi in card_candidates:
            l_row_opt = lease_by_wi.get(wi.work_item_id)
            hb_rec = hb_by_lease.get(str(l_row_opt["lease_id"])) if l_row_opt else None
            wt = wt_by_wi.get(wi.work_item_id)
            clm = claim_by_wi.get(wi.work_item_id)
            integ = integ_by_wi.get(wi.work_item_id)
            elapsed_s: float | None = None
            if wi.status == WorkItemStatus.RUNNING:
                raw_start = (
                    datetime.fromisoformat(str(l_row_opt["acquired_at"]))
                    if l_row_opt and l_row_opt.get("acquired_at")
                    else wi.created_at
                )
                start_dt = raw_start if raw_start.tzinfo else raw_start.replace(tzinfo=UTC)
                elapsed_s = max(0.0, round((now - start_dt).total_seconds(), 2))
            st_obj = stage_by_key.get((wi.workflow_id, wi.stage_id))
            if wi in queued_ready_items:
                queue_state = "queued"
            elif wi in blocked_stage_items:
                queue_state = "blocked_by_stage"
            elif wi in waiting_dep_items:
                queue_state = "waiting_dependency"
            elif wi in waiting_approval_items:
                queue_state = "waiting_approval"
            else:
                queue_state = wi.status.value
            task_cards.append(
                {
                    "work_item_id": wi.work_item_id,
                    "title": wi.title,
                    "agent_id": wi.assigned_agent_id,
                    "workflow_id": wi.workflow_id,
                    "stage_id": wi.stage_id,
                    "stage_status": st_obj.status.value if st_obj else None,
                    "status": wi.status.value,
                    "queue_state": queue_state,
                    "attempt_count": len(execs_by_wi.get(wi.work_item_id, [])),
                    "worker_id": l_row_opt.get("worker_id") if l_row_opt else None,
                    "execution_id": l_row_opt.get("execution_id") if l_row_opt else wi.execution_id,
                    "lease_id": l_row_opt.get("lease_id") if l_row_opt else None,
                    "lease_status": l_row_opt.get("status") if l_row_opt else None,
                    "lease_generation": l_row_opt.get("lease_generation") if l_row_opt else None,
                    "worktree_id": wt.get("worktree_id") if wt else None,
                    "worktree_status": wt.get("status") if wt else None,
                    "claim_paths": clm.get("relative_paths", []) if clm else [],
                    "claim_status": clm.get("status") if clm else None,
                    "latest_heartbeat_at": (
                        hb_rec.get("recorded_at")
                        if hb_rec
                        else (l_row_opt.get("last_heartbeat_at") if l_row_opt else None)
                    ),
                    "integration_status": integ.get("status") if integ else None,
                    "elapsed_seconds": elapsed_s,
                }
            )

        metrics = snapshot.get("metrics") if isinstance(snapshot, dict) else None
        peak_devs = (
            int(metrics.get("peak_concurrent_developers", 0))
            if isinstance(metrics, dict)
            else 0
        )
        cfg_devs = int(scheduler_summary["configured_max_developers"])
        eff_devs = int(scheduler_summary["effective_max_developers"])
        active_sandbox_res = [
            r
            for r in reservations
            if r.get("status") == "active" and r.get("resource_type") == "sandbox"
        ]

        work_item_inventory = [
            {
                "work_item_id": wi.work_item_id,
                "workflow_id": wi.workflow_id,
                "stage_id": wi.stage_id,
                "title": wi.title,
                "status": wi.status.value,
                "queue_state": (
                    "queued"
                    if wi in queued_ready_items
                    else (
                        "blocked_by_stage"
                        if wi in blocked_stage_items
                        else (
                            "waiting_dependency"
                            if wi in waiting_dep_items
                            else (
                                "waiting_approval"
                                if wi in waiting_approval_items
                                else wi.status.value
                            )
                        )
                    )
                ),
                "execution_id": wi.execution_id,
                "attempt_count": len(execs_by_wi.get(wi.work_item_id, [])),
                "executions": [
                    {
                        "execution_id": ex.get("execution_id"),
                        "status": ex.get("status"),
                        "started_at": ex.get("started_at"),
                        "validation_status": ex.get("validation_status"),
                    }
                    for ex in execs_by_wi.get(wi.work_item_id, [])
                ],
            }
            for wi in rec["work_items"]
        ]

        scope_summary = {
            "contract_version": METRIC_CONTRACT_VERSION,
            "scope_type": sc["scope_type"],
            "scope_id": sc["scope_id"],
            "scope_label": sc["scope_label"],
            "time_window": sc["time_window"],
            "window_start": sc["window_start"].isoformat() if sc["window_start"] else None,
            "workspace_root": sc["workspace_root"],
            "workflow_id": workflow_id,
            "project_id": project_id,
            "matched_workflows": len(rec["runs"]),
        }

        return {
            "contract_version": METRIC_CONTRACT_VERSION,
            "workflow_id": workflow_id,
            "project_id": project_id,
            "scope": sc["scope"],
            "time_window": sc["time_window"],
            "scope_summary": scope_summary,
            "workspace_root": sc["workspace_root"],
            "metric_definitions": METRIC_DEFINITIONS,
            "lifecycle_metrics": lifecycle_metrics,
            "scheduler_summary": scheduler_summary,
            "work_item_states": {
                k: [wi.work_item_id for wi in v] for k, v in classified.items()
            },
            "work_item_inventory": work_item_inventory,
            "policy": {
                "concurrency_enabled": self.settings.concurrency_enabled,
                "configured_max_developers": cfg_devs,
                "effective_max_developers": eff_devs,
                "configured_max_agents": self.settings.max_concurrent_agents,
                "configured_max_per_workflow": self.settings.max_concurrent_per_workflow,
                "configured_max_per_project": self.settings.max_concurrent_per_project,
                "configured_max_model_requests": self.settings.max_concurrent_model_requests,
                "configured_max_sandboxes": self.settings.max_concurrent_sandboxes,
            },
            "utilization": {
                "active_workers": sum(
                    1 for w in workers if w.get("status") in {"running", "active"}
                ),
                "active_developers": len(active_leases),
                "peak_concurrent_developers": peak_devs,
                "available_developer_slots": max(0, eff_devs - len(active_leases)),
                "active_sandboxes": len(active_sandbox_res),
                "docker_available": bool(docker_health.get("available")),
                "sequential_fallback_active": (
                    not self.settings.concurrency_enabled
                    or scheduler_summary["scheduler_mode"] == "sequential"
                    or bool(snapshot.get("fallback_reasons"))
                ),
                "fallback_reasons": snapshot.get("fallback_reasons", []),
            },
            "counts": {
                "registered_agents": len(self.registry.list_definitions()),
                "queued_tasks": len(queued_ready_items),
                "waiting_dependency_tasks": len(waiting_dep_items),
                "blocked_by_stage_tasks": len(blocked_stage_items),
                "waiting_approval_tasks": len(waiting_approval_items),
                "executing_tasks": len(running_items),
                "completed_tasks": len(completed_items),
                "failed_tasks": len(failed_items),
                "blocked_tasks": len(blocked_items),
                "cancelled_tasks": len(cancelled_items),
                "active_leases": len(active_leases),
                "released_leases": len(released_leases),
                "expired_leases": len(expired_leases),
                "revoked_leases": len(revoked_leases),
                "active_claims": len(active_claims),
                "worktrees": len(worktrees),
                "parallel_batches": len(batches_enriched),
                "sequential_batches": scheduler_summary["sequential_batches"],
                "true_parallel_batches": scheduler_summary["parallel_batches"],
                "conflicts": len(conflicts),
                "failure_records": len(rec["failure_records"]),
                "recovery_attempts": len(rec["recovery_attempts"]),
            },
            "snapshot": snapshot,
            "task_cards": task_cards,
            "workers": workers,
            "leases": leases,
            "heartbeats": heartbeats[:50],
            "claims": claims,
            "worktrees": worktrees,
            "batches": batches_enriched,
            "integrations": integrations,
            "conflicts": conflicts,
            "reservations": reservations,
            "failure_records": rec["failure_records"],
            "recovery_attempts": rec["recovery_attempts"],
        }

    def get_metric_drilldown(
        self,
        metric_key: str,
        *,
        workflow_id: str | None = None,
        project_id: str | None = None,
        scope: str = "all",
        workspace_root: str | None = None,
        time_window: str = "all",
    ) -> dict[str, Any]:
        """Return underlying executions, commands, artifacts, events, or work items backing a metric."""
        sc = self._resolve_scope(
            workflow_id=workflow_id,
            project_id=project_id,
            scope=scope,
            workspace_root=workspace_root,
            time_window=time_window,
        )
        rec = self._collect_scoped_records(sc)
        records: list[dict[str, Any]] = []
        key = metric_key.strip().lower()
        availability = "available"
        missing_reason: str | None = None

        if key in {
            "agent_executions",
            "agent_reasoning_iterations",
            "work_item_attempts",
            "provider_requests",
            "provider_retry_attempts",
            "provider_fallbacks",
        }:
            for ex in rec["executions"]:
                fh = merge_attempt_history(ex.get("failover_history"), [])
                stats = count_provider_retry_metrics(fh)
                if key == "provider_retry_attempts" and stats["provider_retry_attempts"] == 0:
                    continue
                if key == "provider_fallbacks" and stats["provider_fallbacks"] == 0:
                    continue
                records.append(
                    {
                        "kind": "agent_execution",
                        "execution_id": ex.get("execution_id"),
                        "work_item_id": ex.get("work_item_id"),
                        "stage_id": ex.get("stage_id"),
                        "agent_id": ex.get("agent_id"),
                        "status": ex.get("status"),
                        "iterations_used": ex.get("iterations_used", 0),
                        "provider_requests": stats["provider_requests"],
                        "provider_retry_attempts": stats["provider_retry_attempts"],
                        "provider_fallbacks": stats["provider_fallbacks"],
                        "tool_calls_used": ex.get("tool_calls_used", 0),
                        "validation_status": ex.get("validation_status"),
                        "started_at": ex.get("started_at"),
                    }
                )
        elif key == "work_item_reexecutions":
            by_wi: dict[str, list[dict[str, Any]]] = {}
            for ex in rec["executions"]:
                wid_k = str(ex.get("work_item_id") or "")
                if wid_k:
                    by_wi.setdefault(wid_k, []).append(ex)
            for wid_k, exs in by_wi.items():
                if len(exs) <= 1:
                    continue
                for idx, ex in enumerate(exs[1:], start=2):
                    records.append(
                        {
                            "kind": "work_item_reexecution",
                            "execution_id": ex.get("execution_id"),
                            "work_item_id": wid_k,
                            "status": ex.get("status"),
                            "message": f"Re-execution #{idx} (total attempts={len(exs)})",
                            "started_at": ex.get("started_at"),
                        }
                    )
        elif key in {"tool_invocations", "tool_retries"}:
            has_budgets = any(
                isinstance((ex.get("timing_breakdown") or {}).get("budgets"), dict)
                for ex in rec["executions"]
            )
            has_tool_ev = any(
                str(getattr(ev, "event_type", "") or "") in {"agent.tool_call_completed", "agent.tool_call.completed"}
                for ev in rec["events"]
            )
            if key == "tool_retries" and rec["executions"] and not has_budgets and not has_tool_ev:
                availability = "unavailable"
                missing_reason = (
                    "Pre-Phase-4.5 execution records did not persist per-tool duplicate/retry telemetry."
                )
            for ex in rec["executions"]:
                tb = ex.get("timing_breakdown") or {}
                b = tb.get("budgets") if isinstance(tb, dict) else None
                dup = int(b.get("duplicate_tool_calls") or 0) if isinstance(b, dict) else 0
                if key == "tool_retries" and dup == 0:
                    continue
                if int(ex.get("tool_calls_used") or 0) > 0:
                    records.append(
                        {
                            "kind": "agent_execution",
                            "execution_id": ex.get("execution_id"),
                            "work_item_id": ex.get("work_item_id"),
                            "tool_calls_used": ex.get("tool_calls_used", 0),
                            "duplicate_tool_calls": dup,
                            "status": ex.get("status"),
                        }
                    )
        elif key in {"command_executions", "command_retries"}:
            cmd_summary = self._reconcile_command_records(
                command_execs=rec["command_executions"], events=rec["events"]
            )
            for cr in cmd_summary["records"]:
                if key == "command_retries" and not cr.get("is_retry"):
                    continue
                records.append(
                    {
                        "kind": "command_execution",
                        "execution_id": cr.get("execution_id") or cr.get("command_exec_id"),
                        "command_exec_id": cr.get("command_exec_id"),
                        "command_id": cr.get("command_id"),
                        "executable": cr.get("executable"),
                        "work_item_id": cr.get("work_item_id"),
                        "sandbox_id": cr.get("sandbox_id"),
                        "attempt": cr.get("attempt", 1),
                        "exit_code": cr.get("exit_code"),
                        "duration_ms": cr.get("duration_ms"),
                        "status": cr.get("status"),
                        "message": (
                            f"{cr.get('executable')} (cmd={cr.get('command_id')}, "
                            f"exit={cr.get('exit_code')}, sbx={cr.get('sandbox_id') or 'none'}, "
                            f"attempt={cr.get('attempt', 1)})"
                        ),
                    }
                )
        elif key in {
            "correction_cycles",
            "validations",
            "changeset_validation_attempts",
            "structured_output_corrections",
            "cancellations",
            "worker_dispatch_attempts",
            "manual_recovery_requests",
        }:
            match_types = {
                "correction_cycles": {"developer.correction_started"},
                "validations": {"developer.validation_passed", "developer.validation_failed"},
                "changeset_validation_attempts": {"developer.change_validated", "developer.change_rejected"},
                "structured_output_corrections": {"agent.output_validation_failed", "agent.output_validation.failed"},
                "cancellations": {
                    "sequential.worker_cancelled",
                    "parallel.worker_cancelled",
                    "agent.execution_cancelled",
                    "agent.execution.cancelled",
                    "workflow.cancelled",
                    "stage.cancelled",
                },
                "worker_dispatch_attempts": {"sequential.worker_started", "parallel.worker_started", "agent.dispatched"},
                "manual_recovery_requests": {"stage.manual_recovery_requested"},
            }[key]
            for ev in rec["events"]:
                if str(getattr(ev, "event_type", "") or "") in match_types:
                    records.append(
                        {
                            "kind": "workflow_event",
                            "event_id": ev.event_id,
                            "event_type": ev.event_type,
                            "work_item_id": ev.work_item_id,
                            "stage_id": ev.stage_id,
                            "timestamp": ev.timestamp.isoformat(),
                            "message": ev.message,
                            "metadata": ev.safe_metadata,
                        }
                    )
            if key == "structured_output_corrections" and not records:
                for ex in rec["executions"]:
                    if str(ex.get("validation_status") or "").lower() == "repaired":
                        records.append(
                            {
                                "kind": "agent_execution",
                                "execution_id": ex.get("execution_id"),
                                "work_item_id": ex.get("work_item_id"),
                                "stage_id": ex.get("stage_id"),
                                "status": ex.get("validation_status"),
                                "message": "Output schema repaired during agent execution",
                            }
                        )
            if key == "cancellations":
                for ex in rec["executions"]:
                    if str(ex.get("status") or "").lower() == "cancelled":
                        records.append(
                            {
                                "kind": "agent_execution",
                                "execution_id": ex.get("execution_id"),
                                "work_item_id": ex.get("work_item_id"),
                                "status": ex.get("status"),
                            }
                        )
        elif key == "failures":
            failed_wi_seen: set[str] = set()
            for ex in rec["executions"]:
                if str(ex.get("status") or "").lower() in _FAILED_EXECUTION_STATUSES:
                    if ex.get("work_item_id"):
                        failed_wi_seen.add(str(ex.get("work_item_id")))
                    records.append(
                        {
                            "kind": "agent_execution",
                            "execution_id": ex.get("execution_id"),
                            "work_item_id": ex.get("work_item_id"),
                            "stage_id": ex.get("stage_id"),
                            "status": ex.get("status"),
                            "error_category": ex.get("error_category"),
                            "message": ex.get("error_summary") or ex.get("status"),
                        }
                    )
            for wi in rec["work_items"]:
                if wi.status == WorkItemStatus.FAILED and wi.work_item_id not in failed_wi_seen:
                    records.append(
                        {
                            "kind": "work_item",
                            "work_item_id": wi.work_item_id,
                            "stage_id": wi.stage_id,
                            "status": wi.status.value,
                            "message": f"WorkItem '{wi.title}' failed",
                        }
                    )
        elif key in {"workflow_stage_retries", "manual_recovery_attempts"}:
            if sc["time_window"] == "all":
                for st in rec["stages"]:
                    auto_r = int(st.retry_count or 0)
                    man_r = int(st.manual_retry_count or 0)
                    if (key == "workflow_stage_retries" and auto_r > 0) or (
                        key == "manual_recovery_attempts" and man_r > 0
                    ):
                        records.append(
                            {
                                "kind": "workflow_stage",
                                "stage_id": st.stage_id,
                                "status": st.status.value,
                                "retry_count": auto_r,
                                "manual_retry_count": man_r,
                            }
                        )
            else:
                target_ev = "stage.retry_requested" if key == "workflow_stage_retries" else "stage.manual_recovery_requested"
                for ev in rec["events"]:
                    if str(getattr(ev, "event_type", "") or "") == target_ev:
                        records.append(
                            {
                                "kind": "workflow_event",
                                "event_id": ev.event_id,
                                "event_type": ev.event_type,
                                "stage_id": ev.stage_id,
                                "timestamp": ev.timestamp.isoformat(),
                                "message": ev.message,
                            }
                        )
        elif key == "artifacts":
            for a in rec["artifacts"]:
                records.append(
                    {
                        "kind": "artifact_version",
                        "execution_id": getattr(a, "artifact_id", ""),
                        "work_item_id": f"v{getattr(a, 'version', 1)} ({getattr(a, 'stage_id', '')})",
                        "status": getattr(a, "approval_status", "pending"),
                        "message": f"{getattr(a, 'artifact_type', '')} [{getattr(a, 'validation_status', 'valid')}]",
                    }
                )

        return {
            "contract_version": METRIC_CONTRACT_VERSION,
            "metric_key": metric_key,
            "definition": METRIC_DEFINITIONS.get(metric_key, {}),
            "availability": availability,
            "missing_reason": missing_reason,
            "workflow_id": workflow_id,
            "project_id": project_id,
            "scope": sc["scope"],
            "time_window": sc["time_window"],
            "scope_summary": {
                "scope_type": sc["scope_type"],
                "scope_id": sc["scope_id"],
                "scope_label": sc["scope_label"],
                "time_window": sc["time_window"],
            },
            "total": len(records),
            "records": records,
        }


__all__ = ["METRIC_CONTRACT_VERSION", "METRIC_DEFINITIONS", "ExecutionMonitorService", "validate_time_window"]
