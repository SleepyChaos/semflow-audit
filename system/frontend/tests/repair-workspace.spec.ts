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
  await expect(
    page.getByRole("button", { name: "生成修复补丁" }),
  ).toBeDisabled()
  await expect(page.getByText("还没有可修复的真实漏洞")).toBeVisible()
  await page.getByRole("link", { name: "查看复核结果" }).click()
  await expect(page).toHaveURL(/stage=review/)
})
test("唯一确认候选自动选中，允许取消并发送隔离验证选项", async ({ page }) => {
  await mockAuditApi(page, {
    "/audits/task-1/candidates": [{ ...candidate, status: "confirmed" }],
  })
  await page.goto("/audits/task-1?stage=repair")
  const target = page.getByRole("checkbox", {
    name: `选择修复：${candidate.title}`,
  })
  const start = page.getByRole("button", { name: /^生成修复补丁(?:（\d+ 项）)?$/ })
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
    rescan: true,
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
        changes: [],
        validation: {},
        status: "checks_passed",
      },
    ],
    "/audits/task-1/verification-suites": [
      {
        id: "suite-old",
        image: "sha256:" + "1".repeat(64),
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
  await expect(
    page.getByRole("button", { name: "修复前后对比", exact: true }),
  ).toBeEnabled()
  const sent = page.waitForRequest(
    (r) => r.url().endsWith("/verification-suites/generate") && r.method() === "POST",
  )
  await page.getByRole("button", { name: "生成验收测试", exact: true }).click()
  expect((await sent).postDataJSON()).toEqual({
    candidate_ids: ["candidate-1"],
    image: "",
    requirements: "",
  })
})

test("报告未生成补丁即可下载；接受失败保留审阅理由", async ({ page }) => {
  await mockAuditApi(page, {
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
  await page
    .getByLabel("补丁审阅理由")
    .fill("已核实修改和语法验证但尚需人工复核")
  await page.getByRole("checkbox", { name: "已审阅测试断言和前后结果" }).check()
  await page.getByRole("button", { name: "接受此补丁" }).click()
  await expect(
    page.getByRole("alert").filter({ hasText: "验证结果已变化" }).first(),
  ).toBeVisible()
  await expect(page.getByLabel("补丁审阅理由")).toHaveValue(
    "已核实修改和语法验证但尚需人工复核",
  )
})
