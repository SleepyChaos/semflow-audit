import { expect, test } from "@playwright/test"
import { candidate, mockAuditApi } from "./fixtures/audit-api"

const rule = {
  id: "rule-1",
  audit_id: "task-1",
  stage_id: "stage-1",
  title: "Flask 路由 XSS 检测",
  language: "python",
  purpose: "vulnerability_detector",
  holdout_id: null,
  strategy: "new_query",
  query: "import python",
  modules: {},
  query_hash: "abc",
  status: "draft",
  fixtures_approved: false,
  fixtures: {},
  validation: {
    compile: "passed",
    development: { status: "passed" },
    project_replay: {
      status: "candidate_match_needs_confirmation",
      findings: [],
      matched_ids: [],
      baseline_matching_ids: [],
    },
  },
  retrieval: [],
}

test("打开规则页时直接显示已有草稿的 CodeQL 内容", async ({ page }) => {
  const target = {
    ...candidate,
    id: "candidate-2",
    identity_key: "config-1",
    title: "凭据配置检查",
    weakness: "CWE-798",
    status: "confirmed",
  }
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [
      { ...candidate, status: "confirmed" },
      target,
    ],
    "/audits/task-1/stages": [
      {
        id: rule.stage_id,
        kind: "rule",
        status: "completed",
        created_at: "2026-12-02T03:00:00Z",
        inputs: { candidate_id: target.id, draft_only: true },
        result: { rule_id: rule.id },
      },
    ],
    "/rules/": [{ ...rule, title: "凭据配置检测规则" }],
  })

  await page.goto("/audits/task-1?stage=rules")
  const result = page.getByRole("region", { name: "规则内容与验收结果" })
  const targets = page.getByRole("complementary", { name: "规则漏洞列表" })
  const generated = targets.getByRole("button", { name: /凭据配置检查/ })
  const ungenerated = targets.getByRole("button", {
    name: new RegExp(candidate.title),
  })
  await expect(generated.getByText("已生成规则", { exact: true })).toHaveCSS(
    "color",
    "rgb(36, 103, 75)",
  )
  await expect(
    ungenerated.getByText("尚未生成规则", { exact: true }),
  ).toBeVisible()
  await expect(
    result.getByRole("heading", { name: "凭据配置检测规则" }),
  ).toBeVisible()
  await expect(result.getByText(rule.query, { exact: true })).toBeVisible()
  await ungenerated.click()
  await expect(
    result.getByRole("heading", { name: "该漏洞尚未生成检测规则" }),
  ).toBeVisible()
})

