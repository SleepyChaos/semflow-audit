import type { RepairRecord, StageRun } from "@/api/stages"
import type { VerificationSuite } from "@/api/verification"
import { checkTone } from "@/features/stages/check-state"
import { RepairComparison } from "./RepairComparison"
import { RepairTestEvidence } from "./RepairTestEvidence"
import { ValidationSummary } from "./ValidationSummary"
import { VerificationSuitePanel } from "./VerificationSuitePanel"

const comparisonStatuses: Record<string, string> = {
  passed: "通过",
  failed: "未通过",
  inconclusive: "证据不足",
  stale: "待重新验证",
  queued: "排队中",
  running: "正在运行",
  cancelled: "已取消",
}

export function RepairTestsPanel({
  auditId,
  targets,
  record,
  suite,
  onSelectSuite,
  modelReady,
  suiteBusy,
  comparisonBusy,
  stages,
}: {
  auditId: string
  targets: string[]
  record?: RepairRecord
  suite?: VerificationSuite
  onSelectSuite: (id: string) => void
  modelReady: boolean
  suiteBusy: boolean
  comparisonBusy: boolean
  stages: StageRun[]
}) {
  const status = record?.comparison?.status ?? "missing"
  const comparison = comparisonStatuses[status] ?? "未运行"
  // The API's reader summary also contains rows derived from the comparison.
  // Here the comparison has its own status and case table.
  const checks = (record?.validation_summary ?? []).filter(
    ({ label }) => label !== "功能测试" && label !== "漏洞验证",
  )
  const invalidComparison = [
    "failed",
    "inconclusive",
    "stale",
    "cancelled",
  ].includes(status)
  return (
    <section
      className="action-banner result-controls repair-tests"
      aria-label="修复测试"
    >
      <div>
        <h3>修复测试</h3>
        <p>查看自动检查、选择项目测试集和运行前后对比。</p>
      </div>
      <div className="rule-validation-grid">
        {checks
          .filter(
            ({ label, status: check }) =>
              label !== "项目测试" || check !== "未执行",
          )
          .map(({ label, status: check }) => (
            <div
              key={label}
              data-status={check === "需复核" ? "attention" : checkTone(check)}
            >
              <span>{label}</span>
              <strong>{check}</strong>
            </div>
          ))}
        <div data-status={suiteBusy ? "active" : suite ? "done" : "waiting"}>
          <span>项目测试集</span>
          <strong>
            {suiteBusy ? "正在准备" : (suite?.suite.title ?? "未准备")}
            {!suiteBusy && suite?.origin === "ai_generated" && " · AI 草案"}
          </strong>
        </div>
        <div data-status={invalidComparison ? "attention" : checkTone(status)}>
          <span>修复前后对比</span>
          <strong>{comparison}</strong>
        </div>
      </div>
      {invalidComparison && (
        <p className="page-note">
          当前测试结果需要复核。可以查看补丁、下载 Diff 或继续生成规则。
        </p>
      )}
      <details>
        <summary>自动检查详情</summary>
        {checks.length > 0 ? (
          <ValidationSummary checks={checks} />
        ) : (
          <p className="page-note">补丁检查完成后，结果会显示在这里。</p>
        )}
        {record && (
          <details>
            <summary>技术记录</summary>
            <pre className="source-code">
              {JSON.stringify(record.validation, null, 2)}
            </pre>
          </details>
        )}
      </details>
      <details>
        <summary>项目验收测试</summary>
        <VerificationSuitePanel
          auditId={auditId}
          targets={targets}
          suiteId={suite?.id ?? ""}
          onSelect={onSelectSuite}
          modelReady={modelReady}
          busy={suiteBusy}
          stages={stages}
        />
      </details>
      {record && (
        <RepairComparison
          id={record.id}
          comparison={record.comparison}
          suiteId={suite?.id ?? ""}
          busy={comparisonBusy}
          accepted={record.status === "accepted"}
          patchAvailable={
            record.changes.length > 0 &&
            (record.validation.application as { status?: string } | undefined)
              ?.status !== "failed"
          }
        >
          <RepairTestEvidence auditId={auditId} record={record} />
        </RepairComparison>
      )}
    </section>
  )
}
