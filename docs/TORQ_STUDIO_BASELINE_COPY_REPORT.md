# TORQ STUDIO — Baseline Copy & Duplication Verification Report

**Generated:** 2026-12-06 15:38:40  
**Phase:** Phase 0 — Safe TORQ CODE Duplication & Workspace Separation  
**Status:** VERIFIED COMPLETE (0 missing, 0 extra, 0 SHA-256 mismatches)

---

## 1. Source & Destination Summary

| Attribute | Verified Value |
| :--- | :--- |
| **Source Directory (Read-Only Original)** | `E:\Aiver\TORQ CODE` |
| **Destination Directory (New Independent Project)** | `E:\Aiver\TORQ STUDIO` |
| **Source Git Branch** | `feature/v0.2.0-remediation` |
| **Source Git Commit** | `8886e2e898f153412b554d7fad437101a070fccc` |
| **Source Git Remote** | `https://github.com/Kalaiselvan1702/TORQ-Code.git` |
| **Copied Files Verified** | `168` / `168` (`12,794,646` bytes total) |
| **Copied Directories Created** | `41` |
| **Missing Files** | `0` |
| **Unexpected Extra Files** | `0` |
| **Size / SHA-256 Hash Mismatches** | `0` |
| **Original `.git/` Copied?** | `No` (`.git` absent at copy verification time) |
| **Host `.env` Secrets Copied?** | `No` (`.env` excluded; `.env.example` preserved) |

---

## 2. Structural & Security Verification Checklist

- **Python Source Tree (`src/`):** Verified `63` files copied cleanly (`src/torq_code/*`, including agent, cli, config, execution, gateway, providers, tools, ui, workspace, and vendored static assets).
- **Test Suite (`tests/`):** Verified `35` files copied cleanly (`tests/unit/*`, `tests/integration/*`, `conftest.py`).
- **Documentation & Submission Assets (`docs/`):** Verified `36` files copied cleanly (`docs/ADR/*`, `docs/reports/*`, `docs/submission/*` V1 & V2 reports, diagrams, screenshots).
- **Build, Container & CI Configs:** Verified `pyproject.toml`, `README.md`, `.gitignore`, `.env.example`, `Dockerfile`, `.dockerignore`, `compose.yaml`, `docker/sandbox.Dockerfile`, `.github/workflows/ci.yml`, planning/audit documents, and local test fixtures (`SampleTest1/`, `SampleTest2/`, `test_workspace/` without `.torq/` or caches).
- **Original Project Protection Check:** Confirmed `E:\Aiver\TORQ CODE` remains on branch `feature/v0.2.0-remediation` at commit `8886e2e898f153412b554d7fad437101a070fccc` with unchanged staged `docs/submission/` status (`19` entries) and untouched `src/` and `tests/`.

---

## 3. Excluded Generated & Sensitive Artifacts (26 Entries)

| Kind | Excluded Relative Path |
| :--- | :--- |
| Directory | `.git` |
| Directory | `.pytest_cache` |
| Directory | `.torq` |
| Directory | `runs` |
| File (Sensitive/Excluded) | `.env` |
| Directory | `SampleTest1/.torq` |
| Directory | `SampleTest1/calculator/__pycache__` |
| Directory | `SampleTest2/.torq` |
| Directory | `SampleTest2/calculator/__pycache__` |
| Directory | `src/torq_code/__pycache__` |
| Directory | `src/torq_code/agent/__pycache__` |
| Directory | `src/torq_code/cli/__pycache__` |
| Directory | `src/torq_code/config/__pycache__` |
| Directory | `src/torq_code/execution/__pycache__` |
| Directory | `src/torq_code/gateway/__pycache__` |
| Directory | `src/torq_code/providers/__pycache__` |
| Directory | `src/torq_code/tools/__pycache__` |
| Directory | `src/torq_code/ui/__pycache__` |
| Directory | `src/torq_code/workspace/__pycache__` |
| Directory | `test_workspace/.torq` |
| Directory | `test_workspace/tests/.torq` |
| Directory | `test_workspace/tests/__pycache__` |
| Directory | `test_workspace/tests/Web_Example/.torq` |
| Directory | `tests/__pycache__` |
| Directory | `tests/integration/__pycache__` |
| Directory | `tests/unit/__pycache__` |

---

## 4. Complete SHA-256 File Verification Inventory (168 Files)

