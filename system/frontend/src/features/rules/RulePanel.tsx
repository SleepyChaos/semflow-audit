import { useQuery } from "@tanstack/react-query"
import { Link } from "@tanstack/react-router"
import { useEffect, useRef, useState } from "react"
import type { AuditRun } from "@/api/audits"
import {
  type Capabilities,
  getCandidates,
  getRules,
  type StageRun,
} from "@/api/stages"
import { Badge } from "@/components/ui/badge"
import { currentReviewCandidates } from "@/features/ai-review/review-status"
import { StageHistory } from "@/features/stages/StageHistory"
import { RuleCard } from "./RuleCard"
import { RuleGenerationForm } from "./RuleGenerationForm"

export function RulePanel({
  run,
  stages,
  capabilities,
}: {
  run: AuditRun
  stages: StageRun[]
  capabilities?: Capabilities
}) {
  const [focused, setFocused] = useState("")
  const [versionId, setVersionId] = useState("")
  const [requestedStage, setRequestedStage] = useState("")
  const resultHeading = useRef<HTMLHeadingElement>(null)
  const busy = stages.some(
    (row) => row.kind === "rule" && ["queued", "running"].includes(row.status),
  )
  const candidates = useQuery({
    queryKey: ["candidates", run.id],
    queryFn: () => getCandidates(run.id),
  })
  const rules = useQuery({
    queryKey: ["rules", run.language],
    queryFn: () => getRules(run.language),
    refetchInterval: busy ? 2500 : false,
  })
  const confirmed = currentReviewCandidates(candidates.data ?? []).filter(
    (row) =>
      row.classification?.status === "confirmed" ||
      (!row.classification && row.status === "confirmed"),
  )
  const taskRules = (rules.data ?? [])
    .filter((row) => row.audit_id === run.id)
    .sort((a, b) => {
      const time = (id: string) =>
        stages.find((stage) => stage.id === id)?.created_at ?? ""
      return time(b.stage_id).localeCompare(time(a.stage_id))
    })
  const sourceId = (stageId: string) =>
    stages.find((row) => row.id === stageId)?.inputs.candidate_id
  const standalone = taskRules.filter(
    (row) => !confirmed.some((c) => c.id === sourceId(row.stage_id)),
  )
  const standaloneRule = standalone.find((row) => `rule:${row.id}` === focused)
  const firstWithRule = confirmed.find((candidate) =>
    taskRules.some((item) => sourceId(item.stage_id) === candidate.id),
  )
  const current = standaloneRule
    ? undefined
    : (confirmed.find((row) => row.id === focused) ??
      firstWithRule ??
      confirmed[0])
  const related = standaloneRule
    ? [standaloneRule]
    : taskRules.filter((row) => sourceId(row.stage_id) === current?.id)
  const rule =
    related.find((row) => row.stage_id === requestedStage) ??
    related.find((row) => row.id === versionId) ??
    related[0]
  const latestStage = stages
    .filter(
      (stage) =>
        stage.kind === "rule" &&
        (current
          ? stage.inputs?.candidate_id === current.id
          : standaloneRule
            ? stage.id === standaloneRule.stage_id
            : true),
    )
    .sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""))[0]
  const failure = latestStage?.result?.failure
  const failureMessage =
    latestStage?.error?.trim() ||
    (failure &&
    typeof failure === "object" &&
    "message" in failure &&
    typeof failure.message === "string"
      ? failure.message
      : "本次未生成规则。请查看后台执行历史。")
  const missingMaterials =
    failureMessage.includes("补知识/范例") ||
    (failure != null &&
      typeof failure === "object" &&
      "code" in failure &&
      failure.code === "materials_missing")
  const executionStopped = ["failed", "cancelled", "interrupted"].includes(
    latestStage?.status ?? "",
  )
  const ruleStage = rule?.stage_id
  useEffect(() => {
    if (requestedStage && ruleStage === requestedStage) {
      resultHeading.current?.focus()
    }
  }, [requestedStage, ruleStage])
  return (
    <section className="stage-section downstream-workspace">
      <section
        className="action-banner result-controls"
        aria-label="RAG 规则操作"
      >
        <div>
          <h3>RAG 规则生成</h3>
          <p>选择已确认的漏洞生成规则，系统会自动测试并保存草稿。</p>
        </div>
        <div className="stage-row">
          <RuleGenerationForm
            key={current?.id ?? "none"}
            auditId={run.id}
            candidate={current}
            capabilities={capabilities}
            busy={busy}
            onStarted={setRequestedStage}
            onView={
              rule && !executionStopped
                ? () => resultHeading.current?.focus()
                : undefined
            }
          />
        </div>
        {latestStage?.status === "failed" && (
          <div className="page-note" role="alert">
            <p>{failureMessage}</p>
            {missingMaterials && (
              <Link to="/knowledge" search={{ auditId: run.id }}>
                补充知识材料
              </Link>
            )}
          </div>
        )}
      </section>
      {candidates.error || rules.error ? (
        <p role="alert">
          读取失败：{candidates.error?.message ?? rules.error?.message}
        </p>
      ) : candidates.isPending || rules.isPending ? (
        <p role="status">正在读取漏洞与规则…</p>
      ) : (
        <section
          className="candidate-workspace result-workspace"
          aria-label="规则结果工作区"
        >
          <aside
            className="candidate-rail result-rail"
            aria-label="规则漏洞列表"
          >
            <div className="rail-heading">
              真实漏洞 <span>{confirmed.length} 项</span>
            </div>
            <div className="result-list">
              {confirmed.map((row) => {
                const versions = taskRules.filter(
                  (item) => sourceId(item.stage_id) === row.id,
                )
                return (
                  <button
                    type="button"
                    className="candidate-option"
                    key={row.id}
                    aria-pressed={current?.id === row.id}
                    onClick={() => {
                      setFocused(row.id)
                      setVersionId("")
                      setRequestedStage("")
                    }}
                  >
                    <span>{row.review?.detail?.title ?? row.title}</span>
                    <small>
                      {row.location.file}:{row.location.line} · {row.weakness}
                    </small>
                    {versions.length > 0 ? (
                      <Badge
                        variant="outline"
                        className="border-[#b6d9c8] bg-[#e7f5ee] text-[#24674b]"
                      >
                        已生成规则
                        {versions.length > 1 && ` · ${versions.length} 个版本`}
                      </Badge>
                    ) : (
                      <small>尚未生成规则</small>
                    )}
                  </button>
                )
              })}
              {standalone.map((row) => (
                <button
                  type="button"
                  className="candidate-option"
                  key={row.id}
                  aria-pressed={rule?.id === row.id}
                  onClick={() => {
                    setFocused(`rule:${row.id}`)
                    setVersionId("")
                    setRequestedStage("")
                  }}
                >
                  <span>{row.title}</span>
                  <small>独立规则 · {row.id.slice(0, 8)}</small>
                </button>
              ))}
              {!confirmed.length && !standalone.length && (
                <p className="page-note">
                  暂无确认真实的漏洞，请先核对候选证据并保存分类。
                </p>
              )}
            </div>
          </aside>
          <section
            className="result-detail-scroll"
            aria-label="规则内容与验收结果"
            key={current?.id ?? standaloneRule?.id ?? "empty"}
          >
            <header className="result-detail-heading">
              <h3 ref={resultHeading} tabIndex={-1}>
                {current?.review?.detail?.title ??
                  current?.title ??
                  standaloneRule?.title ??
                  "选择规则目标"}
              </h3>
              {current && (
                <p>
                  {current.location.file}:{current.location.line} ·{" "}
                  {current.weakness}
                </p>
              )}
              {related.length > 1 && (
                <label>
                  规则版本{" "}
                  <select
                    className="native-select"
                    aria-label="查看规则版本"
                    value={rule?.id ?? ""}
                    onChange={(e) => {
                      setRequestedStage("")
                      setVersionId(e.target.value)
                    }}
                  >
                    {related.map((row, i) => (
                      <option key={row.id} value={row.id}>
                        {i === 0 ? "最新版本" : "历史版本"} ·{" "}
                        {row.id.slice(0, 8)}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </header>
            {rule ? (
              <RuleCard key={rule.id} rule={rule} embedded />
            ) : (
              <div className="downstream-empty">
                <h4>该漏洞尚未生成检测规则</h4>
                <p>
                  {current?.review?.reason ??
                    "在左侧选择目标，然后点击「生成规则」。"}
                </p>
              </div>
            )}
          </section>
        </section>
      )}
      <details className="downstream-disclosure">
        <summary>后台执行历史</summary>
        <StageHistory stages={stages} />
      </details>
    </section>
  )
}
