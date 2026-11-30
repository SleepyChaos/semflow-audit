import type { RepairRecord, RuleVersion, StageRun } from "@/api/stages"
import { repairProgressState } from "@/features/repair/repair-progress"
import { ruleTests } from "@/features/rules/rule-tests"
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
    .sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""))[0]
  const rule = rules.find((row) => row.stage_id === latest?.id)
  const generate: WorkflowStep = {
    title: "生成规则",
    detail: "选择已确认漏洞并生成查询",
    status: "waiting",
  }
  const tests: WorkflowStep = {
    title: "测试",
    detail: "自动运行编译、样例检查和适用的项目回归",
    status: "waiting",
  }
  const save: WorkflowStep = {
    title: "保存草稿",
    detail: "草稿测试通过后自动保存至规则库",
    status: "waiting",
  }
  const steps = [generate, tests, save]
  if (!latest) return steps

  const testing = [
    "compile_draft",
    "execute_development",
    "project_single_rule",
    "validate_rule",
    "validate",
    "validation",
  ].includes(latest.phase)
  const saving = latest.phase === "save_rule"
  const running = ["queued", "running"].includes(latest.status)
  const awaiting = latest.status === "awaiting_confirmation"
  const finished = latest.status === "completed"
  const stopped = ["failed", "cancelled", "interrupted"].includes(latest.status)

  if (rule || testing || saving || awaiting) {
    Object.assign(generate, { detail: "查询已生成", status: "done" })
  } else if (stopped) {
    Object.assign(generate, {
      detail:
        latest.status === "cancelled" ? "本次执行已取消" : "请查看本次执行错误",
      status: "attention",
    })
  } else if (!finished) {
    Object.assign(generate, {
      detail:
        latest.phase === "queued" && latest.status === "running"
          ? "正在处理规则任务"
          : labelPhase(latest.phase),
      status: "active",
    })
  }

  if (rule) {
    const checks = ruleTests(rule)
    Object.assign(save, { detail: "已保存至规则库", status: "done" })
    if (running) {
      Object.assign(tests, { detail: "正在更新测试结果", status: "active" })
    } else if (
      rule.status === "failed" ||
      checks.some((check) => check.failed)
    ) {
      Object.assign(tests, {
        detail: "有未通过的检查，见测试详情",
        status: "attention",
      })
    } else if (awaiting) {
      Object.assign(tests, { detail: "等待人工确认样例", status: "attention" })
    } else if (stopped) {
      Object.assign(tests, {
        detail: "本次测试未完成，见后台执行历史",
        status: "attention",
      })
    } else if (
      checks
        .filter((check) => check.required)
        .every((check) => check.status === "passed")
    ) {
      Object.assign(tests, { detail: "编译与样例检查通过", status: "done" })
    } else {
      Object.assign(tests, {
        detail: "部分检查结果未记录，见测试详情",
        status: "attention",
      })
    }
  } else if (testing) {
    Object.assign(tests, {
      detail: stopped ? "测试未完成，见后台执行历史" : labelPhase(latest.phase),
      status: stopped ? "attention" : "active",
    })
  } else if (saving) {
    Object.assign(tests, { detail: "草稿测试通过", status: "done" })
    Object.assign(save, {
      detail: stopped ? "草稿保存未完成" : "正在保存草稿",
      status: stopped ? "attention" : "active",
    })
  } else if (finished || awaiting) {
    save.detail = "等待规则库返回草稿记录"
  }
  return steps
}
