import { expect, test } from "@playwright/test"
import { candidate, mockAuditApi } from "./fixtures/audit-api"

const cases = [
  {
    name: "test_security",
    category: "security",
    candidate_ids: ["candidate-1"],
    input_description: "带脚本标签的输入",
    expected_behavior: "应显示为普通文本",
    before: "assertion_failed",
    after: "passed",
    before_label: "断言未通过",
    after_label: "通过",
    reason: "原始风险已复现，补丁后阻断",
  },
  {
    name: "test_normal",
    category: "functional",
    candidate_ids: [],
    input_description: "普通中文输入",
    expected_behavior: "应保持原有文字",
    before: "passed",
    after: "passed",
    before_label: "通过",
    after_label: "通过",
    reason: "正常功能前后均通过",
  },
]
const comparison = {
  status: "passed",
  stage_id: "comparison-1",
  receipt_hash: "receipt-1",
  summary: "所列前后对比通过",
  repetitions: 2,
  cases,
}
const record = {
  id: "repair-1",
  stage_id: "repair-stage",
  candidate_ids: ["candidate-1"],
  changes: [{ file: "app.py" }],
  validation: { isolated_tests: { status: "passed", profile: "syntax" } },
  status: "needs_review",
  acceptance_reason: null,
  acceptance_ready: true,
  comparison,
}
const suite = {
  id: "suite-1",
  image: "project-validator:local",
  candidate_ids: ["candidate-1"],
  suite_hash: "fixed-hash-12345678",
  snapshot_hash: "snapshot",
  test_files_hash: "files",
  origin: "imported",
  suite: {
    title: "这个项目的独立验收",
    summary: "检查安全和正常功能",
    language: "python",
    files: { "test_check.py": "# team reviewed tests" },
    cases,
    assumptions: [],
  },
}

test("Native 语法检查通过后保留补丁完成状态，等待独立前后对比", async ({
  page,
}) => {
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
    "/audits/task-1/stages": [
      {
        id: record.stage_id,
        kind: "repair",
        status: "completed",
        phase: "repair_result_ready",
        inputs: { candidate_ids: record.candidate_ids },
        result: { repair_id: record.id },
        created_at: "2026-12-01T04:00:00Z",
      },
    ],
    "/audits/task-1/repairs": [
      {
        ...record,
        status: "checks_passed",
        validation: {
          syntax: { status: "passed" },
          rescan: { status: "not_run" },
        },
        comparison: { status: "missing" },
        acceptance_ready: false,
      },
    ],
  })
  await page.goto("/audits/task-1?stage=repair")
  const workflow = page.getByRole("list", { name: "代码修复流程" })
  await expect(workflow.getByText("补丁已生成", { exact: true })).toBeVisible()
  await expect(
    workflow.getByText("语法已通过，项目前后对比待运行", { exact: true }),
  ).toBeVisible()
  await expect(workflow.getByText("已完成", { exact: true })).toHaveCount(2)
  await expect(
    page.getByRole("button", { name: "审阅后接受补丁" }),
  ).toHaveCount(0)
})

test("修复任务结束后继续读取仍在运行的前后对比", async ({ page }) => {
  let finished = false
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
    "/audits/task-1/stages": [
      {
        id: comparison.stage_id,
        kind: "verification",
        status: "completed",
        phase: "verification_ready",
        inputs: { repair_id: record.id },
        result: {},
        created_at: "2026-11-30T06:00:00Z",
      },
    ],
  })
  await page.route("**/audits/task-1/repairs", (route) =>
    route.fulfill({
      json: [
        finished
          ? record
          : {
              ...record,
              acceptance_ready: false,
              comparison: { status: "running", stage_id: comparison.stage_id },
            },
      ],
    }),
  )
  await page.goto("/audits/task-1?stage=repair")
  await page.getByText("修复测试", { exact: true }).click()
  await page.getByText("前后对比详情", { exact: true }).click()
  await expect(
    page.getByText("正在运行前后对比", { exact: true }),
  ).toBeVisible()
  finished = true
  await expect(
    page.getByText("所列测试前后对比通过，待审阅", { exact: true }),
  ).toBeVisible()
})

test("按当前测试证据接受，并显示中文前后对比", async ({ page }) => {
  await mockAuditApi(page, {
    "/audits/task-1/repairs": [record],
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
  })
  await page.goto("/audits/task-1?stage=repair")
  await page.getByText("修复测试", { exact: true }).click()
  await page.getByText("前后对比详情", { exact: true }).click()
  await expect(page.getByText("已复现风险")).toBeVisible()
  await expect(page.getByText("普通中文输入")).toBeVisible()
  const accept = page.getByRole("button", { name: "审阅后接受补丁" })
  const sent = page.waitForRequest(
    (r) =>
      r.url().endsWith("/repairs/repair-1/accept") && r.method() === "POST",
  )
  await accept.click()
  expect((await sent).postDataJSON()).toMatchObject({
    comparison_stage_id: "comparison-1",
    test_reviewed: true,
  })
})

