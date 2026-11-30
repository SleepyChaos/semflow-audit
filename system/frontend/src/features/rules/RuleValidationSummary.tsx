import type { RuleVersion } from "@/api/stages"
import { checkTone } from "@/features/stages/check-state"
import { ruleTests } from "./rule-tests"

export function RuleValidationSummary({ rule }: { rule: RuleVersion }) {
  return (
    <details>
      <summary>测试详情</summary>
      <div className="rule-validation-grid">
        {ruleTests(rule).map(({ label, text, failed }) => (
          <div key={label} data-status={failed ? "attention" : checkTone(text)}>
            <span>{label}</span>
            <strong>{text}</strong>
          </div>
        ))}
      </div>
      <details>
        <summary>样例与预期位置</summary>
        <pre className="source-code">
          {JSON.stringify(rule.fixtures, null, 2)}
        </pre>
      </details>
      {rule.holdout_id && <p>独立测试集 {rule.holdout_id}</p>}
      <details>
        <summary>测试记录与覆盖分析</summary>
        <pre className="source-code">
          {JSON.stringify(rule.validation, null, 2)}
        </pre>
      </details>
    </details>
  )
}
