import { useMutation, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { acceptRepair, downloadDiff, type RepairRecord } from "@/api/stages"
import { Button } from "@/components/ui/button"

export function RepairActions({
  record,
  busy,
}: {
  record?: RepairRecord
  busy: boolean
}) {
  const cache = useQueryClient()
  const accept = useMutation({
    mutationFn: (target: RepairRecord) =>
      acceptRepair(
        target.id,
        "用户已审阅补丁、测试断言及前后对比，接受所列测试范围内的修复。",
        target.comparison?.stage_id,
        true,
      ),
    onSuccess: () => cache.invalidateQueries(),
    onError: (error: Error) => toast.error(error.message),
  })
  if (!record) return null
  const application = record.validation.application as
    | { status?: string }
    | undefined
  return (
    <>
      <Button
        variant="outline"
        disabled={!record.changes.length || application?.status === "failed"}
        onClick={() =>
          downloadDiff(record.id).catch((error: Error) =>
            toast.error(error.message),
          )
        }
      >
        下载当前 Diff
      </Button>
      {record.acceptance_ready && record.status !== "accepted" && (
        <Button
          disabled={busy || accept.isPending}
          onClick={() => accept.mutate(record)}
        >
          审阅后接受补丁
        </Button>
      )}
      {accept.error && <p role="alert">{accept.error.message}</p>}
    </>
  )
}
