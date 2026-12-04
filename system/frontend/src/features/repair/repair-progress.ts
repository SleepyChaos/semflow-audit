import type { RepairRecord, StageRun } from "@/api/stages"
import type { WorkflowStep } from "@/features/stages/WorkflowSteps"

const running = (status?: string) =>
  ["queued", "running"].includes(status ?? "")
const newest = (rows: StageRun[]) =>
  [...rows].sort((a, b) => b.created_at.localeCompare(a.created_at))[0]

export function repairProgressState(
  stages: StageRun[],
  records: RepairRecord[],
  candidateId: string,
  viewedRecord?: RepairRecord,
) {
  const related = records.filter((row) =>
    row.candidate_ids.includes(candidateId),
  )
  const repair = viewedRecord
    ? stages.find((stage) => stage.id === viewedRecord.stage_id)
    : newest(
        stages.filter(
          (stage) =>
            stage.kind === "repair" &&
            ((stage.inputs.candidate_ids as string[] | undefined)?.includes(
              candidateId,
            ) ||
              related.some((row) => row.stage_id === stage.id)),
        ),
      )
  const record =
    viewedRecord ??
    (repair ? related.find((row) => row.stage_id === repair.id) : related[0])
  const application = record?.validation.application as
    | { status?: string }
    | undefined
  const scope = record?.validation.semantic_scope as
    | { workspace_snapshot?: string }
    | undefined
  const tests = record?.validation.isolated_tests as
    | { status?: string; patched_snapshot_hash?: string }
    | undefined
  const rescan = record?.validation.rescan as
    | { status?: string; patched_snapshot_hash?: string }
    | undefined
  const syntax = record?.validation.syntax as { status?: string } | undefined
  const hasPatch = Boolean(
    record?.changes.length &&
      application?.status !== "failed" &&
      (scope?.workspace_snapshot ||
        tests?.patched_snapshot_hash ||
        rescan?.patched_snapshot_hash ||
        syntax?.status === "passed" ||
        application?.status === "passed"),
  )
  const targets = record?.candidate_ids ?? [candidateId]
  const suite = newest(
    stages.filter((stage) => {
      if (stage.kind !== "verification_suite") return false
      const ids = stage.result.candidate_ids ?? stage.inputs.candidate_ids
      return (
        Array.isArray(ids) &&
        ids.length === targets.length &&
        targets.every((id) => ids.includes(id))
      )
    }),
  )
  const verification = record
    ? newest(
        stages.filter(
          (stage) =>
            stage.kind === "verification" &&
            stage.inputs.repair_id === record.id,
        ),
      )
    : undefined
  const comparison = record?.comparison
  const suiteReady =
    suite?.status === "completed" || Boolean(comparison?.identity?.suite_id)
  const testing = testingStep(
    record,
    verification,
    suite,
    candidateId,
    syntax?.status ?? tests?.status,
    rescan?.status,
    suiteReady,
  )
  const steps: WorkflowStep[] = [
    {
      title: "生成修复补丁",
      detail: running(repair?.status)
        ? "正在生成修复补丁"
        : repair?.status === "failed"
          ? "本次补丁生成失败，可重试"
          : application?.status === "failed"
            ? "补丁未能应用到源码"
            : hasPatch
              ? "补丁已生成"
              : "勾选漏洞后生成补丁",
      status: running(repair?.status)
        ? "active"
        : repair?.status === "failed" || application?.status === "failed"
          ? "attention"
          : hasPatch
            ? "done"
            : "waiting",
    },
    testing,
    {
      title: "补丁草稿",
      detail:
        record?.status === "accepted"
          ? "补丁已接受，可下载"
          : record?.acceptance_ready
            ? "验证已通过，等待接受补丁"
            : hasPatch
              ? "可查看和下载 Diff"
              : "生成后可查看和下载 Diff",
      status: hasPatch || record?.status === "accepted" ? "done" : "waiting",
    },
  ]
  return {
    steps,
    current: steps.find((step) => step.status !== "done") ?? steps[2],
  }
}

function testingStep(
  record: RepairRecord | undefined,
  stage: StageRun | undefined,
  suite: StageRun | undefined,
  candidateId: string | undefined,
  syntax: string | undefined,
  rescan: string | undefined,
  suiteReady: boolean,
): WorkflowStep {
  const step: WorkflowStep = {
    title: "修复测试",
    detail: suiteReady
      ? "可运行项目测试或直接查看补丁"
      : "自动检查与项目前后对比",
    status: "waiting",
    attentionLabel: "待复核",
  }
  const comparison = record?.comparison
  if (running(stage?.status) || running(comparison?.status))
    return { ...step, detail: "正在对比修复前后的测试结果", status: "active" }
  if (running(suite?.status))
    return { ...step, detail: "正在准备项目测试集", status: "active" }
  if (stage?.status === "failed")
    return { ...step, detail: "验证执行失败，可重新运行", status: "attention" }
  if (stage?.status === "cancelled" || comparison?.status === "cancelled")
    return { ...step, detail: "验证已取消，尚未完成", status: "attention" }
  const cases =
    comparison?.cases?.filter(
      (test) => !candidateId || test.candidate_ids.includes(candidateId),
    ) ?? []
  const blocked = cases.find(
    (test) =>
      test.after !== "passed" ||
      test.before !==
        (test.category === "security" ? "assertion_failed" : "passed"),
  )
  if (blocked) return { ...step, detail: blocked.reason, status: "attention" }
  if (["failed", "inconclusive", "stale"].includes(comparison?.status ?? ""))
    return {
      ...step,
      detail:
        comparison?.status === "stale"
          ? "材料已变化，需要重新验证"
          : candidateId && cases.length
            ? "该项用例通过，关联补丁仍有其他验证未通过"
            : "验证未通过或证据不足，请查看具体结果",
      status: "attention",
    }
  if (comparison?.status === "passed" && record?.acceptance_ready)
    return {
      ...step,
      detail:
        rescan === "needs_review"
          ? "所列前后测试通过，接受补丁前请审阅 CodeQL 复扫结果"
          : "所列安全与功能测试通过",
      status: "done",
    }
  if (syntax === "failed" || ["failed", "needs_review"].includes(rescan ?? ""))
    return {
      ...step,
      detail:
        syntax === "failed"
          ? "补丁语法检查未通过"
          : rescan === "needs_review"
            ? "CodeQL 复扫结论仍需人工复核"
            : "CodeQL 复扫仍有待处理告警",
      status: "attention",
    }
  if (comparison?.status === "passed")
    return { ...step, detail: "所列安全与功能测试通过", status: "done" }
  if (suite?.status === "failed")
    return {
      ...step,
      detail: "项目测试集准备失败，可重新选择",
      status: "attention",
    }
  if (syntax === "passed")
    return { ...step, detail: "语法已通过，项目前后对比待运行" }
  return step
}
