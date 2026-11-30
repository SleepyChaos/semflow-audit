import type { RuleVersion } from "@/api/stages"

const statusNames: Record<string, string> = {
  passed: "通过",
  failed: "未通过",
  error: "执行失败",
  blocked: "受阻",
  target_detected: "已确认命中目标漏洞",
  target_missed: "未匹配目标漏洞",
  already_covered: "原有规则已覆盖目标",
  candidate_match_needs_confirmation: "匹配到候选，待确认是否为同一漏洞",
  baseline_match_needs_confirmation: "与原有告警相近，待核对",
  not_evaluated: "未评估",
  not_run: "未运行",
  missing: "缺失",
  stale: "结果已失效",
  inconclusive: "结果未定",
  legacy_not_evaluated: "历史版本未评估",
}

function checkStatus(value: unknown): string {
  if (typeof value === "string") return value
  if (value && typeof value === "object" && "status" in value)
    return checkStatus(value.status)
  return "not_run"
}

export function ruleTests(rule: RuleVersion) {
  const validation = rule.validation
  const checks = [
    { label: "编译", status: checkStatus(validation.compile), required: true },
    {
      label: "样例检查",
      status: checkStatus(validation.development),
      required: true,
    },
    { label: "项目回归", status: checkStatus(validation.project_replay) },
    { label: "独立测试", status: checkStatus(validation.independent_holdout) },
    ...(rule.fixtures_approved && validation.tests != null
      ? [{ label: "批准后的样例复验", status: checkStatus(validation.status) }]
      : []),
  ]
  return checks.map((check) => ({
    ...check,
    text: statusNames[check.status] ?? "结果未确定",
    failed: [
      "failed",
      "error",
      "blocked",
      "target_missed",
      "already_covered",
      "missing",
      "stale",
    ].includes(check.status),
  }))
}
