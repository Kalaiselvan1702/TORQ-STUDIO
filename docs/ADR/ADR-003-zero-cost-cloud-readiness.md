# ADR-003: Zero-Cost Cloud Readiness & Control/Worker Plane Separation

## Status
Accepted

## Context
TORQ CODE is architected for zero-additional-cost operation, enabling local developers and cloud deployments to run autonomously without incurring billable infrastructure charges. When migrating or extending from local execution to cloud environments (e.g., self-hosted GCP, AWS free tiers, Render/Fly.io free plans, or GitHub Actions runners), the architecture must maintain strict separation between the control plane and the worker execution plane while eliminating hardcoded secrets and external state dependencies.

## Decision
1. **Control Plane vs. Worker Execution Plane Separation:**
   - **Control Plane:** The FastAPI server / CLI orchestrates agent state, manages conversation history, controls user approvals, and handles model gateway routing (Gemini 3.8 Flash Free Tier → Groq Free Tier → Ollama).
   - **Worker Execution Plane:** Sandboxed Docker containers execute code compile and test jobs on isolated worker nodes without access to control plane tokens or credentials.
2. **Server-Side Secret Management:**
   - All credentials (`GEMINI_API_KEY`, `GROQ_API_KEY`) are read strictly from process environment variables or `.env` via `Settings`.
   - `Settings` utilizes Pydantic `SecretStr` to prevent token leakage in logs, tracebacks, terminal output, or API endpoints.
3. **Stateless Runs with Serializable Run State:**
   - Each execution task generates an isolated run identifier (UUIDv4) and persists self-contained execution event logs in `runs/<run_id>/state.json`.
   - No external database is required for single-agent operation; this enables zero-dependency ephemeral deployment.
4. **Zero-Cost Cloud Deployment Targets:**
   - Local: Docker Desktop + Ollama (100% free, offline capable).
   - Remote: Linux VM (Free Tier e.g. Oracle Cloud Free Tier / AWS EC2 t4g / GCP e2-micro) running Docker and proxying to free Gemini / Groq API endpoints.

## Consequences
- Clean separation allows cloud workers to scale independently of the orchestrator.
- Zero billable dependencies preserve the core commitment of $0 operating cost.
