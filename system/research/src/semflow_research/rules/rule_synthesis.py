"""Algorithm extracted from app.services.rule_synthesis.

Runtime dependencies are passed explicitly; no platform ORM or configuration.
Changes to JSON require checking the corresponding semflow_contracts/wire peer.
"""

"""Bounded rule synthesis steps; graph state contains artifact references, not QL."""
import hashlib
import json

from semflow_contracts.modelio.stages import RuleResponse, RuleResponseV6

from semflow_research.adapters.codeql.custom import (
    compile_query,
    fixed_dependencies,
    prepare_query,
    query_digest,
    validate_fixtures,
    write_fixtures,
)
from semflow_research.adapters.codeql.flask_spec import generate_flask_spec
from semflow_research.adapters.codeql.model_spec import generate_framework_spec
from semflow_research.adapters.codeql.rule_spec import generate_from_spec
from semflow_research.adapters.codeql.type_probe import probe_types
from semflow_research.domain.errors import AuditError, ExecutionCancelled
from semflow_research.rules.deterministic_templates import (
    hardcoded_credentials_response,
)
from semflow_research.rules.rule_drafts import save_candidate, save_diagnostic
from semflow_research.state.models import RuleVersion


class RuleSynthesis:
    def __init__(self, service, *, _kernel):
        self._kernel = _kernel
        self.service = service

    def _pack(self, state):
        return self.service.directory / f"draft-{state['attempt'] - 1}"

    def _load(self, state):
        pack = self._pack(state)
        if state.get("candidate_digest"):
            self._verify_candidate(pack, state["candidate_digest"])
        return RuleResponse.model_validate_json((pack / "candidate.json").read_text())

    @staticmethod
    def _verify_candidate(pack, digest):
        content = (pack / "candidate.json").read_bytes()
        if hashlib.sha256(content).hexdigest() != digest:
            raise AuditError("已生成规则候选被修改，不能继续验证或持久化")

    def _phase(self, name):
        s = self.service
        s.repository.active(s.execution_id)
        s.repository.update(s.execution_id, phase=name, usage=s.provider.usage)

    def _context(self, state):
        _kernel = self._kernel
        from semflow_research.rules.rule_context import build_rule_context

        return build_rule_context(self, state, _kernel=_kernel)

    def _bounded_knowledge(self):
        return self.service.execution.method_version == "8" and (
            self._kernel.spec.module == "rules"
            and self._kernel.spec.inputs.generation.version == "2"
        )

    @property
    def attempt_limit(self):
        return 3 if self._bounded_knowledge() else 2

    def _model_knowledge_ids(self, state):
        if not self._bounded_knowledge():
            return {row["id"] for row in self._knowledge(state)}
        pack = self._pack(state)
        raw = (pack / "input.json").read_bytes()
        receipt = json.loads((pack / "generation-receipt.json").read_text())
        if hashlib.sha256(raw).hexdigest() != receipt["input_digest"]:
            raise AuditError("已保存规则输入与生成回执不一致", code="integrity_error")
        return set(json.loads(raw)["output_contract"]["knowledge_ids"])

    def _knowledge(self, state):
        _kernel = self._kernel
        if self.service.execution.method_version in {"6", "7", "8"}:
            from semflow_research.rules.rule_materials import load_rule_materials

            return load_rule_materials(self.service, state, _kernel=_kernel)[
                "knowledge"
            ]
        return state["knowledge"]

    def _deterministic_retry(self, context, attempt):
        if attempt < 2 or not context.get("compiler_feedback"):
            return None
        return hardcoded_credentials_response(context)

    def propose(self, state):
        _kernel = self._kernel
        self._phase("generate_rule")
        s = self.service
        attempt = state.get("attempt", 0) + 1
        if attempt > self.attempt_limit:
            raise AuditError("规则候选尝试预算已耗尽")
        context = self._context(state)
        if self._bounded_knowledge():
            from semflow_research.evidence.context_materials import semantic_policy
            from semflow_research.rules.rule_context import bound_rule_context

            max_chars = semantic_policy(s.directory, _kernel=_kernel)["context_chars"]
            context = bound_rule_context(context, max_chars)
        pack = s.directory / f"draft-{attempt - 1}"
        pack.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(context, ensure_ascii=False, indent=2)
        if s.execution.method_version in {"6", "7", "8"}:
            from semflow_research.evidence.context_materials import semantic_policy

            model_chars = (
                len(
                    json.dumps(
                        {"untrusted_analysis_material": context}, ensure_ascii=False
                    )
                )
                if s.execution.method_version == "8"
                else len(serialized)
            )
            if (
                model_chars
                > semantic_policy(s.directory, _kernel=_kernel)["context_chars"]
            ):
                raise AuditError(
                    "规则输入超过上下文预算；请缩小目标或参考材料",
                    code="context_budget",
                )
        input_digest = hashlib.sha256(serialized.encode()).hexdigest()
        receipt = pack / "generation-receipt.json"
        if receipt.exists():
            saved = json.loads(receipt.read_text())
            if saved["input_digest"] != input_digest:
                raise AuditError("恢复生成时输入与已保存的候选不一致")
            self._verify_candidate(pack, saved["candidate_digest"])
            return {
                "attempt": attempt,
                "draft_ok": False,
                "draft_path": str(pack.relative_to(s.directory)),
                "candidate_digest": saved["candidate_digest"],
            }
        if (pack / "input.json").exists():
            raise AuditError("上次候选生成未完整提交；保留产物，请创建新的规则阶段")
        (pack / "input.json").write_text(serialized)
        provenance = None
        from semflow_research.adapters.codeql.grounded_spec import (
            can_constrain,
            generate_grounded_spec,
        )

        response = self._deterministic_retry(context, attempt)
        if response is not None:
            provenance = {
                "coverage": "deterministic_template",
                "reason": "Repeated compiler feedback selected a bounded defensive template; normal compile, fixture, replay and human approval gates remain active.",
            }
        elif (
            s.execution.method_version in {"7", "8"}
            and s.experiment.get("generation_constraint", True)
            and can_constrain(context, strict_scope=s.execution.method_version == "8")
        ):
            response, provenance = generate_grounded_spec(
                s.provider, context, _kernel=_kernel
            )
        elif s.experiment.get("flask_route_spec"):
            response, provenance = generate_flask_spec(
                s.provider, context, _kernel=_kernel
            )
        elif s.experiment.get("framework_spec"):
            response, provenance = generate_framework_spec(
                s.provider,
                context,
                s.directory / f"spec-{attempt - 1}.json",
                _kernel=_kernel,
            )
        elif s.experiment.get("spec"):
            response, provenance = generate_from_spec(
                s.provider, context, _kernel=_kernel
            )
        else:
            response = s.provider.generate(
                "rule",
                context,
                RuleResponseV6
                if s.execution.method_version in {"6", "7", "8"}
                else RuleResponse,
            )
        if s.execution.method_version in {"7", "8"} and provenance is None:
            provenance = {
                "coverage": "free_ql_draft",
                "grammar": None,
                "reason": "Outside supported typed eval/SQL/reflected-XSS scope or explicit unconstrained experiment; compilation/development/project gates still apply",
            }
        if s.execution.method_version in {"6", "7", "8"}:
            from semflow_research.rules.rule_output import assign_namespace

            response = assign_namespace(
                response, pack, unique_logic=s.execution.method_version == "8"
            )
        save_candidate(s.directory, attempt - 1, response)
        (pack / "provenance.json").write_text(json.dumps(provenance))
        digest = hashlib.sha256((pack / "candidate.json").read_bytes()).hexdigest()
        temporary = pack / "generation-receipt.tmp"
        temporary.write_text(
            json.dumps({"input_digest": input_digest, "candidate_digest": digest})
        )
        temporary.replace(receipt)
        s.repository.active(s.execution_id)
        return {
            "attempt": attempt,
            "draft_ok": False,
            "draft_path": str(pack.relative_to(s.directory)),
            "candidate_digest": digest,
        }

    def _failure(self, state, exc, log):
        _kernel = self._kernel
        s = self.service
        pack = self._pack(state)
        if s.experiment.get("lsp") and (pack / "qlpack.yml").exists():
            (pack / "type_feedback.json").write_text(
                json.dumps(probe_types(pack, _kernel=_kernel))
            )
        diagnostic = save_diagnostic(pack, exc, log)
        if self._bounded_knowledge() and diagnostic["code"] == "compiler_error":
            from semflow_research.adapters.codeql.compiler_api import (
                compiler_api_feedback,
            )

            feedback = compiler_api_feedback(
                s.source_context.language, diagnostic["log_tail"], _kernel=_kernel
            )
            if feedback["status"] == "completed":
                path = pack / "type_feedback.json"
                if path.exists():
                    feedback["lsp"] = json.loads(path.read_text())
                path.write_text(json.dumps(feedback, ensure_ascii=False))
        s.repository.update(
            s.execution_id,
            result={
                **s.repository.get(s.execution_id).result,
                "last_diagnostic": diagnostic,
                "draft_attempts": state["attempt"],
            },
        )
        return {"draft_ok": False}

    @staticmethod
    def _fixtures(response):
        return {
            "positive": response.positive.model_dump(),
            "negative": response.negative.model_dump(),
        }

    def compile(self, state):
        _kernel = self._kernel
        self._phase("compile_draft")
        s = self.service
        response, pack = (self._load(state), self._pack(state))
        log = pack / "execution.log"
        try:
            if not set(map(str, response.knowledge_ids)).issubset(
                self._model_knowledge_ids(state)
            ):
                raise AuditError("模型引用了未检索到的知识片段")
            if s.inputs.strategy != "auto" and response.strategy != s.inputs.strategy:
                raise AuditError("生成策略与用户选择不一致")
            if s.modern and response.purpose != s.inputs.purpose:
                raise AuditError("规则用途与需求不一致")
            if (
                response.strategy == "model"
                or (s.modern and s.inputs.purpose == "framework_model")
            ) and (not response.modules):
                raise AuditError("模型补充策略必须包含 .qll 建模模块")
            if s.execution.method_version in {"6", "7", "8"}:
                from semflow_research.rules.rule_output import verify_module_imports

                verify_module_imports(response)
            prepare_query(
                pack,
                s.source_context.language,
                response.query,
                response.modules,
                fixed_dependencies(s.source_context.language, _kernel=_kernel),
            )
            fixtures = self._fixtures(response)
            for kind, fixture in fixtures.items():
                write_fixtures(
                    s.directory / f"fixture-check-{state['attempt'] - 1}" / kind,
                    s.source_context.language,
                    fixture,
                )
            if not fixtures["positive"]["expected"] or fixtures["negative"]["expected"]:
                raise AuditError("生成样本必须具有正例预期和空反例预期")
            compile_query(pack, log, _kernel=_kernel)
            s.repository.active(s.execution_id)
            return {"draft_ok": True}
        except ExecutionCancelled:
            raise
        except AuditError as exc:
            return self._failure(state, exc, log)

    def develop(self, state):
        _kernel = self._kernel
        self._phase("execute_development")
        s = self.service
        if not (
            s.execution.method_version in {"6", "7", "8"}
            or s.experiment.get("execute_dev")
        ):
            return {"draft_ok": True}
        from semflow_research.rules.rule_development import execute_development

        try:
            result = execute_development(
                s,
                self._pack(state),
                self._load(state),
                self._fixtures(self._load(state)),
                state["attempt"],
                runner=validate_fixtures,
                _kernel=_kernel,
            )
            s.repository.active(s.execution_id)
            if result["status"] != "passed":
                raise AuditError(
                    "生成样例真实执行不匹配；依据 development_feedback 修正样例或模型"
                )
            return {"draft_ok": True}
        except ExecutionCancelled:
            raise
        except AuditError as exc:
            return self._failure(
                state, exc, self._pack(state) / "development-execution.log"
            )

    def persist(self, state):
        _kernel = self._kernel
        self._phase("save_rule")
        s = self.service
        if not state.get("draft_ok"):
            raise AuditError("未通过的规则候选不能持久化为可审批规则")
        response, pack = (self._load(state), self._pack(state))
        development = pack / "development_feedback.json"
        with _kernel.records.transaction() as session:
            rule = session.optional_one(RuleVersion, execution_id=s.execution.id)
            if rule is None:
                rule = RuleVersion(
                    corpus_scope=s.source_context.corpus_scope,
                    snapshot_id=s.source_context.id,
                    execution_id=s.execution.id,
                    language=s.source_context.language,
                    purpose=s.inputs.purpose if s.modern else "unknown",
                    holdout_id=s.inputs.holdout_id,
                    title=response.title,
                    strategy=response.strategy,
                    query=response.query,
                    modules=response.modules,
                    query_hash=query_digest(response.query, response.modules),
                    dependencies=fixed_dependencies(
                        s.source_context.language, _kernel=_kernel
                    ),
                    fixtures=self._fixtures(response),
                    retrieval=[
                        r
                        for r in self._knowledge(state)
                        if r["id"] in set(map(str, response.knowledge_ids))
                    ],
                    validation={
                        "compile": "passed",
                        "coverage_analysis": response.coverage_analysis,
                        "attempts": state["attempt"],
                        "template_provenance": json.loads(
                            (pack / "provenance.json").read_text()
                        ),
                        "development": json.loads(development.read_text())
                        if development.exists()
                        else None,
                        "project_replay": json.loads(
                            (pack / "project-replay.json").read_text()
                        )
                        if (pack / "project-replay.json").exists()
                        else None,
                        "generation_version": s.execution.method_version,
                    },
                )
                session.save(rule)
                session.commit()
            elif rule.query_hash != query_digest(
                response.query, response.modules
            ) or rule.fixtures != self._fixtures(response):
                raise AuditError("恢复执行时已保存的规则与当前候选不一致")
            result = {
                "rule_id": str(rule.id),
                "coverage_analysis": response.coverage_analysis,
                "retrieval": rule.retrieval,
            }
        s.repository.update(
            s.execution_id, phase="awaiting_fixture_approval", result=result
        )
        return {"rule_id": result["rule_id"]}

    def replay_project(self, state):
        _kernel = self._kernel
        self._phase("project_single_rule")
        from semflow_research.rules.rule_project_validation import replay_project

        s, pack = (self.service, self._pack(state))
        result = replay_project(s, pack, _kernel=_kernel)
        from semflow_research.evidence.context_materials import save_json

        save_json(pack / "project-replay.json", result)
        if (
            result["status"] in {"target_missed", "already_covered"}
            and s.inputs.candidate_id
        ):
            return self._failure(
                state,
                AuditError("单规则补漏未通过；见 project_feedback"),
                pack / "project-execution.log",
            )
        return {"draft_ok": True}

    def exhausted(self, state):
        s = self.service
        s.repository.active(s.execution_id)
        diagnostic = json.loads((self._pack(state) / "diagnostic.json").read_text())
        raise AuditError(
            f"规则验证未通过，已保留 {state['attempt']} 次草稿。"
            f"最后一次诊断：{diagnostic['message']}"
        )
