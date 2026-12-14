"""Sequential agent scheduler bridging workflow work items to Phase 2 runtime."""

from __future__ import annotations

import asyncio
import functools
import uuid
from typing import TYPE_CHECKING, Any

from torq_studio.errors import AgentExecutionError, DependencyResolutionError, WorkflowError
from torq_studio.orchestration.events import (
    EVENT_AGENT_COMPLETED,
    EVENT_AGENT_DISPATCHED,
    EVENT_AGENT_FAILED,
    WorkflowEventBus,
)
from torq_studio.orchestration.models import WorkItem, WorkItemStatus, utc_now
from torq_studio.runtime.contracts import (
    AgentContextItem,
    AgentExecutionResult,
    AgentInvocation,
    AgentStatus,
)
from torq_studio.runtime.registry import AgentRegistry, AgentRegistryError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from torq_studio.concurrency.contracts import ConcurrencyPolicy
    from torq_studio.concurrency.resource_manager import ResourceManager
    from torq_studio.config import StudioSettings
    from torq_studio.persistence.factory_store import FactoryStore


class AgentScheduler:
    """Dispatches eligible ``WorkItem`` tasks via ``AgentRegistry``.

    Defaults to ``max_concurrency == 1`` unless an explicit Phase 8
    ``ConcurrencyPolicy`` is configured.
    """

    def __init__(
        self,
        registry: AgentRegistry,
        store: FactoryStore,
        event_bus: WorkflowEventBus,
        settings: StudioSettings,
        *,
        concurrency_policy: ConcurrencyPolicy | None = None,
        resource_manager: ResourceManager | None = None,
    ) -> None:
        self._registry = registry
        self._store = store
        self._events = event_bus
        self._settings = settings
        self._concurrency_policy = concurrency_policy
        self._resource_manager = resource_manager

    @property
    def max_concurrency(self) -> int:
        """Maximum concurrent agent dispatches permitted by active policy."""
        if self._concurrency_policy is None or not self._concurrency_policy.enabled:
            return min(1, self._settings.max_concurrent_developers)
        return min(
            self._concurrency_policy.max_concurrent_agents,
            self._settings.max_concurrent_agents,
        )

    async def execute_read_only_batch(
        self,
        items: Sequence[WorkItem],
        *,
        project_id: str,
        workspace_root: str,
        stage_items: Sequence[WorkItem],
        context_items_by_id: dict[str, Sequence[AgentContextItem]] | None = None,
        cancellation_event: asyncio.Event | None = None,
    ) -> list[AgentExecutionResult]:
        """Dispatch independent non-mutating specialist work items up to policy cap."""
        from torq_studio.concurrency.execution_pool import BoundedExecutionPool

        for item in items:
            if item.assigned_agent_id == "developer_agent":
                raise WorkflowError(
                    "execute_read_only_batch forbids mutable developer_agent tasks without "
                    "isolated worktree & ownership coordinator.",
                    workflow_id=item.workflow_id,
                    stage=item.stage_id,
                )

        pool = BoundedExecutionPool(max_workers=max(1, self.max_concurrency))
        ctx_map = context_items_by_id or {}

        async def _run_single(wi: WorkItem) -> AgentExecutionResult:
            return await self.execute_work_item(
                wi,
                project_id=project_id,
                workspace_root=workspace_root,
                stage_items=stage_items,
                context_items=ctx_map.get(wi.work_item_id, ()),
                cancellation_event=cancellation_event,
            )

        raw = await pool.run_batch([functools.partial(_run_single, wi) for wi in items])
        out: list[AgentExecutionResult] = []
        for res in raw:
            if isinstance(res, BaseException):
                raise res
            out.append(res)
        return out

    def verify_agent_eligible(self, agent_id: str, *, workflow_id: str, stage_id: str) -> None:
        """Verify assigned agent exists and is enabled without silent substitution."""
        try:
            agent = self._registry.get_agent(agent_id)
        except (AgentRegistryError, AgentExecutionError) as exc:
            raise WorkflowError(
                f"Assigned agent '{agent_id}' is unavailable: {exc}",
                workflow_id=workflow_id,
                stage=stage_id,
                safe_detail="assigned agent unavailable",
            ) from exc
        if not agent.definition.enabled:
            raise WorkflowError(
                f"Assigned agent '{agent_id}' is disabled.",
                workflow_id=workflow_id,
                stage=stage_id,
                safe_detail="assigned agent disabled",
            )

    @staticmethod
    def verify_dependencies_satisfied(
        item: WorkItem,
        stage_items: Sequence[WorkItem],
    ) -> None:
        """Ensure all declared work-item dependencies have succeeded."""
        status_by_id = {wi.work_item_id: wi.status for wi in stage_items}
        for dep_id in item.dependencies:
            dep_status = status_by_id.get(dep_id)
            if dep_status is None:
                raise DependencyResolutionError(
                    f"WorkItem '{item.work_item_id}' depends on missing item '{dep_id}'.",
                    workflow_id=item.workflow_id,
                    stage=item.stage_id,
                )
            if dep_status != WorkItemStatus.SUCCEEDED:
                raise DependencyResolutionError(
                    f"WorkItem '{item.work_item_id}' dependency '{dep_id}' is "
                    f"'{dep_status.value}', not 'succeeded'.",
                    workflow_id=item.workflow_id,
                    stage=item.stage_id,
                )

    async def execute_work_item(
        self,
        item: WorkItem,
        *,
        project_id: str,
        workspace_root: str,
        stage_items: Sequence[WorkItem],
        context_items: Sequence[AgentContextItem] = (),
        cancellation_event: asyncio.Event | None = None,
    ) -> AgentExecutionResult:
        """Invoke the assigned ``BaseAgent`` sequentially and persist execution telemetry."""
        self.verify_dependencies_satisfied(item, stage_items)
        self.verify_agent_eligible(
            item.assigned_agent_id,
            workflow_id=item.workflow_id,
            stage_id=item.stage_id,
        )
        agent = self._registry.get_agent(item.assigned_agent_id)

        execution_id = f"exec-{uuid.uuid4().hex[:12]}"
        item.execution_id = execution_id
        self._store.save_work_item(item)

        payload: dict[str, Any] = dict(item.input_payload)
        payload.setdefault("work_item_id", item.work_item_id)
        payload.setdefault("title", item.title)
        payload.setdefault("description", item.description)
        if item.target_files:
            payload.setdefault("target_files", list(item.target_files))
        if item.acceptance_criteria:
            payload.setdefault("acceptance_criteria", list(item.acceptance_criteria))

        invocation = AgentInvocation(
            execution_id=execution_id,
            agent_id=item.assigned_agent_id,
            workspace_root=workspace_root,
            project_id=project_id,
            workflow_id=item.workflow_id,
            task_id=item.work_item_id,
            correlation_id=item.workflow_id,
            input_payload=payload,
            context_items=list(context_items),
        )

        req_provider, req_model, _ = agent.executor.resolve_routing(agent.definition, invocation)

        started_at = utc_now()
        # Persist pre-dispatch execution record including requested provider/model so crashes or timeouts
        # retain accurate routing telemetry and are cleanly detected by RecoveryManager.
        self._store.record_agent_execution(
            execution_id=execution_id,
            workflow_id=item.workflow_id,
            stage_id=item.stage_id,
            work_item_id=item.work_item_id,
            agent_id=item.assigned_agent_id,
            status="running",
            started_at=started_at,
            requested_provider=req_provider,
            requested_model=req_model,
        )

        input_artifacts = [
            {
                "artifact_id": ci.metadata.get("artifact_id", ci.source_ref),
                "version": ci.metadata.get("version"),
                "artifact_type": ci.metadata.get("artifact_type"),
            }
            for ci in context_items
            if ci.source_type == "artifact"
        ]
        self._events.emit(
            workflow_id=item.workflow_id,
            project_id=project_id,
            stage_id=item.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_AGENT_DISPATCHED,
            actor_type="scheduler",
            actor_id="sequential_scheduler",
            safe_metadata={
                "execution_id": execution_id,
                "agent_id": item.assigned_agent_id,
                "agent_version": agent.definition.version,
                "requested_provider": req_provider,
                "requested_model": req_model,
                "input_artifacts": input_artifacts,
            },
            message=f"Dispatched agent '{item.assigned_agent_id}' for '{item.title}'",
        )

        try:
            result = await agent.execute(invocation, cancellation_event=cancellation_event)
        except asyncio.CancelledError:
            completed_at = utc_now()
            duration_ms = max(0.0, (completed_at - started_at).total_seconds() * 1000.0)
            self._store.record_agent_execution(
                execution_id=execution_id,
                workflow_id=item.workflow_id,
                stage_id=item.stage_id,
                work_item_id=item.work_item_id,
                agent_id=item.assigned_agent_id,
                status=AgentStatus.CANCELLED.value,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                requested_provider=req_provider,
                requested_model=req_model,
                error_category="cancelled",
                errors=[{"code": "cancelled", "message": "Agent execution cancelled before completion."}],
                output_preview="Agent execution cancelled.",
            )
            raise
        except Exception as exc:
            completed_at = utc_now()
            duration_ms = max(0.0, (completed_at - started_at).total_seconds() * 1000.0)
            self._store.record_agent_execution(
                execution_id=execution_id,
                workflow_id=item.workflow_id,
                stage_id=item.stage_id,
                work_item_id=item.work_item_id,
                agent_id=item.assigned_agent_id,
                status=AgentStatus.MODEL_FAILED.value,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                requested_provider=req_provider,
                requested_model=req_model,
                error_category="runtime_exception",
                errors=[{"code": type(exc).__name__, "message": str(exc)}],
                output_preview=str(exc)[:500],
            )
            raise

        self._store.record_agent_execution(
            execution_id=result.execution_id,
            workflow_id=item.workflow_id,
            stage_id=item.stage_id,
            work_item_id=item.work_item_id,
            agent_id=result.agent_id,
            status=result.status.value,
            started_at=result.started_at,
            completed_at=result.completed_at,
            duration_ms=result.duration_ms,
            requested_provider=result.requested_provider or req_provider,
            requested_model=result.requested_model or req_model,
            actual_provider=result.actual_provider,
            actual_model=result.actual_model,
            fallback_used=result.fallback_used,
            fallback_reason=result.fallback_reason,
            iterations_used=result.iterations_used,
            tool_calls_used=result.tool_calls_used,
            validation_status=result.validation_status.value,
            errors=[e.model_dump(mode="json") for e in result.errors],
            output_preview=result.output,
            attempt_id=result.attempt_id,
            attempt_order=result.attempt_order,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            total_tokens=result.total_tokens,
            timeout_stage=result.timeout_stage,
            error_category=result.error_category,
            http_status=result.http_status,
            retry_count=result.retry_count,
            rate_limit=result.rate_limit,
            failover_history=result.failover_history,
            timing_breakdown={
                **dict(result.timing_breakdown or {}),
                **({"budgets": dict(result.budget_summary)} if result.budget_summary else {}),
            },
        )

        if result.status == AgentStatus.SUCCEEDED:
            self._events.emit(
                workflow_id=item.workflow_id,
                project_id=project_id,
                stage_id=item.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_AGENT_COMPLETED,
                actor_type="agent",
                actor_id=result.agent_id,
                safe_metadata={
                    "execution_id": result.execution_id,
                    "agent_id": result.agent_id,
                    "agent_version": agent.definition.version,
                    "requested_provider": result.requested_provider,
                    "requested_model": result.requested_model,
                    "actual_provider": result.actual_provider,
                    "actual_model": result.actual_model,
                    "validation_status": result.validation_status.value,
                    "duration_ms": result.duration_ms,
                    "iterations_used": result.iterations_used,
                    "tool_calls_used": result.tool_calls_used,
                    "input_artifacts": input_artifacts,
                },
                message=f"Agent '{result.agent_id}' completed '{item.title}'",
            )
        else:
            err_msg = result.errors[0].message if result.errors else result.status.value
            self._events.emit(
                workflow_id=item.workflow_id,
                project_id=project_id,
                stage_id=item.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_AGENT_FAILED,
                actor_type="agent",
                actor_id=result.agent_id,
                safe_metadata={
                    "execution_id": result.execution_id,
                    "agent_id": result.agent_id,
                    "agent_version": agent.definition.version,
                    "requested_provider": result.requested_provider,
                    "requested_model": result.requested_model,
                    "actual_provider": result.actual_provider,
                    "actual_model": result.actual_model,
                    "validation_status": result.validation_status.value,
                    "duration_ms": result.duration_ms,
                    "status": result.status.value,
                    "error": err_msg,
                    "input_artifacts": input_artifacts,
                },
                message=f"Agent '{result.agent_id}' failed '{item.title}': {err_msg}",
            )
        return result


__all__ = ["AgentScheduler"]
