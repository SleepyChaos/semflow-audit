import { expect, test } from "@playwright/test"
import { candidate, mockAuditApi } from "./fixtures/audit-api"

test("仅待确认候选可导出报告，但必须先确认再修复", async ({ page }) => {
  await mockAuditApi(page)
  await page.goto("/audits/task-1?stage=repair")
  await page.getByRole("link", { name: "审计报告", exact: true }).click()
  await expect(
    page.getByRole("button", { name: "导出 Markdown 报告" }),
  ).toBeEnabled()
  await page.goto("/audits/task-1?stage=repair")
  await expect(page.getByRole("button", { name: "生成修复补丁" })).toHaveCount(
    0,
  )
  await expect(
    page.getByRole("heading", { name: "暂无可修复的真实漏洞" }),
  ).toBeVisible()
})
test("AI 判定真实后可直接人工确认并提交修复", async ({ page }) => {
  let humanConfirmed = false
  await mockAuditApi(page)
  await page.route("**/api/v1/audits/task-1/candidates", (route) =>
    route.fulfill({
      json: [
        {
          ...candidate,
          status: humanConfirmed ? "confirmed" : "pending",
          classification: {
            status: "confirmed",
            source: humanConfirmed ? "human" : "ai",
          },
        },
      ],
    }),
  )
  await page.route(
    "**/api/v1/candidates/candidate-1/classification",
    (route) => {
      expect(route.request().postDataJSON()).toEqual({ status: "confirmed" })
      humanConfirmed = true
      return route.fulfill({ status: 201, json: { status: "confirmed" } })
    },
  )
  await page.goto("/audits/task-1?stage=repair")
  const start = page.getByRole("button", {
    name: /^生成修复补丁(?:（\d+ 项）)?$/,
  })
  const target = page.getByRole("checkbox", {
    name: `选择修复：${candidate.title}`,
  })
  await expect(start).toHaveCount(0)
  await expect(target).toHaveCount(0)
  await page.getByRole("link", { name: "AI 复审中人工确认" }).click()
  await expect(page.getByLabel("调整评价分类")).toHaveValue("confirmed")
  await page.getByRole("button", { name: "人工确认", exact: true }).click()
  await expect(
    page.getByText("人工调整 · 确认真实", { exact: true }),
  ).toBeVisible()
  await expect(page.getByRole("button", { name: "保存分类" })).toBeDisabled()

  await page.getByRole("link", { name: "代码修复", exact: true }).click()
  await expect(target).toBeChecked()
  const sent = page.waitForRequest(
    (r) => r.url().endsWith("/task-1/repair") && r.method() === "POST",
  )
  await start.click()
  expect((await sent).postDataJSON()).toMatchObject({
    candidate_ids: [candidate.id],
    validation_profile: "syntax",
  })
})
test("唯一确认候选自动选中，允许取消并发送隔离验证选项", async ({ page }) => {
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
  })
  await page.goto("/audits/task-1?stage=repair")
  const target = page.getByRole("checkbox", {
    name: `选择修复：${candidate.title}`,
  })
  const start = page.getByRole("button", {
    name: /^生成修复补丁(?:（\d+ 项）)?$/,
  })
  await expect(target).toBeChecked()
  await expect(page.getByText("已选 1 / 1", { exact: true })).toBeVisible()
  await target.uncheck()
  await expect(start).toBeDisabled()
  await target.check()
  const sent = page.waitForRequest(
    (r) => r.url().endsWith("/task-1/repair") && r.method() === "POST",
  )
  await start.click()
  expect((await sent).postDataJSON()).toEqual({
    engine: "native",
    candidate_ids: ["candidate-1"],
    allowed_paths: [],
    validation_profile: "syntax",
  })
})
test("漏洞详情内可展开修复测试，并显示当前漏洞与补丁版本的结果", async ({
  page,
}) => {
  const second = {
    ...candidate,
    id: "candidate-2",
    identity_key: "config-2",
    title: "另一处配置问题",
    status: "confirmed",
  }
  const repair = {
    candidate_ids: [candidate.id],
    changes: [{ file: "app.py" }],
    status: "checks_passed",
  }
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [
      { ...candidate, status: "confirmed" },
      second,
    ],
    "/audits/task-1/repairs": [
      {
        ...repair,
        id: "repair-latest",
        stage_id: "stage-latest",
        validation: { syntax: { status: "passed" } },
        validation_summary: [{ label: "语法检查", status: "通过" }],
      },
      {
        ...repair,
        id: "repair-old",
        stage_id: "stage-old",
        validation: { syntax: { status: "failed" } },
        validation_summary: [{ label: "语法检查", status: "未通过" }],
      },
    ],
  })
  await page.goto("/audits/task-1?stage=repair")
  const detail = page.getByRole("region", { name: "修复验证与代码对比" })
  const workflow = detail.getByRole("list", { name: "代码修复流程" })
  const actions = detail.getByRole("region", { name: "代码修复操作" })
  await expect(
    actions.getByRole("button", { name: "生成修复补丁" }),
  ).toBeDisabled()
  await expect(workflow.getByText("补丁已生成", { exact: true })).toBeVisible()
  await expect(page.getByRole("list", { name: "代码修复流程" })).toHaveCount(1)
  const toggle = detail.getByText("修复测试", { exact: true })
  const tests = detail.getByRole("region", { name: "修复测试", exact: true })
  const summary = tests.locator(".rule-validation-grid")
  await expect(toggle).toBeVisible()
  await expect(tests).toBeHidden()
  await toggle.press("Enter")
  await expect(summary.getByText("通过", { exact: true })).toBeVisible()
  await expect(page.getByRole("region", { name: "修复测试" })).toHaveCount(1)
  await detail.getByLabel("查看修复记录").selectOption("repair-old")
  await expect(summary.getByText("未通过", { exact: true })).toBeVisible()
  await expect(workflow.getByText("补丁语法检查未通过")).toBeVisible()
  await toggle.click()
  await expect(tests).toBeHidden()
  await toggle.click()

  await page
    .getByRole("checkbox", { name: `选择修复：${candidate.title}` })
    .check()
  await page.getByRole("button", { name: new RegExp(second.title) }).click()
  await expect(workflow.getByText("补丁已生成", { exact: true })).toHaveCount(0)
  await expect(
    actions.getByRole("button", { name: "下载当前 Diff" }),
  ).toHaveCount(0)
  await expect(actions.getByText(/当前查看的漏洞未勾选/)).toBeVisible()
  await expect(tests).toBeHidden()
  await toggle.click()
  await expect(summary.getByText("语法检查", { exact: true })).toHaveCount(0)
  await expect(summary.getByText("未准备", { exact: true })).toBeVisible()
  await tests.getByText("项目验收测试", { exact: true }).click()
  const sent = page.waitForRequest(
    (request) =>
      request.url().endsWith("/verification-suites/generate") &&
      request.method() === "POST",
  )
  await tests.getByRole("button", { name: "AI 生成验收测试草案" }).click()
  expect((await sent).postDataJSON()).toMatchObject({
    candidate_ids: [second.id],
  })
})

