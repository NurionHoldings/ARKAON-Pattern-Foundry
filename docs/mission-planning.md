# Mission Intelligence planning handoff

`apf.mission_planning.plan_mission` is a deterministic adapter, not an engine or
an execution entry point. Its trusted local caller supplies an existing Intent
DNA record, bounded knowledge questions, candidate steps/checks and a public host
allowlist. It returns a briefing, remaining query plan, source provenance and
conflicts, reusable experience references, alternative DAGs and structural
verification coverage. `mission_context` retains goals, original constraints
and success criteria and refers to the expandable plan by SHA-256.

- **Intent / Decision / W01–W12:** use the existing Intent fingerprint and gate,
  the development control dependency validator and its 12-function inventory.
  The inventory is a map, not implementation or readiness of all 12 functions.
  Independent root steps can remain visible when a dependency is held. Time and
  cost displayed for alternatives are supplied estimates, not measured outcomes
  or spending authorization.
- **Provenance:** citations contain reviewed metadata, not page bodies. The adapter
  treats them as data and makes no network requests. Direct public observations,
  manually prepared evidence and fixtures remain distinct. A fixture or manual
  note does not close a public-evidence gap. Contradictions block recommendations.
  This is classification of caller-supplied evidence, not authentication of its
  provenance or automatic discovery.
- **Experience / Fundamental:** recall is limited to verified existing lessons
  for the exact Intent fingerprint and domain. Failed verification is returned
  as plan-bound review evidence; it does not mark a lesson verified, grant a retry
  or skip the existing `ArkaonReflectiveLearning` review and operator decision.
  The immutable briefing is stored with `SQLiteOrchestratorStorage.mission_checkpoint`;
  use the same local mission ID and revision to resume and recheck source ID, observed
  Git HEAD and scope digest. Changed input at the same revision is held. Record a
  revised plan under a new reviewed revision; the new record is not execution approval.
  The storage integrity key is not a substitute for OS isolation or owner authentication.

## Flyer example: digital contrast versus print legibility

Goal: improve call-to-action readability without changing approved wording.
Check the exported digital output for text contrast; check the physical proof
for effective size and legibility. An unchanged draft with no explicit checks is
the structural baseline, not a measured design baseline. The candidate splits
copy review and output setup in parallel, then checks the digital and printed
proofs separately. Neither medium's guideline establishes compliance in the other.

Read-only public references viewed on 2026-12-06, with no autonomous collection:

- [WCAG 2.2, criterion 1.4.3](https://www.w3.org/TR/2024/REC-WCAG22-20241212/#contrast-minimum),
  W3C Recommendation, 2024-12-12, [W3C Document License](https://www.w3.org/copyright/document-license/).
  Standard-size web text is generally checked at 4.5:1 and large text at 3:1;
  scope and exceptions apply. Read-only text observation SHA-256:
  `729e3e0c84d870573c18bc4e3b089162ec0dfff3049cf7621abb47936966dcf1`.
- [Accessible communication formats](https://www.gov.uk/government/publications/inclusive-communication/accessible-communication-formats),
  GOV.UK guidance updated 2026-06-17, [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/),
  except material otherwise marked. Its clear-print guidance uses 12 pt as an
  example minimum and advises adapting to the audience. Read-only text observation SHA-256:
  `5a90ee35066c5aac6c7bef31ab59b8b0e0881f271f71553b900085d8b504d7c8`.

The hashes identify the text returned by the read-only retrieval tool, not publisher
signatures. The fixture inputs test structural check coverage, source handling and
failure review, not a rendered flyer's quality. The transit-signage fixture
checks that flyer-specific lessons do not transfer by default; it is not an
independently selected held-out mission.

## Routing, consensus and acceptance

Use the deterministic planner and fixed checks first. If checks disagree or
evidence is incomplete, report the discrepancy and stop; there is no automated
second opinion or model invocation in this adapter. Any later model routing or
consensus work remains under the existing GPT-6.2/runtime/cost/approval rules.
The existing Fundamental gates and independent 20+ held-out final acceptance
are unchanged. For evaluation, use paired baseline/candidate tasks and record
check coverage and independent result quality, elapsed time, verified cost,
tokens and operator interventions. Do not equate critical-path estimates or
fixture coverage with measured improvement.