test("前后对比运行期间仍可提交规则草稿", async ({ page }) => {
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
    "/audits/task-1/stages": [
      {
        id: "comparison-1",
        kind: "verification",
        status: "running",
        phase: "verify_before_1",
        created_at: "2026-11-30T08:00:00Z",
        inputs: { repair_id: "repair-1" },
        result: {},
      },
    ],
  })
  await page.goto("/audits/task-1?stage=rules")
  await expect(
    page.getByRole("button", { name: "生成规则", exact: true }),
  ).toBeEnabled()
})
test("生成条件与缺少材料均直接说明", async ({ page }) => {
  await mockAuditApi(page, {
    "/audits/task-1/stages": [
      {
        id: "s",
        kind: "rule",
        status: "failed",
        phase: "queued",
        created_at: "2026-10-11",
        result: { failure: { code: "materials_missing" } },
        error: "reference 没有匹配版本材料，需先补知识/范例",
        model: null,
        usage: {},
        inputs: {},
      },
    ],
  })
  await page.goto("/audits/task-1?stage=rules")
  await expect(
    page.getByRole("heading", { name: "RAG 规则生成" }),
  ).toBeVisible()
  await expect(page.getByRole("alert")).toContainText(
    "reference 没有匹配版本材料，需先补知识/范例",
  )
  await page.getByRole("link", { name: "补充知识材料" }).click()
  await expect(page).toHaveURL(/knowledge\?auditId=task-1/)
})
test("未通过验收不能发布；发布规则可用于新审计", async ({ page }) => {
  await mockAuditApi(page, { "/rules/": [rule] })
  await page.goto("/rules")
  await expect(page.getByText("独立测试", { exact: true })).toBeHidden()
  await page.getByText("测试详情", { exact: true }).click()
  await expect(
    page
      .locator(".rule-validation-grid > div")
      .filter({ hasText: "独立测试" })
      .getByText("未运行"),
  ).toBeVisible()
  await expect(page.getByRole("button", { name: "发布此版本" })).toHaveCount(0)
  await page.unroute("**/api/v1/**")
  await mockAuditApi(page, { "/rules/": [{ ...rule, status: "published" }] })
  await page.reload()
  await page.getByRole("link", { name: "用于新审计" }).click()
  await expect(page).toHaveURL(/audits\/new\?ruleId=rule-1/)
})
test("规则审计页显示生成、测试和草稿入库三步", async ({ page }) => {
  const stages: unknown[] = []
  const rules: unknown[] = []
  await mockAuditApi(page, {
    "/rules/": rules,
    "/audits/task-1/stages": stages,
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
  })
  await page.route("**/api/v1/audits/task-1/rule", async (route) => {
    expect(route.request().postDataJSON()).toMatchObject({
      draft_only: true,
      candidate_id: candidate.id,
    })
    const stage = {
      id: rule.stage_id,
      kind: "rule",
      status: "completed",
      phase: "rule_validation_ready",
      created_at: "2026-10-11T08:00:00Z",
      inputs: { candidate_id: candidate.id, draft_only: true },
      result: {},
    }
    stages.push(stage)
    rules.push(rule)
    await route.fulfill({ status: 201, json: stage })
  })
  await page.goto("/audits/task-1?stage=rules")
  await page.getByRole("button", { name: "生成规则", exact: true }).click()
  const workflow = page.getByRole("list", { name: "规则生成流程" })
  const steps = workflow.getByRole("listitem")
  await expect(steps).toHaveCount(3)
  await expect(steps.nth(0)).toContainText("生成规则")
  await expect(steps.nth(1)).toContainText("编译与样例检查通过")
  await expect(steps.nth(2)).toContainText("已保存至规则库")
  await expect(workflow.locator('[data-status="done"]')).toHaveCount(3)
  await expect(page.getByRole("button", { name: "查看规则" })).toBeVisible()
  await expect(page.getByText("项目回归", { exact: true })).toBeHidden()
  await page.getByText("测试详情", { exact: true }).click()
  await expect(page.getByText("匹配到候选，待确认是否为同一漏洞")).toBeVisible()
  await expect(page.getByText("独立测试", { exact: true })).toBeVisible()
  await expect(page.getByText(rule.query, { exact: true })).toBeVisible()
  await expect(page.getByRole("button", { name: "下载当前查询" })).toBeVisible()
  await expect(page.getByLabel("样本确认理由")).toHaveCount(0)
  await expect(page.getByLabel("对应目标根因的结果")).toHaveCount(0)
  await expect(page.getByLabel("独立规则测试集")).toHaveCount(0)
  await expect(page.getByRole("button", { name: "发布此版本" })).toHaveCount(0)
  await page.getByRole("link", { name: "在规则库查看" }).click()
  await expect(page).toHaveURL(/rules\?ruleId=rule-1/)
  await expect(page.getByRole("heading", { name: rule.title })).toBeVisible()
})
test("未通过的检查与已保存记录分别显示", async ({ page }) => {
  await mockAuditApi(page, {
    "/rules/": [
      {
        ...rule,
        validation: { ...rule.validation, development: { status: "failed" } },
      },
    ],
    "/audits/task-1/stages": [
      {
        id: rule.stage_id,
        kind: "rule",
        status: "completed",
        phase: "rule_validation_ready",
        created_at: "2026-10-11T08:00:00Z",
        inputs: { candidate_id: candidate.id },
      },
    ],
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
  })
  await page.goto("/audits/task-1?stage=rules")
  const steps = page
    .getByRole("list", { name: "规则生成流程" })
    .getByRole("listitem")
  await expect(steps.nth(1)).toHaveAttribute("data-status", "attention")
  await expect(steps.nth(2)).toContainText("已保存至规则库")
  await page.getByText("测试详情", { exact: true }).click()
  await expect(page.getByText("未通过", { exact: true })).toBeVisible()
})
test("草稿只有执行等待确认时才显示样本批准", async ({ page }) => {
  await mockAuditApi(page, {
    "/rules/": [rule],
    "/audits/task-1/stages": [
      { id: "stage-1", kind: "rule", status: "failed" },
    ],
  })
  await page.goto("/rules")
  await expect(page.getByRole("heading", { name: rule.title })).toBeVisible()
  await expect(
    page.getByRole("button", { name: "批准样本并运行真实验收" }),
  ).toHaveCount(0)
  await page.unroute("**/api/v1/**")
  await mockAuditApi(page, {
    "/rules/": [rule],
    "/audits/task-1/stages": [
      { id: "stage-1", kind: "rule", status: "awaiting_confirmation" },
    ],
  })
  await page.reload()
  await page.getByText("确认样本并继续验收", { exact: true }).click()
  await expect(
    page.getByRole("button", { name: "批准样本并运行真实验收" }),
  ).toBeVisible()
})
test("规则库可以从只读草稿另建发布版本", async ({ page }) => {
  const inputs = {
    candidate_id: candidate.id,
    requirement: "保留原目标和检测要求",
    draft_only: true,
  }
  await mockAuditApi(page, {
    "/rules/": [rule],
    "/rules/holdouts": [
      {
        id: "python-fixtures-v1",
        language: rule.language,
        purpose: rule.purpose,
        operation: "python_fixture",
      },
    ],
    "/audits/task-1/stages": [
      { id: rule.stage_id, kind: "rule", status: "completed", inputs },
    ],
  })
  await page.goto("/rules")
  await page.getByText("准备发布版本", { exact: true }).click()
  await page.getByLabel("独立规则测试集").selectOption("python-fixtures-v1")
  const submission = page.waitForRequest((request) =>
    request.url().endsWith("/audits/task-1/rule"),
  )
  await page.getByRole("button", { name: "生成发布版本" }).click()
  expect((await submission).postDataJSON()).toEqual({
    ...inputs,
    holdout_id: "python-fixtures-v1",
    draft_only: false,
  })
})
test("样本批准和项目根因确认保留各自接口参数", async ({ page }) => {
  const replay = {
    status: "candidate_match_needs_confirmation",
    matched_ids: ["finding-1"],
    baseline_matching_ids: [],
    findings: [
      {
        id: "finding-1",
        message: "raw payload",
        locations: [{ file: "app.py", line: 7 }],
        code_flows: [],
      },
    ],
  }
  await mockAuditApi(page, {
    "/rules/": [
      { ...rule, validation: { compile: "passed", project_replay: replay } },
    ],
    "/audits/task-1/stages": [
      { id: "stage-1", kind: "rule", status: "awaiting_confirmation" },
    ],
  })
  await page.goto("/rules")
  await page.getByText("确认样本并继续验收", { exact: true }).click()
  await page.getByLabel("样本确认理由").fill("已核实正例报警且转义反例不报警")
  const approval = page.waitForRequest((r) =>
    r.url().endsWith("/rule-1/approve-fixtures"),
  )
  await page.getByRole("button", { name: "批准样本并运行真实验收" }).click()
  expect((await approval).postDataJSON()).toEqual({
    reason: "已核实正例报警且转义反例不报警",
  })
  const replayReview = page.locator("details.result-action-review").filter({
    hasText: "项目复测与根因确认",
  })
  await replayReview.getByText("项目复测与根因确认", { exact: true }).click()
  await replayReview.getByLabel("对应目标根因的结果").selectOption("finding-1")
  await replayReview
    .getByLabel("根因与路径确认依据")
    .fill("请求参数到未转义HTML响应的路径相同")
  const confirmation = page.waitForRequest((r) =>
    r.url().endsWith("/rule-1/confirm-project-match"),
  )
  await replayReview
    .getByRole("button", { name: "确认新规则补上此漏洞" })
    .click()
  expect((await confirmation).postDataJSON()).toEqual({
    finding_id: "finding-1",
    reason: "请求参数到未转义HTML响应的路径相同",
  })
})
