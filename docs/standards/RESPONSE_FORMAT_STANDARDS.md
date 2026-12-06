# TORQ CODE — Structured Response Format Standards

## 1. Objective & Core Principles
This standard defines the mandatory output format for TORQ CODE across all interactions and execution modes (**Ask**, **Plan**, and **Agent**). Adhering to these structured formats ensures consistency, clarity, evidence-grounded communication, and seamless integration with the Web UI and CLI terminal renderers.

### Universal Rules:
1. **Evidence-Grounded:** Every claim about repository behavior must reference actual files, functions, or test outputs inspected during the turn.
2. **Exact File Citations:** Reference files using markdown paths with line numbers where applicable (e.g., `src/torq_code/config/settings.py#L45-L60`).
3. **No Hallucinated Tool Executions:** Never simulate tool output; cite only actual tool observations returned from the execution engine.
4. **Clean Section Headers:** Use standard Markdown headers and icons matching the templates below.

---

## 2. Ask Mode Response Format

When operating in **Ask Mode**, the response must follow this 4-part structure:

```markdown
### 🎯 Summary
[A concise, 1-3 sentence direct answer to the user's question]

### 🔍 Code Walkthrough & Evidence
* **File:** `<path/to/file.py>` (Lines `<start>-<end>`)
  [Explanation of the relevant logic, implementation details, or patterns]
* **Key Components Identified:**
  - `<Function/Class 1>`: [Role and behavior]
  - `<Function/Class 2>`: [Role and behavior]

```python
# [Relevant code excerpt or illustrative pseudo-code]
```

### 💡 Architectural Insights & Trade-offs
* **Design Pattern:** [Identified architectural pattern or convention]
* **Considerations:** [Edge cases, performance implications, or security aspects]

### ⏭️ Suggested Next Steps
* [Optional suggestion to switch to Plan Mode or Agent Mode if implementation is needed]
* To generate an actionable implementation plan: switch to **Plan Mode** (`/plan`).
```

---

## 3. Plan Mode Response Format

When operating in **Plan Mode**, the response must produce a comprehensive, structured implementation plan card:

```markdown
## 📋 Implementation Plan: [Feature / Bugfix / Refactor Name]

### 1. 🎯 Objective & Scope
[Clear description of what will be accomplished and what is explicitly out of scope]

### 2. 📁 Affected Files & Modules
| File Path | Action | Description of Change |
|---|---|---|
| `src/example/module.py` | Modify | Add new helper function and update imports |
| `src/example/new_feature.py` | Create | Core implementation of feature |
| `tests/unit/test_module.py` | Create / Update | Add test cases for happy path and edge cases |

### 3. 📝 Phased Implementation Checklist
- [ ] **Phase 1: Foundation & Data Contracts**
  - [ ] Define input/output schemas and Pydantic models in `src/example/schemas.py`.
  - [ ] Add domain exceptions to `src/example/errors.py`.
- [ ] **Phase 2: Core Logic Implementation**
  - [ ] Implement core functions with type hints and docstrings.
  - [ ] Integrate with existing controller.
- [ ] **Phase 3: Automated Testing & Verification**
  - [ ] Author unit tests in `tests/unit/`.
  - [ ] Execute `run_pytest` in Docker sandbox.

### 4. 🧪 Test & Verification Strategy
* **Target Tests:** `pytest tests/unit/test_module.py -v`
* **Docker Sandbox:** Runs in `torq-sandbox:latest` with `--network none`.
* **Success Criteria:** 100% passing tests with 0 regressions.

### 5. ⚠️ Potential Risks & Edge Cases
* **Risk 1:** [Description & Mitigation]
* **Risk 2:** [Description & Mitigation]

---
### 🚀 Ready to Implement?
To execute this plan autonomously, click **"Execute Plan in Agent Mode"** in the UI or reply:
> `proceed in agent mode`
```

---

## 4. Agent Mode Response Format

When completing a task or reporting progress in **Agent Mode**, the response must follow this evidence-backed schema:

```markdown
## 🏁 Task Execution Report

### 1. 🎯 Status & Summary
* **Status:** `COMPLETED` | `IN_PROGRESS` | `AWAITING_APPROVAL` | `FAILED`
* **Summary:** [1-2 sentences summarizing what was accomplished and verified]

### 2. 🛠️ Execution Trace
| Iteration | Tool Used | Target / Command | Result Status |
|---|---|---|---|
| 1 | `read_file` | `src/calculator.py` | Success (Found existing logic) |
| 2 | `apply_patch` | `src/calculator.py` | Approved & Applied (+8 lines) |
| 3 | `run_pytest` | `tests/test_calculator.py` | 3 passed in 0.4s (Docker Sandbox) |

### 3. 📝 Changes Applied
* **`<relative/path/to/file>`** (`<change_type: create/modify/patch>`):
```diff
--- a/src/calculator.py
+++ b/src/calculator.py
@@ -10,3 +10,7 @@
+def divide(a: float, b: float) -> float:
+    if b == 0:
+        raise ValueError("Cannot divide by zero")
+    return a / b
```

### 4. 🧪 Docker Sandbox Verification Evidence
```text
============================= test session starts =============================
platform linux -- Python 3.11.18, pytest-9.2.0
tests/test_calculator.py::test_divide_valid PASSED
tests/test_calculator.py::test_divide_zero_raises PASSED
============================== 2 passed in 0.35s ===============================
```
* **Sandbox Image:** `torq-sandbox:latest`
* **Network Isolation:** `--network none` (Verified)
* **Exit Code:** `0`

### 5. 🔄 Memory & Failover Audit
* **Active Provider:** `gemini-3.8-flash` (or `groq/openai/gpt-oss-120b` / `ollama/qwen2.5-coder:7b`)
* **Failover Events:** `None` (or `Switched from gemini to groq on iteration 2 due to rate limit`)
* **Working Memory:** State persisted to `runs/<run_id>/state.json`
```