test("测试证据不足时仍能下载草稿并进入规则生成", async ({ page }) => {
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
    "/audits/task-1/repairs": [
      {
        ...record,
        acceptance_ready: false,
        validation_summary: [
          { label: "语法检查", status: "通过" },
          { label: "项目测试", status: "未执行" },
          { label: "功能测试", status: "未执行" },
          { label: "漏洞验证", status: "证据不足" },
        ],
        comparison: {
          ...comparison,
          status: "inconclusive",
          summary: "原代码也通过，没有复现漏洞",
          cases: [
            { ...cases[0], before: "passed", before_label: "通过" },
            cases[1],
          ],
        },
      },
    ],
  })
  await page.goto("/audits/task-1?stage=repair")
  await page.getByText("修复测试", { exact: true }).click()
  const tests = page.getByRole("region", { name: "修复测试", exact: true })
  await expect(tests.getByText("证据不足", { exact: true })).toBeVisible()
  await expect(tests.getByText("自动检查详情", { exact: true })).toBeVisible()
  await expect(tests.getByText("项目验收测试", { exact: true })).toBeVisible()
  await expect(
    page.getByRole("button", { name: "下载当前 Diff" }),
  ).toBeEnabled()
  await expect(
    page.getByRole("button", { name: "审阅后接受补丁" }),
  ).toHaveCount(0)
  await page.getByRole("button", { name: "前往规则生成" }).click()
  await expect(
    page.getByRole("button", { name: "生成规则", exact: true }),
  ).toBeEnabled()
})

test("选择项目测试集时生成补丁仍可独立提交并保留自动静态检查", async ({
  page,
}) => {
  await mockAuditApi(page, {
    "/audits/task-1/verification-suites": [
      { ...suite, id: "ai-draft", origin: "ai_generated" },
      suite,
    ],
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
  })
  await page.goto("/audits/task-1?stage=repair")
  await page.getByText("修复测试", { exact: true }).click()
  await page.getByText("项目验收测试", { exact: true }).click()
  await expect(page.getByLabel("选择项目验收测试集")).toHaveValue("suite-1")
  await page.getByLabel("选择项目验收测试集").selectOption("suite-1")
  const sent = page.waitForRequest(
    (r) => r.url().endsWith("/task-1/repair") && r.method() === "POST",
  )
  await page
    .getByRole("button", { name: "生成修复补丁（1 项）", exact: true })
    .click()
  const request = (await sent).postDataJSON()
  expect(request.verification_suite_id).toBeUndefined()
  expect(request.rescan).toBeUndefined()
  expect(request).toMatchObject({ validation_profile: "syntax" })
  await expect(
    page.getByText(/所选目标均由 AI 发现且未关联 CodeQL 告警/),
  ).toBeVisible()
})

test("新对比开始后保留草稿，结束后只能接受最新验证记录", async ({ page }) => {
  let current = record
  await mockAuditApi(page, {
    "/audits/task-1/verification-suites": [suite],
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
  })
  await page.route("**/audits/task-1/repairs", (route) =>
    route.fulfill({ json: [current] }),
  )
  const nextComparison = {
    ...comparison,
    stage_id: "comparison-2",
    receipt_hash: "receipt-2",
  }
  await page.route("**/repairs/repair-1/verify", async (route) => {
    current = {
      ...record,
      acceptance_ready: false,
      comparison: { ...nextComparison, status: "running" },
    }
    await route.fulfill({
      status: 201,
      json: { id: "comparison-2", kind: "verification", status: "completed" },
    })
  })
  await page.goto("/audits/task-1?stage=repair")
  await page.getByText("修复测试", { exact: true }).click()
  const accept = page.getByRole("button", { name: "审阅后接受补丁" })
  await expect(accept).toBeEnabled()
  await page.getByRole("button", { name: "运行修复前后对比" }).click()
  await expect(accept).toHaveCount(0)
  await expect(
    page.getByRole("button", { name: "下载当前 Diff" }),
  ).toBeEnabled()
  current = { ...record, comparison: nextComparison }
  await expect(accept).toBeEnabled()
  const sent = page.waitForRequest((r) =>
    r.url().endsWith("/repairs/repair-1/accept"),
  )
  await accept.click()
  expect((await sent).postDataJSON()).toMatchObject({
    comparison_stage_id: "comparison-2",
  })
})
