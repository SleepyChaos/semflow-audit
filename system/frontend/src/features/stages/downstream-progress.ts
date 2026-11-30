import type { RepairRecord, RuleVersion, StageRun } from "@/api/stages"
import { repairProgressState } from "@/features/repair/repair-progress"
import { labelPhase } from "./stage-labels"
import type { WorkflowStep } from "./WorkflowSteps"

export function repairProgress(
  stages: StageRun[],
  records: RepairRecord[],
): WorkflowStep[] {
  return repairProgressState(stages, records).steps
}
export function ruleProgress(
  stages: StageRun[],
  rules: RuleVersion[],
): WorkflowStep[] {
  const latest = [...stages]
    .filter((row) => row.kind === "rule")
    .sort((a, b) => b.created_at.localeCompare(a.created_at))[0]
  const rule = rules.find((row) => row.stage_id === latest?.id)
  const running = latest && ["queued", "running"].includes(latest.status)
  return [
    {
      title: "生成规则",
      detail: running
        ? labelPhase(latest.phase)
        : latest?.status === "failed"
          ? "请查看本次执行错误"
          : rule
            ? "规则草稿已保存"
            : "选择已确认漏洞并生成规则",
      status: running
        ? "active"
        : latest?.status === "failed"
          ? "attention"
          : rule
            ? "done"
            : "active",
    },
    {
      title: "查看产物",
      detail: rule
        ? "查询和检查结果已保存"
        : "生成后可查看查询、RAG 引用和检查结果",
      status: rule ? "done" : "waiting",
    },
  ]
}
