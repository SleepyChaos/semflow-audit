import { Link } from "@tanstack/react-router"
import type { RuleVersion, StageRun } from "@/api/stages"
import { Badge } from "@/components/ui/badge"
import { RuleActions, RuleDownload } from "./RuleActions"
import { RulePublicationForm } from "./RuleGenerationForm"
import { RuleValidationSummary } from "./RuleValidationSummary"
export function RuleCard({
  rule,
  awaiting = false,
  embedded = false,
  publicationStage,
}: {
  rule: RuleVersion
  awaiting?: boolean
  embedded?: boolean
  publicationStage?: StageRun
}) {
  return (
    <article className="candidate-card rule-card" id={`rule-${rule.id}`}>
      <header>
        <h4>{rule.title}</h4>
        <Badge variant="outline">
          {(
            {
              draft: "草稿",
              validated: "验收通过",
              published: "已发布",
              retired: "已停用",
              failed: "验收失败",
            } as Record<string, string>
          )[rule.status] ?? rule.status}
        </Badge>
      </header>
      <p>
        {(
          {
            review_anchor: "复审锚点",
            vulnerability_detector: "漏洞检测规则",
            framework_model: "框架建模",
          } as Record<string, string>
        )[rule.purpose] ?? rule.purpose}{" "}
        · 版本 {rule.id.slice(0, 8)}
      </p>
      {(embedded || publicationStage) && (
        <div className="stage-row">
          <RuleDownload ruleId={rule.id} />
          {embedded && (
            <Link
              className="text-action"
              to="/rules"
              search={{ ruleId: rule.id }}
            >
              在规则库查看 →
            </Link>
          )}
        </div>
      )}
      <RuleValidationSummary rule={rule} />
      {!embedded && (
        <div className="stage-row">
          <Link
            className="text-action"
            to="/audits/$auditId"
            params={{ auditId: rule.audit_id }}
            search={{ stage: "rules" }}
          >
            来源审计任务 →
          </Link>
          {rule.status === "published" && (
            <Link
              className="button-link outline"
              to="/audits/new"
              search={{ ruleId: rule.id }}
            >
              用于新审计
            </Link>
          )}
        </div>
      )}
      <details open={embedded}>
        <summary>查询与模型模块</summary>
        <pre className="source-code">{rule.query}</pre>
        {Object.entries(rule.modules).map(([name, content]) => (
          <pre className="source-code" key={name}>
            {`${name}\n${content}`}
          </pre>
        ))}
      </details>
      <details>
        <summary>RAG 检索引用</summary>
        {rule.retrieval.map((item) => (
          <article key={item.id}>
            <h4>{item.title}</h4>
            <p>
              {item.source} · {item.version.slice(0, 16)}
            </p>
            <pre className="source-code">{item.content}</pre>
          </article>
        ))}
      </details>
      {!embedded && !publicationStage && (
        <div className="stage-row">
          <RuleActions rule={rule} awaiting={awaiting} />
        </div>
      )}
      {publicationStage && (
        <RulePublicationForm rule={rule} sourceStage={publicationStage} />
      )}
    </article>
  )
}
