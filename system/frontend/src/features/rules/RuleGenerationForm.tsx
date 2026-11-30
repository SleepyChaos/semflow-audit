import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import { toast } from "sonner"
import {
  type Candidate,
  type Capabilities,
  getRuleHoldouts,
  type RuleVersion,
  type StageRun,
  startStage,
} from "@/api/stages"
import { Button } from "@/components/ui/button"

export function RuleGenerationForm({
  auditId,
  capabilities,
  busy,
  candidate,
  onStarted,
  onView,
}: {
  auditId: string
  capabilities?: Capabilities
  busy: boolean
  candidate?: Candidate
  onStarted: (stageId: string) => void
  onView?: () => void
}) {
  const cache = useQueryClient()
  const start = useMutation({
    mutationFn: () =>
      startStage(auditId, "rule", {
        candidate_id: candidate!.id,
        requirement: `检测与「${candidate!.review?.detail?.title ?? candidate!.title}」相同的漏洞条件，依据原始源码和复核证据提炼规则，避免匹配正常行为。`,
        purpose: "vulnerability_detector",
        strategy: "auto",
        source_paths: [],
        // WIRE-SEND: RuleRequest.draft_only in platform app/contracts/stages.
        // AGENT: complete after development checks, with an unpublished draft.
        draft_only: true,
      }),
    onSuccess: (stage) => {
      onStarted(stage.id)
      return cache.invalidateQueries()
    },
    onError: (error: Error) => toast.error(error.message),
  })
  return (
    <>
      <Button
        disabled={
          busy ||
          start.isPending ||
          (!onView && (!candidate || !capabilities?.model_configured))
        }
        onClick={onView ?? (() => start.mutate())}
      >
        {busy || start.isPending
          ? "正在处理…"
          : onView
            ? "查看规则"
            : "生成规则"}
      </Button>
      {start.error && <p role="alert">{start.error.message}</p>}
    </>
  )
}

export function RulePublicationForm({
  rule,
  sourceStage,
}: {
  rule: RuleVersion
  sourceStage: StageRun
}) {
  const [holdout, setHoldout] = useState("")
  const cache = useQueryClient()
  const holdouts = useQuery({
    queryKey: ["rule-holdouts"],
    queryFn: getRuleHoldouts,
  })
  const available = (holdouts.data ?? []).filter(
    (row) => row.language === rule.language && row.purpose === rule.purpose,
  )
  const selectedHoldout = available.find((row) => row.id === holdout)
  const start = useMutation({
    mutationFn: () =>
      startStage(rule.audit_id, "rule", {
        ...sourceStage.inputs,
        holdout_id: selectedHoldout!.id,
        draft_only: false,
      }),
    onSuccess: () => cache.invalidateQueries(),
    onError: (error: Error) => toast.error(error.message),
  })
  return (
    <details>
      <summary>准备发布版本</summary>
      <p>选定独立验收集后生成一份待验收版本。</p>
      {available.length > 0 && (
        <label className="result-inline-setting">
          独立验收集
          <select
            className="native-select"
            aria-label="独立规则测试集"
            value={selectedHoldout?.id ?? ""}
            onChange={(e) => setHoldout(e.target.value)}
            disabled={start.isPending}
          >
            <option value="">请选择验收集</option>
            {available.map((row) => (
              <option key={row.id} value={row.id}>
                {row.operation} · {row.id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
      )}
      {holdouts.error && (
        <p role="alert">验收集读取失败：{holdouts.error.message}</p>
      )}
      {holdouts.isSuccess && available.length === 0 && <p>暂无对应验收集。</p>}
      <Button
        disabled={!selectedHoldout || start.isPending}
        onClick={() => start.mutate()}
      >
        {start.isPending ? "正在提交…" : "生成发布版本"}
      </Button>
      {start.isSuccess && <p role="status">发布版本已提交生成。</p>}
      {start.error && <p role="alert">{start.error.message}</p>}
    </details>
  )
}
