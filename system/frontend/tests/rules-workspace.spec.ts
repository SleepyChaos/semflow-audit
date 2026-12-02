import { expect, test } from "@playwright/test"
import { candidate, mockAuditApi } from "./fixtures/audit-api"

test("默认展示当前任务已有规则的漏洞内容", async ({ page }) => {
  const second = {
    ...candidate,
    id: "candidate-2",
    title: "硬编码凭据",
    weakness: "CWE-798",
    location: { file: "config.py", line: 4 },
    status: "confirmed",
    classification: { status: "confirmed", source: "human" as const },
  }
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [
      { ...candidate, status: "confirmed" },
      second,
    ],
    "/audits/task-1/stages": [
      {
        id: "rule-stage-1",
        audit_id: "task-1",
        kind: "rule",
        status: "completed",
        phase: "rule_validation_ready",
        inputs: { candidate_id: "candidate-2", draft_only: true },
        result: { rule_id: "rule-1" },
        error: null,
        model: null,
        model_config_snapshot: {},
        model_calls: [],
        usage: {},
        created_at: "2026-12-02T03:00:00Z",
      },
    ],
    "/rules/": [
      {
        id: "rule-1",
        audit_id: "task-1",
        stage_id: "rule-stage-1",
        title: "Environment-backed credential pair",
        language: "python",
        purpose: "detection",
        holdout_id: null,
        strategy: "static",
        query: "import python\nfrom Variable v\nselect v",
        modules: {},
        query_hash: "hash-1",
        status: "draft",
        fixtures_approved: false,
        fixtures: {},
        validation: {},
        retrieval: [],
      },
    ],
  })

  await page.goto("/audits/task-1?stage=rules")

  await expect(
    page.getByRole("heading", { name: "Environment-backed credential pair" }),
  ).toBeVisible()
  await expect(page.getByText("import python", { exact: false })).toBeVisible()
  await expect(page.getByRole("button", { name: /硬编码凭据/ })).toContainText(
    "1 个规则版本",
  )
})
