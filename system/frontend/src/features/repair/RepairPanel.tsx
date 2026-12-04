import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Link } from "@tanstack/react-router"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import type { AuditRun } from "@/api/audits"
import {
  getCandidates,
  getRepairs,
  localizeRepairs,
  type StageRun,
  startStage,
} from "@/api/stages"
import {
  getVerificationSuites,
  preferredVerificationSuite,
} from "@/api/verification"
import { Button } from "@/components/ui/button"
import { currentReviewCandidates } from "@/features/ai-review/review-status"
import { StageHistory } from "@/features/stages/StageHistory"
import { WorkflowSteps } from "@/features/stages/WorkflowSteps"
import { RepairActions } from "./RepairActions"
import { RepairCard } from "./RepairCard"
import { RepairTargets } from "./RepairTargets"
import { RepairTestsPanel } from "./RepairTestsPanel"
import { repairProgressState } from "./repair-progress"

export function RepairPanel({
  run,
  stages,
  modelReady,
}: {
  run: AuditRun
  stages: StageRun[]
  modelReady: boolean
}) {
  const [selected, setSelected] = useState<string[]>()
  const [focused, setFocused] = useState("")
  const [recordId, setRecordId] = useState("")
  const [preferredSuiteId, setPreferredSuiteId] = useState("")
  const [engine, setEngine] = useState<"native" | "openhands">("native")
  const cache = useQueryClient()
  const active = stages.filter((stage) =>
    ["queued", "running"].includes(stage.status),
  )
  const repairBusy = active.some((stage) => stage.kind === "repair")
  const suiteBusy = active.some((stage) => stage.kind === "verification_suite")
  const comparisonBusy = active.some((stage) => stage.kind === "verification")
  const busy = repairBusy || suiteBusy || comparisonBusy
  const candidates = useQuery({
    queryKey: ["candidates", run.id],
    queryFn: () => getCandidates(run.id),
  })
  const repairs = useQuery({
    queryKey: ["repairs", run.id],
    queryFn: () => getRepairs(run.id),
    refetchInterval: (query) =>
      busy ||
      query.state.data?.some(
        (row) =>
          row.localization_pending ||
          row.comparison?.status === "queued" ||
          row.comparison?.status === "running",
      )
        ? 2500
        : false,
  })
  const translate = useMutation({
    mutationFn: () => localizeRepairs(run.id),
    onSuccess: () => cache.invalidateQueries({ queryKey: ["repairs", run.id] }),
  })
  useEffect(() => {
    if (
      repairs.data?.some((row) => row.needs_localization) &&
      translate.isIdle &&
      modelReady
    )
      translate.mutate()
  }, [repairs.data, translate.isIdle, translate.mutate, modelReady])
  const suites = useQuery({
    queryKey: ["verification-suites", run.id],
    queryFn: () => getVerificationSuites(run.id),
    refetchInterval: busy ? 2500 : false,
  })
  const reviewed = currentReviewCandidates(candidates.data ?? [])
  const confirmed = reviewed.filter(
    (row) =>
      (row.classification?.status === "confirmed" &&
        row.classification.source === "human") ||
      (!row.classification && row.status === "confirmed"),
  )
  const hasAiConfirmed = reviewed.some(
    (row) =>
      row.classification?.status === "confirmed" &&
      row.classification.source === "ai",
  )
  const defaultTargets = confirmed.length === 1 ? [confirmed[0].id] : []
  const targets = (selected ?? defaultTargets).filter((id) =>
    confirmed.some((row) => row.id === id),
  )
  const pureAiTargets =
    targets.length > 0 &&
    confirmed
      .filter((row) => targets.includes(row.id))
      .every((row) => row.origin === "ai" && !row.static_finding_id)
  const current = confirmed.find((row) => row.id === focused) ?? confirmed[0]
  const records = [...(repairs.data ?? [])].sort((a, b) => {
    const time = (id: string) =>
      stages.find((stage) => stage.id === id)?.created_at ?? ""
    return time(b.stage_id).localeCompare(time(a.stage_id))
  })
  const related = records.filter((row) =>
    row.candidate_ids.includes(current?.id ?? ""),
  )
  const selectedRecord = related.find((row) => row.id === recordId)
  const record = selectedRecord ?? related[0]
  const testTargets = record?.candidate_ids ?? (current ? [current.id] : [])
  const suite = preferredVerificationSuite(
    suites.data ?? [],
    testTargets,
    preferredSuiteId,
  )
  const start = useMutation({
    mutationFn: (candidateIds: string[]) =>
      startStage(run.id, "repair", {
        // Interface peer: RepairRequest.engine -> research_bridge.repair_requests.
        // AGENT: preserve the explicit algorithm choice across both send/receive
        // boundaries; an unavailable OpenHands worker must never fall back to native.
        engine,
        candidate_ids: candidateIds,
        allowed_paths: [],
        validation_profile: "syntax",
        // Peer: stage_lifecycle owns the omitted-rescan default and freezes it.
      }),
    onSuccess: () => cache.invalidateQueries(),
    onError: (error: Error) => toast.error(error.message),
  })
  return (
    <section className="stage-section downstream-workspace">
      {candidates.error || repairs.error ? (
        <p role="alert">
          读取失败：{candidates.error?.message ?? repairs.error?.message}
        </p>
      ) : candidates.isPending || repairs.isPending ? (
        <p role="status">正在读取漏洞和修复记录…</p>
      ) : (
        <section
          className="candidate-workspace result-workspace"
          aria-label="修复结果工作区"
        >
          <RepairTargets
            candidates={confirmed}
            selected={targets}
            focused={current?.id}
            onSelect={setSelected}
            onFocus={(id) => {
              setFocused(id)
              setRecordId("")
            }}
            busy={repairBusy}
            records={records}
            stages={stages}
          />
          <section
            className="result-detail-scroll"
            aria-label="修复验证与代码对比"
            key={current?.id ?? "empty"}
          >
            {current ? (
              <>
                <header className="result-detail-heading">
                  <h3>{current.review?.detail?.title ?? current.title}</h3>
                  <p>
                    {current.location.file}:{current.location.line} ·{" "}
                    {current.weakness}
                  </p>
                  {related.length > 1 && (
                    <label>
                      修复记录{" "}
                      <select
                        className="native-select"
                        aria-label="查看修复记录"
                        value={record?.id ?? ""}
                        onChange={(e) => setRecordId(e.target.value)}
                      >
                        {related.map((row, i) => (
                          <option value={row.id} key={row.id}>
                            {i === 0 ? "最新尝试" : "历史尝试"} ·{" "}
                            {row.id.slice(0, 8)}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                </header>
                <section
                  className="detail-stage-controls"
                  aria-label="代码修复操作"
                >
                  <div className="stage-row">
                    <label className="result-inline-setting">
                      修复引擎{" "}
                      <select
                        className="native-select"
                        value={engine}
                        disabled={repairBusy || start.isPending}
                        onChange={(event) =>
                          setEngine(event.target.value as typeof engine)
                        }
                      >
                        <option value="native">Native</option>
                        <option value="openhands">OpenHands</option>
                      </select>
                    </label>
                    <Button
                      disabled={
                        !modelReady ||
                        !targets.length ||
                        repairBusy ||
                        start.isPending
                      }
                      onClick={() => {
                        if (targets.includes(current.id)) setRecordId("")
                        start.mutate(targets)
                      }}
                    >
                      {start.isPending
                        ? "正在提交…"
                        : `生成修复补丁${targets.length ? `（${targets.length} 项）` : ""}`}
                    </Button>
                    <RepairActions
                      key={record?.id ?? "empty"}
                      record={record}
                      busy={comparisonBusy}
                    />
                  </div>
                  <p className="page-note">
                    补丁按左侧勾选的漏洞生成。
                    {targets.length > 0 &&
                      !targets.includes(current.id) &&
                      "当前查看的漏洞未勾选。"}
                    {pureAiTargets
                      ? "所选目标均由 AI 发现且未关联 CodeQL 告警，自动运行语法检查。"
                      : "生成补丁时自动做语法检查，静态来源或已关联 CodeQL 告警的目标会触发复扫。"}
                  </p>
                  <WorkflowSteps
                    steps={
                      repairProgressState(
                        stages,
                        records,
                        current.id,
                        selectedRecord,
                      ).steps
                    }
                    label="代码修复流程"
                  />
                  {start.error && start.variables.includes(current.id) && (
                    <p role="alert">{start.error.message}</p>
                  )}
                  {translate.error && (
                    <p role="alert">
                      中文修复解读生成失败：{translate.error.message}
                    </p>
                  )}
                </section>
                <details className="repair-tests-disclosure">
                  <summary>修复测试</summary>
                  <RepairTestsPanel
                    auditId={run.id}
                    targets={testTargets}
                    record={record}
                    suite={suite}
                    onSelectSuite={setPreferredSuiteId}
                    modelReady={modelReady}
                    suiteBusy={suiteBusy}
                    comparisonBusy={comparisonBusy}
                    stages={stages}
                  />
                </details>
                {record ? (
                  <>
                    <p className="page-note">
                      本补丁关联 {record.candidate_ids.length}{" "}
                      个修复目标，下方展示完整补丁及实际验证范围。
                    </p>
                    <RepairCard key={record.id} record={record} />
                  </>
                ) : (
                  <div className="downstream-empty">
                    <h4>该漏洞尚未生成补丁</h4>
                    <p>
                      核对左侧选中的目标后，使用上方“生成修复补丁”开始修复。
                    </p>
                  </div>
                )}
              </>
            ) : (
              <div className="downstream-empty">
                <h4>暂无可修复的真实漏洞</h4>
                {!hasAiConfirmed && <p>先在 AI 复审中确认漏洞分类。</p>}
              </div>
            )}
          </section>
        </section>
      )}
      {hasAiConfirmed && (
        <p className="page-note">
          AI 判定为真实的漏洞可在{" "}
          <Link
            className="text-action"
            to="/audits/$auditId"
            params={{ auditId: run.id }}
            search={{ stage: "review" }}
          >
            AI 复审中人工确认
          </Link>
          后进入修复。
        </p>
      )}
      <details className="downstream-disclosure">
        <summary>后台执行历史</summary>
        <StageHistory stages={stages} />
      </details>
    </section>
  )
}
