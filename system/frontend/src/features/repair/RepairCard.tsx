import type { RepairRecord } from "@/api/stages"
import { Badge } from "@/components/ui/badge"
import { labelStatus } from "@/features/stages/stage-labels"
import { RepairDiff } from "./RepairDiff"

export function RepairCard({ record }: { record: RepairRecord }) {
  return (
    <article className="candidate-card repair-result">
      <header>
        <h3>
          修复补丁 · {new Set(record.changes.map((change) => change.file)).size}{" "}
          个文件
        </h3>
        <Badge variant="outline">
          {record.acceptance_ready && record.status !== "accepted"
            ? "前后对比通过，待接受"
            : record.status === "accepted"
              ? "已人工接受"
              : record.status === "checks_passed"
                ? "已有检查通过"
                : labelStatus(record.status)}
        </Badge>
      </header>
      <RepairDiff record={record} />
      <p className="page-note">
        下载和接受不会改写原始快照；接受补丁表示已审阅当前
        Diff、测试断言和前后验证结果。
      </p>
    </article>
  )
}