test("重新生成验收测试时使用平台当前镜像", async ({ page }) => {
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
    "/audits/task-1/repairs": [
      {
        id: "repair-1",
        stage_id: "stage-1",
        candidate_ids: ["candidate-1"],
        changes: [{ file: "app.py" }],
        validation: {},
        status: "checks_passed",
      },
    ],
    "/audits/task-1/verification-suites": [
      {
        id: "suite-old",
        image: "sha256:" + "1".repeat(64),
        suite_hash: "fixed-suite-hash",
        candidate_ids: ["candidate-1"],
        suite: {
          title: "固定测试",
          summary: "配置回归",
          files: {},
          cases: [],
          assumptions: [],
        },
      },
    ],
  })
  await page.goto("/audits/task-1?stage=repair")
  await page.getByText("修复测试", { exact: true }).click()
  await expect(
    page.getByRole("button", { name: "运行修复前后对比", exact: true }),
  ).toBeEnabled()
  const sent = page.waitForRequest(
    (r) =>
      r.url().endsWith("/verification-suites/generate") &&
      r.method() === "POST",
  )
  await page.getByText("项目验收测试", { exact: true }).click()
  await page.getByRole("button", { name: "AI 生成验收测试草案" }).click()
  expect((await sent).postDataJSON()).toEqual({
    candidate_ids: ["candidate-1"],
    image: "",
    requirements: "",
  })
})