| # | Relative Path | Size (Bytes) | SHA-256 Digest | Match |
| ---: | :--- | ---: | :--- | :---: |
| 1 | `.dockerignore` | 150 | `2b31062ad9f20c5b120229d14e0fddadce08f79b341348778debfc0f1954b666` | PASS |
| 2 | `.env.example` | 854 | `a940f49b36eeed251e78c1c0437a4d2d56ee883bf63133e6d6db5ad787c103ab` | PASS |
| 3 | `.github/workflows/ci.yml` | 2123 | `1dca44001e6466093b2bc6f27c329f334d352b4b5db0a415be65fc83eac71f38` | PASS |
| 4 | `.gitignore` | 509 | `4e536d2a52343f6519c143aac1c3c374002c84ead28af325cdb11a211e078fa5` | PASS |
| 5 | `Dockerfile` | 1130 | `31116d14ecc7b54f42dae3cd699a84586d42ed4e4cc283c2c783793c27a12781` | PASS |
| 6 | `README.md` | 9711 | `fa9eb0173e99010ba49c802c315ca8830483bc6d9e92c26a32bfcf5860e1d8ef` | PASS |
| 7 | `SampleTest1/README.md` | 54 | `8b18814fe5348a97306fe7080565243d4e9a07758f2a3ca7ef0e84acdf14a871` | PASS |
| 8 | `SampleTest1/calculator/__init__.py` | 402 | `d06d5051b70677cbe31870ce7d122afe67908e3cec5180ea68bcc204a720cde6` | PASS |
| 9 | `SampleTest1/calculator/cli.py` | 923 | `a90c101ee8658ca3e481a90c589024fd700b1588cc54428351f636f2eba7943b` | PASS |
| 10 | `SampleTest1/calculator/operations.py` | 679 | `09584630200ab239098c318613f59dd291ab1b2a3849ad073ee943b14070912f` | PASS |
| 11 | `SampleTest1/tests/test_operations.py` | 520 | `ba9bf5ed62289765e3122f333ce1d9ff4aef07f3f0103bfdedfbb10951f62879` | PASS |
| 12 | `SampleTest2/README.md` | 920 | `4a29265f82e9662dc4fa7b7ef2dcd00447c138379398c1c3021c659a78a6529c` | PASS |
| 13 | `SampleTest2/calculator/__init__.py` | 366 | `1a36bf5a8848d6fff9083a8d0df23614addda86999528695aee53ebb0b7d56a7` | PASS |
| 14 | `SampleTest2/calculator/__main__.py` | 207 | `d9a1a895e72e03bffa8cdc94ee43663d06b3c3b3a5ed73ccd4b125d318be4ebb` | PASS |
| 15 | `SampleTest2/calculator/cli.py` | 1759 | `34eac98af497f34ac0bbad212a018eba822cd546db266894660f95c7ac61fefe` | PASS |
| 16 | `SampleTest2/calculator/core.py` | 1748 | `1e26e3af640c2ea78a1f3b37ccadfe366e5d036b218ef34be18d8dd6e65a898c` | PASS |
| 17 | `SampleTest2/tests/test_cli.py` | 1419 | `caf66a8c02760a31503a1749c36a7f202716f5b3a3da3bfb5789acf861b33807` | PASS |
| 18 | `SampleTest2/tests/test_core.py` | 1547 | `b665ab8acfbb02bd8713cb1955187e108032232c28ae2856fe59029b1d8d4760` | PASS |
| 19 | `TORQ_Audit_Report_ChatGPT.md` | 39510 | `0214a7831b116ce805535c7a3f5ac99506d61db215dc97d03c231b5efd2f7734` | PASS |
| 20 | `TORQ_CODE_ANTIGRAVITY_EXECUTION_SEQUENCE.md` | 22731 | `3e20b62deabd56a5ae0d7a143b394d57bc4b4c5cb8c98879b853bfaf289ede0f` | PASS |
| 21 | `TORQ_CODE_ANTIGRAVITY_INITIALIZATION_MASTER_PROMPT_v4.md` | 54065 | `dba2bc59de8d8ee2d55ff8ce401e18b5350a83018d49969c74f6aca791c09583` | PASS |
| 22 | `TORQ_CODE_Antigravity_Prompt_v3.md` | 57717 | `6ff85546a31e4db87ff844e957010fe97f4bb170b90ac635150d94b577f15e84` | PASS |
| 23 | `TORQ_Combined_Engineering_Blueprint.md` | 87700 | `0a999bde9bc8d7362476cbc85c6f7b36cb829fce3853b2e5f76d2fbbd5a24cec` | PASS |
| 24 | `TORQ_EXECUTION_STATE.md` | 3352 | `ea34e75ba56aa6fa4f9289d22d40c20c45282439ec6625512bf68ee105242d9c` | PASS |
| 25 | `TORQ_HANDOFF.md` | 2233 | `6166a4aea6ab28bef11ff9b5e0a13f0fa3627b9985bfedd41b585e6d0c587d22` | PASS |
| 26 | `compose.yaml` | 1051 | `e13b5e04c26cfedd0878bbd0b13f7b4ccf714041b5d3788ec6336410346e824b` | PASS |
| 27 | `docker/sandbox.Dockerfile` | 500 | `979d87fcc5734be2fef58888881658889cd4360da7f747b748507fb714a564eb` | PASS |
| 28 | `docs/ADR/ADR-001-runtime-model-cascade.md` | 1415 | `31f56bd443ffd3af481314b427a214e5b311c67ef800eecef7244fbdf4eb93c9` | PASS |
| 29 | `docs/ADR/ADR-002-docker-sandbox-security-boundary.md` | 2126 | `a3ca876b344023e3d04d2be7b42277253dcaf6ffbf3b5184ae1fb4acb73557f1` | PASS |
| 30 | `docs/ADR/ADR-003-zero-cost-cloud-readiness.md` | 2161 | `f98ebe9e213ae161291a022a0af6e67285c88e977fc1bbd7faa399b02612d159` | PASS |
| 31 | `docs/DEFECT_REGISTER.md` | 2516 | `20264a8539cf988c25c3211d7878e1bb800d577abaa96f42226832bc4be86c43` | PASS |
| 32 | `docs/PROJECT_1_EXPLAINER_VIDEO_SCRIPT.md` | 6483 | `98be7f2bb648262817814c14a6c4ae788c1b69286096edc6f943e12c75eb24f5` | PASS |
| 33 | `docs/PROJECT_1_TECHNICAL_REPORT.md` | 22492 | `d3f4fa1fd1c9a8947be848604df45f93e41d1a5935148c04fc906afd39b24ce6` | PASS |
| 34 | `docs/PROJECT_1_VIVA_PREPARATION.md` | 17025 | `2c90500aefd8fdd6c27e5f4f3d3d74368af831ecd03ac1a1b3be4f69937f88ab` | PASS |
| 35 | `docs/modes/AGENT_MODE.md` | 4519 | `76d4321f0ad1780dc010dd3151b87588ae21dc10f35168f0451f1d2a2098431e` | PASS |
| 36 | `docs/modes/ASK_MODE.md` | 3445 | `d02531fc155b6df0f1d1246c46cba109ad7c75e30e087a77effe33eba4de5058` | PASS |
| 37 | `docs/modes/PLAN_MODE.md` | 3984 | `4ae6aea53f88fcdc2cb2fb6e3e5161b153992d4ea2b35006d033273fe9370089` | PASS |
| 38 | `docs/reports/PROJECT_WORKSPACE_SETTINGS_REPAIR.md` | 7867 | `7ae63f2ecaf5224430f9a15358c749813130a94086f8c8ebe3adb3ba9fc6c27c` | PASS |
| 39 | `docs/reports/TORQ_CODE_DEPLOYMENT_READINESS_AUDIT.md` | 54340 | `379566228bba1f2aaf9860c49be7592df03fe904fff49f4afcda25fff072e72d` | PASS |
| 40 | `docs/reports/TORQ_CODE_V0.2.0_FINAL_AUDIT.md` | 9410 | `f6195badcfe1b945ab38cf29c442445c378d2bcb6efcb9187a4461bfbaa94aa7` | PASS |
| 41 | `docs/reports/TORQ_CODE_V0.2.0_IMPLEMENTATION_LOG.md` | 28792 | `8c716322272eab169c0a72bc8923538936c0f56aa4be14a4cc1c7ea4ca6ac6b1` | PASS |
| 42 | `docs/reports/TORQ_CODE_V0.2.0_PROJECT_1_FINAL_EVALUATION.md` | 5429 | `7437a01e3aed41ded8ea2c6546db3ea5e273a57918ff958877f8b2fc0af2ef28` | PASS |
| 43 | `docs/reports/evidence/demo10_live_dashboard.png` | 195602 | `79b0f8780ac46d0e852d9dfd5c0a9bcb791b614324e4e640a8cdc0f075a760ed` | PASS |
| 44 | `docs/standards/RESPONSE_FORMAT_STANDARDS.md` | 5541 | `901a5ed0a9105a500bb25f9198cb2e42f7b91f75d84a02fba922e82aa258217c` | PASS |
| 45 | `docs/submission/TORQ_CODE_PROJECT_1_TECHNICAL_REPORT.docx` | 1701744 | `6c97b5a637ad3d0ea653a0e1a33a186aae4361131d303821b8fcdde43973864e` | PASS |
| 46 | `docs/submission/TORQ_CODE_PROJECT_1_TECHNICAL_REPORT.md` | 71447 | `dcc5ce982208ffc2fedd5538d3bb331b8644229b3ea0afcf37248019974f9fa7` | PASS |
| 47 | `docs/submission/TORQ_CODE_PROJECT_1_TECHNICAL_REPORT.pdf` | 2198699 | `44dcad200d84180ef0a38e6d6b02f5e65acc5b6c19982d26635828e0b747f5c4` | PASS |
| 48 | `docs/submission/TORQ_CODE_PROJECT_1_TECHNICAL_REPORT_V2.docx` | 1718763 | `f307940861b349e361aaf573d535b6819efa587c2d1e66544287eaae9af3bf84` | PASS |
| 49 | `docs/submission/TORQ_CODE_PROJECT_1_TECHNICAL_REPORT_V2.md` | 60249 | `924fb610a262a59a76d338d69ff5b11a935d7db6a315008cff53f7a42c8d70ae` | PASS |
| 50 | `docs/submission/TORQ_CODE_PROJECT_1_TECHNICAL_REPORT_V2.pdf` | 2155147 | `0955e69f67e59972a19dd8e66539d69b0b91795c2d5e2afdfaf8e7b3820bcb62` | PASS |
| 51 | `docs/submission/assets/diagrams/fig_01_system_architecture.png` | 240098 | `56eba04e4be92ad263046fd73854861d9ca7cd57bb0896702682282d34c32beb` | PASS |
| 52 | `docs/submission/assets/diagrams/fig_02_agent_execution_lifecycle.png` | 134124 | `d29c76d3e03884e431af8d30a8200190dabf54e720017fb4b83fc797543fbd4c` | PASS |
| 53 | `docs/submission/assets/diagrams/fig_03_mode_state_transitions.png` | 112991 | `4cd0ba23a75f222b477a62bf5401a976e65265e0eedf1e5fd1acb3d04f6bb6f0` | PASS |
| 54 | `docs/submission/assets/diagrams/fig_04_model_gateway_routing.png` | 145607 | `f3f601fc0dac1a44b2382a0556ad754651e9d327af5487c7ab387612b5c78d06` | PASS |
| 55 | `docs/submission/assets/diagrams/fig_05_tool_permission_pipeline.png` | 108606 | `711f512ac13d04e43e4b6227b09cbd9658cb44e33baa52502df3d7a9245bcaac` | PASS |
| 56 | `docs/submission/assets/diagrams/fig_06_snapshot_lifecycle.png` | 118945 | `467187c5bf417da5babfecdc107c03fbbbd19236b823fece7ee67f23f045989d` | PASS |
| 57 | `docs/submission/assets/diagrams/fig_07_docker_sandbox_architecture.png` | 135476 | `4fcfcae7dae7649bb7610ed4571142c681346f00bf1728686b8f075c022b4598` | PASS |
| 58 | `docs/submission/assets/diagrams/fig_08_persistence_checkpoint_lifecycle.png` | 99059 | `e789289c2252834c4ffead619c903799c0869edb8f76f53a3e91ab8bd44b87af` | PASS |
| 59 | `docs/submission/assets/diagrams/fig_12_test_coverage_distribution.png` | 106473 | `adffe0daedc17f83c55db86b809b97063e1277011250b22c3dcfa4a071d28f13` | PASS |
| 60 | `docs/submission/assets/screenshots/fig_ui_ask_synthesis_view.png` | 156724 | `374629ff36f443d375d1562042e123c3b32b34376abb0fc514e62d2bfd7e3d7d` | PASS |
| 61 | `docs/submission/assets/screenshots/fig_ui_config_health_modal.png` | 162489 | `530e30f079619214274062e08e834a67a2633d3a359d5a7f9e9b09340dc11032` | PASS |
| 62 | `docs/submission/assets/screenshots/fig_ui_demo10_dashboard.png` | 195602 | `79b0f8780ac46d0e852d9dfd5c0a9bcb791b614324e4e640a8cdc0f075a760ed` | PASS |
| 63 | `docs/submission/assets/screenshots/fig_ui_welcome_dashboard.png` | 122418 | `343f8cf0af9e96657caa68f430b9dc4cd13b6127474a1e8a5e8e6074df5637fd` | PASS |
| 64 | `pyproject.toml` | 1291 | `b0881279898df5ed2c670b36376485ccb652d9e5d61ea6e8f1ad3494d105efc4` | PASS |
| 65 | `src/torq_code/__init__.py` | 99 | `86e99d0a459fd947b17bcbb83fb2a5ca3116b8f8f2910e7181b8c8fb73fd3352` | PASS |
| 66 | `src/torq_code/__main__.py` | 127 | `a30e2808fe082ff12408d5fddfc684c051ee9b60165afa411537e9d6da5a60b7` | PASS |
| 67 | `src/torq_code/agent/__init__.py` | 872 | `db87d2892a31e56339339e6e1edde824e49c475c89a6d21529022b21424825f7` | PASS |
| 68 | `src/torq_code/agent/action_protocol.py` | 7391 | `ce45af063e1803e850f8e238b99062c7d569a89a89733be736405f75305ac707` | PASS |
| 69 | `src/torq_code/agent/checklist.py` | 13469 | `fccbf3720d1ba97a3253e5cf7f97c13d3e17184ca84a48f1371f21a7fbe5a267` | PASS |
| 70 | `src/torq_code/agent/checkpoint.py` | 9730 | `8d37d8116d3149711927b3829b00ded3b62510dc7ab0fe9ef8c071adb452f2dc` | PASS |
| 71 | `src/torq_code/agent/constraints.py` | 17406 | `a182b2cdddd60b340912383bf77dc5a92aaad308ba05891330ea4be29f88626d` | PASS |
| 72 | `src/torq_code/agent/controller.py` | 92947 | `547e5997ab0b536ee66a55d77a954b37aa9f073ca9ff5277d4b3c9766a42ed2a` | PASS |
| 73 | `src/torq_code/agent/events.py` | 6845 | `3737a15841e65592b992615fe65eb9482ba4435e35833cdd7248d01366d1ad58` | PASS |
| 74 | `src/torq_code/agent/memory.py` | 9398 | `391562631fe04effbef96f006294eb95237bcfeacd3842baa28740efa1911dfc` | PASS |
| 75 | `src/torq_code/agent/state.py` | 7566 | `0470336e43909075f6815cd506c6aa1bd84db97caf57aed05f887786ba764053` | PASS |
| 76 | `src/torq_code/cli/__init__.py` | 25177 | `012da989d152994345409403b6b430cb17387d1f372a95b7e264693e7b334692` | PASS |
| 77 | `src/torq_code/cli/__main__.py` | 130 | `39a6bfe5ce8d3b531066b45e28048ed6a88dc8967e482df41cce480a15bd4af9` | PASS |
| 78 | `src/torq_code/cli/app.py` | 91 | `8e7c5935a0c836a1ef70f26700b84c0450ce08d0e75275c8e1f192a360d48f2c` | PASS |
| 79 | `src/torq_code/config/.env.example` | 854 | `a71fecb440768584cc4add76e695ada43dc93ed2b05176d0e9a6bc9ddaf053e1` | PASS |
| 80 | `src/torq_code/config/__init__.py` | 7169 | `d6392dfed4d5c7d3bbac674c24381ff995e0883108af8df8e0d8bd2ae862d1cc` | PASS |
| 81 | `src/torq_code/config/settings.py` | 167 | `603e3eec96e6b2a5032009e2782c7d4d079bbd187ab19f037d548d8cb2cb0c1a` | PASS |
| 82 | `src/torq_code/errors.py` | 6520 | `1b4afd6aab55cb478bcabceb7e70a746cffd8b0dc1ee7e95e4a622252ebf0e3e` | PASS |
| 83 | `src/torq_code/execution/__init__.py` | 757 | `050c7c06f357feb9d1f17764cf3055af900a7204c131d463e73f2bcb466c03de` | PASS |
| 84 | `src/torq_code/execution/contracts.py` | 1659 | `3ed55efdbd4c1daa06147674b7b3ef96ce54dc17e355dffd572e949c97ca6663` | PASS |
| 85 | `src/torq_code/execution/docker_manager.py` | 16419 | `5283011ff945b242094a43641582921bc2b83b077d933d3c5ceaaf187e34955c` | PASS |
| 86 | `src/torq_code/execution/process.py` | 5532 | `6936f8176ab62cf8bfddb7443311f1c923debcc17c10176403044ddecb2f95c6` | PASS |
| 87 | `src/torq_code/execution/sandbox.Dockerfile` | 500 | `979d87fcc5734be2fef58888881658889cd4360da7f747b748507fb714a564eb` | PASS |
| 88 | `src/torq_code/execution/sandbox.py` | 13911 | `c583a87d9cc64f55cfb699bfdc875e5a3db178c69fc613cb487d99e768417c5c` | PASS |
| 89 | `src/torq_code/gateway/__init__.py` | 5048 | `0c180121bad785bec3bfb05fbc80a03abd162adb51f6b33a702142cf2af4dcc9` | PASS |
| 90 | `src/torq_code/gateway/circuit_breaker.py` | 5186 | `b34342ce683082c66c857a9f1673fc80848c8b20c5007441baf1a0c7b5f132b6` | PASS |
| 91 | `src/torq_code/gateway/contracts.py` | 617 | `4c393f83742b09e730622ded96c4983d7d93a7668f6fa9afd40614f5c99c008f` | PASS |
| 92 | `src/torq_code/gateway/error_classifier.py` | 4575 | `431c0d8f11765f91de876cb7dcaac92ad8a44b864ed976ede84d915f1c8d8a3d` | PASS |
| 93 | `src/torq_code/gateway/model_gateway.py` | 20934 | `36ae8a0b912aebe90c15a8323a18cf8cdaa53d87d41c45446f786376d32bca26` | PASS |
| 94 | `src/torq_code/gateway/model_registry.py` | 10138 | `5fc1246e3658319b54c6560bb796f6d51f5083244187a23bf7aba2889a10cc96` | PASS |
| 95 | `src/torq_code/main.py` | 98 | `b9ca553c9bb2494673f5520399987da39c0881a063bbb7ce6554e8138d516d61` | PASS |
| 96 | `src/torq_code/providers/__init__.py` | 1699 | `c44db80a6e0304162743b4e21394bdc1fde3091b028488eb75fdd55e7b539b1d` | PASS |
| 97 | `src/torq_code/providers/base.py` | 121 | `752e037d3c0111a5b0d28b58b53d1bf18609a2b012dae2acbdf0d523a881327b` | PASS |
| 98 | `src/torq_code/providers/gemini_provider.py` | 24672 | `9f6a07c0618e31e5b3d7ff358062d0b41352660db291c4da28d4f339ad0bc40f` | PASS |
| 99 | `src/torq_code/providers/groq_provider.py` | 22244 | `11bcc83166a73dbc6f55198dd59389bb1c6131ad8888c8d6f1d9a302b7b91dae` | PASS |
| 100 | `src/torq_code/providers/ollama_provider.py` | 16582 | `a835b144bf0dc9c16c2b9ffea8ce589f9dfc7cc53dcf7b07a1a4c5c234e03b63` | PASS |
| 101 | `src/torq_code/providers/ollama_runtime.py` | 12980 | `f3fb5034d11066c34f362d4a6fbde6759090ba5e904670e82904d463075e2390` | PASS |
| 102 | `src/torq_code/tools/__init__.py` | 1986 | `8d4e3aec717101d5dc03d7a6738490b0383122445afa65b64c7c558538106b3b` | PASS |
| 103 | `src/torq_code/tools/filesystem.py` | 17266 | `973615fd47ee7a61c21c98def401824e323d1b5afccf28affcaa14e8dc0256c5` | PASS |
| 104 | `src/torq_code/tools/mutations.py` | 28184 | `668600abaf50fbf8b49225a94db05d0313c0a73851a231d0ad0e0062e1d17e87` | PASS |
| 105 | `src/torq_code/tools/registry.py` | 9923 | `b0e8100c9356fe27a3a00dbacb557e981dde6ead914f991340b379eae7c879f9` | PASS |
| 106 | `src/torq_code/tools/testing.py` | 6510 | `ca8ba9bf238ccc1880608ac4583c143748c9a5b720b285635e1f7580e14256e2` | PASS |
| 107 | `src/torq_code/ui/__init__.py` | 115 | `8b3ee79d786bb643903673e8cbf5eed1c96f82f894a98199f66b2dec35d6e345` | PASS |
| 108 | `src/torq_code/ui/app.py` | 100139 | `da4178ba963d2616dcbf3a17ce705b4cd77b4f26535ce815d7848065f1c666f3` | PASS |
| 109 | `src/torq_code/ui/index.html` | 225363 | `be042585eb1a2f1be39c977ccf4f12f9e218f4398e33e1fe3af68c32c2263a7c` | PASS |
| 110 | `src/torq_code/ui/session_store.py` | 10092 | `1b9493191b928883c2e201f3600a8b5d6b1bd1079d34745941ba1061f67b18e9` | PASS |
| 111 | `src/torq_code/ui/static/vendor/fa/css/all.min.css` | 102025 | `1edb1725a9ea8ca4dcf2f5508cee183218aa1685e47c1b23056717f754f58ebf` | PASS |
| 112 | `src/torq_code/ui/static/vendor/fa/webfonts/fa-brands-400.ttf` | 187208 | `20c4a58bc9d1d69e935d06f1528923646a715be5e218665655cade8f5f1b8c00` | PASS |
| 113 | `src/torq_code/ui/static/vendor/fa/webfonts/fa-brands-400.woff2` | 108020 | `748332090c4b8e20f95d0ff59f0be20fa9c889359d3b36d4b886d73376054207` | PASS |
| 114 | `src/torq_code/ui/static/vendor/fa/webfonts/fa-regular-400.ttf` | 63952 | `528d022dce6725f8a0811fd91d8e6513445c81ef33353a5c3234eab932551abf` | PASS |
| 115 | `src/torq_code/ui/static/vendor/fa/webfonts/fa-regular-400.woff2` | 24948 | `8e7e5ea1b15f62ab14dbd41768e8fbcd21cc859a4ea5da812457ee714299fb35` | PASS |
| 116 | `src/torq_code/ui/static/vendor/fa/webfonts/fa-solid-900.ttf` | 394628 | `67a65763c7f80903d81603bbeb9049fc2bf28508479b83ed011fe24c71fa950a` | PASS |
| 117 | `src/torq_code/ui/static/vendor/fa/webfonts/fa-solid-900.woff2` | 150124 | `7152a6933ee3d690ec2af3d09da9d701723d16aa3410a6d80f28ff8866f3b880` | PASS |
| 118 | `src/torq_code/ui/static/vendor/fa/webfonts/fa-v4compatibility.ttf` | 10172 | `0515a423f828ce4e6accf92a2ea0b03d19d31cc86d9af0373291e1fd4db5f348` | PASS |
| 119 | `src/torq_code/ui/static/vendor/fa/webfonts/fa-v4compatibility.woff2` | 4564 | `694a17c3d9d6c05f8aac63c544615552a4b220e9a4de863d87341a6bcfc1bc8d` | PASS |
| 120 | `src/torq_code/ui/static/vendor/github-dark.min.css` | 1315 | `9f208d022102b1d0c7aebfecd8e42ca7997d5de636649d2b31ea63093d809019` | PASS |
| 121 | `src/torq_code/ui/static/vendor/highlight.min.js` | 121727 | `837a6fa5b0c736b52bbde2b2b6190f305da3fc9ed41681db5321507057b5c846` | PASS |
| 122 | `src/torq_code/ui/static/vendor/marked.min.js` | 39903 | `3e7e7d7feb3e5d58cb6c804f68ab5c24cc7e5eb6270fd6e5cbb9124739217d0c` | PASS |
| 123 | `src/torq_code/ui/static/vendor/purify.min.js` | 22305 | `89e1fa7647cb495370d3a997ace4387f5d15d9f4c5af12352c53daa400956287` | PASS |
| 124 | `src/torq_code/ui/static/vendor/tailwind.min.css` | 27847 | `bbe2f03d16dc513d52f75e6af830abf3eec59d5e9e30e65add4c40c1d004491b` | PASS |
| 125 | `src/torq_code/workspace/__init__.py` | 13822 | `0bed3ae29fd7da3694b2997c3dea5cb76fcb9b74afe62c7f51cea41c42597821` | PASS |
| 126 | `src/torq_code/workspace/snapshot.py` | 19984 | `457146d923c53f3aee43289e466f0729a800bc2ef63debc595e9ed585b3eef69` | PASS |
| 127 | `src/torq_code/workspace/watcher.py` | 8490 | `16c804e257237a9a9b20b82b849d393771c3e7bfa27606632aca4a41806992af` | PASS |
| 128 | `test_workspace/README.md` | 68 | `918073c638a8f1d5f25af00d33975beaac66416ba70cce13a171f3d257f21a5c` | PASS |
| 129 | `test_workspace/app.py` | 44 | `e57380edb26eeaac0e146413a079f285c5aa605208938e17d7343e332a8829c8` | PASS |
| 130 | `test_workspace/calculator.py` | 51 | `1a5a2bd01b9431f6952f3fd89cc7cf1ece900f80bc0959c34a39edd8c6ecc6a4` | PASS |
| 131 | `test_workspace/tests/Web_Example/index.html` | 1444 | `241ccb0903be0d686375f2ad8b5d154698901f25640f18e5f9760063317c2632` | PASS |
| 132 | `test_workspace/tests/Web_Example/script.js` | 3610 | `79454e5e383e345c847cb275a5a17a63371a08426007acbedf808360cef0c56c` | PASS |
| 133 | `test_workspace/tests/Web_Example/style.css` | 6250 | `77f938fcc416c32a5f5e66051327ce7aa75eca930b841add4f47bc8d2250ae01` | PASS |
| 134 | `tests/__init__.py` | 28 | `3007acb23171656bf3ea4ffca2f8eda4ef45fe3454c56d7f2e6a4ed8db12d770` | PASS |
| 135 | `tests/integration/test_sandbox_e2e.py` | 8044 | `320fe563f0f826a940f9e7ce9bfb1740da458ed12dd137e58ee50421f29ea99f` | PASS |
| 136 | `tests/qa_validation_suite.py` | 21633 | `39eed9cd2eb6a28c77d2fe832a648dfd676a838248d1830b1c101ff963bc3228` | PASS |
| 137 | `tests/unit/__init__.py` | 43 | `e7a8884e2e0813d4cfefdee2813620a24dd65b2a16d2b1bd204d0071bca6f700` | PASS |
| 138 | `tests/unit/test_action_protocol.py` | 4376 | `6afe2c522c90ac50944d2ea1288b8bc5c88a404889a44269d7ad7a7dae4f304c` | PASS |
| 139 | `tests/unit/test_ask_synthesis_and_fallback.py` | 11452 | `1c38d08120a29d1af2b26ef26752b0ff1dbd381df82f58a94d256d3bc6759b03` | PASS |
| 140 | `tests/unit/test_backend_stabilization.py` | 14654 | `ee21d9507b56bf6a515f40a17b164613d136466d84fbcb715b83c42a5c415b66` | PASS |
| 141 | `tests/unit/test_circuit_breaker.py` | 2674 | `afc822b4f2e47ed534217690cd3fe6ddfaec28d495bbebf12f89c6a9b99f3e50` | PASS |
| 142 | `tests/unit/test_contracts.py` | 3295 | `a8a68eb6e54db1239918205f8263f42c55fe500a82e9fe40c7aba15f6a939c65` | PASS |
| 143 | `tests/unit/test_controller.py` | 4553 | `8af0116392bc89de8a220652fe91ecad9af565374e4d6fd5d79e8add0b335607` | PASS |
| 144 | `tests/unit/test_deletion_engine.py` | 11576 | `7e504a84344a576b445167306d0871ed8b1136f889da7c5c48394bce17d5e4b6` | PASS |
| 145 | `tests/unit/test_docker_manager.py` | 1326 | `ed0e82e2331a23cb6d5cfee0b341065b53e22cb74e96b47eb1a83790590de59d` | PASS |
| 146 | `tests/unit/test_errors.py` | 4091 | `28af3528df5fd122efcb1f0ca6ec7ae5ed77a00b164179a9a5241f6355d0f69f` | PASS |
| 147 | `tests/unit/test_four_model_integration.py` | 23165 | `6ba12bdd716acc706c865020dd6f1fc46f433d7529a98321ea455357436e2525` | PASS |
| 148 | `tests/unit/test_m9_live_discoveries.py` | 2846 | `5e5bc459b7776cab9a9ae2064f08bcfd9218fff897e33394764fe4e5216901b6` | PASS |
| 149 | `tests/unit/test_memory.py` | 6076 | `05682c396a6e19ee00ed4b4aa142b5a0ee5fa41d31729b5387487800e72c76ed` | PASS |
| 150 | `tests/unit/test_milestones_5_to_8_hardening.py` | 5986 | `1b209b1a1447ab07f49d1942368364aff61ceef715d557b756662a17176bd16e` | PASS |
| 151 | `tests/unit/test_model_gateway.py` | 5175 | `e463bc2d0e306d32c92915168bbfe5909cdbf9ca8979732995a83745600ed869` | PASS |
| 152 | `tests/unit/test_modes_and_controller.py` | 7477 | `abb80bac032366a33252cadf86d6035b1abe58cfb48b30b17fc687ed5784cd7a` | PASS |
| 153 | `tests/unit/test_mutations.py` | 3786 | `9cbee43963e8648971dc82a9e6008527b416afb4ce3de239b91807a9de89fe97` | PASS |
| 154 | `tests/unit/test_ollama_runtime.py` | 4696 | `d951d6aafddcd783647b4e340f1f7bda4653b70665dbc404a04465a1f9eda91e` | PASS |
| 155 | `tests/unit/test_p0_aud01_to_aud09_regressions.py` | 15316 | `f1167efa34b58b45bf03067ee95e82aa09f5f5de8ad7ac32f9d0023ac7ed7c2f` | PASS |
| 156 | `tests/unit/test_p0_security_remediation.py` | 30909 | `5da747127d37caa988a9be3066329fc3f6f24e07b0daeb028f02ae6cf8cf6c3b` | PASS |
| 157 | `tests/unit/test_p1_aud10_to_aud18_regressions.py` | 18900 | `a5fe54f6a1f9cd0d1791c215b04165e84e46a472782e2b5a5f91c8a2c8a72a24` | PASS |
| 158 | `tests/unit/test_phase1_to_3_cloud_ollama_ui.py` | 14339 | `a1256dbcec56ed0f3842201849b36dc6a9257550bec28a8f132511995441e430` | PASS |
| 159 | `tests/unit/test_project_workspace_settings_repair.py` | 11916 | `ac809a8330695685c51c55f2f16cc4e4b07f9fe40337646cd7ff52a91c9fd547` | PASS |
| 160 | `tests/unit/test_resumable_agent.py` | 12298 | `06876d607e4cc527964a86b76d9cd7277d0b4b7a3b31b49bdcaa9e6144bb2b81` | PASS |
| 161 | `tests/unit/test_sandbox.py` | 3950 | `5c672427ae0bba802f2c730fe62fbec86d27353baf8723a0abc84d110bb4c198` | PASS |
| 162 | `tests/unit/test_settings.py` | 5053 | `75176b5f9c54acc567063b8ab60b589012ed970ac73c96baa20f3444fce2493b` | PASS |
| 163 | `tests/unit/test_signature_processing_animation.py` | 13096 | `71598109ce391f20bec24ea6ac235172125da7f3578e908bd96f134f365e8776` | PASS |
| 164 | `tests/unit/test_state.py` | 2395 | `f9d426e559c89072507729fb880a4a59ebea5c6bffee8db1f5a77802e72cd4b2` | PASS |
| 165 | `tests/unit/test_task_scoped_memory.py` | 3021 | `c338e0af9a7620786dee856c2515348bf553f8cab9ef8d9c36d0ed6f381874b0` | PASS |
| 166 | `tests/unit/test_ui.py` | 13273 | `fe5a7014d91ba2f234924be0d8aca47d8e575bb8902fd946d65adbc1f6f9f7fa` | PASS |
| 167 | `tests/unit/test_workspace.py` | 5221 | `6c081c9ca3a474fe921e2c59a172b467f2bcd70f82ffb718a18a7d1a76fa3114` | PASS |
| 168 | `tests/unit/test_workspace_watcher.py` | 3319 | `fe33225feb6bb40ef68a05bc737dbe9a7bb641a33889e0c51ba59d14ee301cb0` | PASS |