test("导入项目验收测试后，对当前补丁使用精确匹配的测试集", async ({ page }) => {
  const suite = {
    title: "团队配置回归",
    summary: "检查安全配置和正常应用启动行为",
    language: "python",
    files: { "test_config.py": "# team-reviewed configuration checks" },
    cases: [],
    assumptions: [],
  }
  const imported = {
    id: "suite-imported",
    candidate_ids: ["candidate-1"],
    image: "project-validator:local",
    suite_hash: "suite-imported-hash",
    suite,
  }
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
    "/audits/task-1/repairs": [
      {
        id: "repair-1",
        stage_id: "stage-1",
        candidate_ids: ["candidate-1"],
        changes: [{ file: "app.py" }],
        validation: {},
        status: "needs_review",
      },
    ],
  })
  let ready = false
  await page.route("**/verification-suites", (route) =>
    route.fulfill({
      json: [
        {
          ...imported,
          id: "suite-oversized",
          candidate_ids: ["candidate-1", "candidate-2"],
        },
        ...(ready ? [imported] : []),
      ],
    }),
  )
  const body = { suite, image: imported.image }
  await page.route("**/verification-suites/import", (route) => {
    expect(route.request().postDataJSON()).toEqual(body)
    ready = true
    return route.fulfill({ status: 201, json: { id: imported.id } })
  })
  await page.goto("/audits/task-1?stage=repair")
  await page.getByText("修复测试", { exact: true }).click()
  const compare = page.getByRole("button", {
    name: "运行修复前后对比",
    exact: true,
  })
  await expect(compare).toBeDisabled()
  await page.getByText("项目验收测试", { exact: true }).click()
  await page.getByText("导入团队已有测试集", { exact: true }).click()
  await page
    .getByRole("textbox", { name: "测试集 JSON" })
    .fill(JSON.stringify(body))
  await page.getByRole("button", { name: "导入测试集 JSON" }).click()
  await expect(page.getByLabel("选择项目验收测试集")).toHaveValue(imported.id)
  const sent = page.waitForRequest((r) =>
    r.url().endsWith("/repairs/repair-1/verify"),
  )
  await compare.click()
  expect((await sent).postDataJSON()).toEqual({ suite_id: imported.id })
})

test("前后测试通过后，复扫提示不隐藏可审阅的交付步骤", async ({ page }) => {
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
    "/audits/task-1/stages": [
      {
        id: "repair-stage",
        kind: "repair",
        status: "completed",
        created_at: "2026-11-29T08:00:00Z",
        inputs: { candidate_ids: ["candidate-1"] },
        result: {},
        usage: {},
      },
    ],
    "/audits/task-1/repairs": [
      {
        id: "repair-1",
        stage_id: "repair-stage",
        candidate_ids: ["candidate-1"],
        changes: [{ file: "app.py" }],
        validation: {
          rescan: { status: "needs_review", patched_snapshot_hash: "patched" },
        },
        status: "needs_review",
        acceptance_ready: true,
        comparison: { status: "passed", identity: { suite_id: "suite-1" } },
      },
    ],
  })
  await page.goto("/audits/task-1?stage=repair")
  await expect(
    page
      .getByText("所列前后测试通过，接受补丁前请审阅 CodeQL 复扫结果")
      .first(),
  ).toBeVisible()
  await expect(
    page.getByRole("button", { name: "审阅后接受补丁" }),
  ).toBeEnabled()
})

test("可独立下载报告；接受冲突后仍可审阅补丁", async ({ page }) => {
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
    "/audits/task-1/repairs": [
      {
        id: "repair-1",
        stage_id: "stage-1",
        candidate_ids: ["candidate-1"],
        changes: [],
        validation: {},
        status: "checks_passed",
        acceptance_ready: true,
        comparison: {
          status: "passed",
          stage_id: "comparison-1",
          receipt_hash: "receipt-1",
          summary: "所列前后测试已通过",
          cases: [],
          repetitions: 2,
        },
        acceptance_reason: null,
      },
    ],
  })
  await page.goto("/audits/task-1?stage=repair")
  const report = page.waitForEvent("download")
  await page.getByRole("link", { name: "审计报告", exact: true }).click()
  await page.getByRole("button", { name: "导出 JSON 报告" }).click()
  expect((await report).suggestedFilename()).toBe("task-1-report.json")
  await page.goto("/audits/task-1?stage=repair")
  await page.route("**/repairs/repair-1/accept", (route) =>
    route.fulfill({ status: 409, json: { detail: "验证结果已变化" } }),
  )
  const accept = page.getByRole("button", { name: "审阅后接受补丁" })
  const sent = page.waitForRequest((r) =>
    r.url().endsWith("/repairs/repair-1/accept"),
  )
  await accept.click()
  expect((await sent).postDataJSON()).toMatchObject({
    comparison_stage_id: "comparison-1",
    test_reviewed: true,
  })
  await expect(
    page.getByRole("alert").filter({ hasText: "验证结果已变化" }).first(),
  ).toBeVisible()
  await expect(accept).toBeEnabled()
})
