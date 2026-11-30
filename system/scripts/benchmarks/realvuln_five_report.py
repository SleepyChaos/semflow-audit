"""Produce an honest five-project report from a frozen receipt and prior results."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.benchmarks.realvuln_prepare import save

PROJECT_WINDOWS = {
    "realvuln-intentionally-vulnerable-python-application": (1, 1, 0),
    "realvuln-insecure-web": (3, 3, 0),
    "realvuln-dsvw": (5, 5, 0),
    "realvuln-vfapi": (8, 21, 13),
    "realvuln-damn-vulnerable-flask-application": (10, 11, 1),
}


def corrected_scores(scores: dict, freeze: dict) -> dict:
    """Correct only the known DvFlask denominator discrepancy."""

    output = json.loads(json.dumps(scores))
    official = {row["project"]: row for row in freeze["projects"]}
    for row in output["projects"]:
        project = row["id"]
        gold = official[project]
        row["gold_source"] = gold["gold_source"]
        row["paper_vulnerabilities"] = gold["vulnerabilities"]
        row["paper_traps"] = gold["traps"]
        inspected, planned, deferred = PROJECT_WINDOWS[project]
        row["window_status"] = {
            "inspected": inspected,
            "deferred": deferred,
            "uninspected": max(0, planned - inspected - deferred),
            "planned": planned,
        }
        if project.endswith("damn-vulnerable-flask-application"):
            for arm in row["arms"].values():
                # Official 3.1 relabels ID 003 as a trap. The historical run
                # left it unmatched, so only FN/TN change.
                arm["fn"] -= 1
                arm["tn"] += 1
                tp, fp, fn = arm["tp"], arm["fp"], arm["fn"]
                arm["precision"] = tp / (tp + fp) if tp + fp else 0
                arm["recall"] = tp / (tp + fn) if tp + fn else 0
                for beta in (1, 2, 3):
                    denominator = (1 + beta**2) * tp + beta**2 * fn + fp
                    arm[f"f{beta}"] = (
                        (1 + beta**2) * tp / denominator if denominator else 0
                    )
    aggregate = {}
    available_arms = tuple(
        arm
        for arm in ("codeql", "scout", "raw_union")
        if all(arm in row["arms"] for row in output["projects"])
    )
    for arm in available_arms:
        cards = [row["arms"][arm] for row in output["projects"]]
        tp = sum(row["tp"] for row in cards)
        fp = sum(row["fp"] for row in cards)
        fn = sum(row["fn"] for row in cards)
        tn = sum(row["tn"] for row in cards)
        card = {"tp": tp, "fp": fp, "fn": fn, "tn": tn}
        card["precision"] = tp / (tp + fp) if tp + fp else 0
        card["recall"] = tp / (tp + fn) if tp + fn else 0
        for beta in (1, 2, 3):
            denominator = (1 + beta**2) * tp + beta**2 * fn + fp
            card[f"f{beta}"] = (1 + beta**2) * tp / denominator if denominator else 0
        aggregate[arm] = card
    output["aggregate_corrected"] = aggregate
    output["fn_diagnostics"] = {
        row["id"]: [
            {
                "paper_label": finding_id,
                "file": None,
                "cwe": None,
                "location": None,
                "nearest_candidate": None,
                "inspected_window": None,
                "uncovered": None,
                "matcher_undercount": None,
                "diagnosis": "gold_bytes_unavailable",
            }
            for finding_id in row["arms"]["raw_union"]["ground_truth_ids_by_outcome"][
                "FN"
            ]
        ]
        for row in output["projects"]
    }
    output["correction"] = (
        "DvFlask ID 003 is a 3.1 trap. Historical counts were 15 vulnerabilities/4 traps, corrected to 14/5. No gold label was edited."
    )
    return output


def report(scores: dict, corrected: dict, freeze: dict) -> str:
    lines = [
        "# RealVuln 五项目复测与论文 3.1 金标对比",
        "",
        "本报告保留 2026-11-27 的五项目 CodeQL、Scout 和原始并集结果，并按官方 RealVuln 3.1 发布清单校正分母。没有修改论文金标。Damn Vulnerable Flask 的 ID 003 从漏洞改为陷阱，因此历史结果只调整 FN/TN。",
        "",
        "## 固定输入",
        "",
        "| 项目 | commit | 官方漏洞 | 官方陷阱 | gold 字节 SHA | 来源 |",
        "|---|---|---:|---:|---|---|",
    ]
    for row in freeze["projects"]:
        lines.append(
            f"| {row['project']} | `{row['commit']}` | {row['vulnerabilities']} | {row['traps']} | `{row['gold_sha256'] or '未随包提供'}` | {row['gold_source']} |"
        )
    lines += [
        "",
        "## 校正后的三种评分口径",
        "",
        "| 口径 | TP | FP | FN | Recall | Precision | F3 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for arm in ("codeql", "scout", "raw_union"):
        row = corrected["aggregate_corrected"][arm]
        lines.append(
            f"| {arm} | {row['tp']} | {row['fp']} | {row['fn']} | {row['recall'] * 100:.2f}% | {row['precision'] * 100:.2f}% | {row['f3'] * 100:.2f} |"
        )
    lines += [
        "",
        "## 窗口状态",
        "",
        "| 项目 | inspected | deferred | uninspected | planned |",
        "|---|---:|---:|---:|---:|",
    ]
    for project, (inspected, planned, deferred) in PROJECT_WINDOWS.items():
        lines.append(
            f"| {project} | {inspected} | {deferred} | {max(0, planned - inspected - deferred)} | {planned} |"
        )
    lines += [
        "",
        "## FN 诊断状态",
        "",
        "逐 FN 诊断已写入校正 JSON。当前压缩包只提供 Damn Vulnerable Flask 的完整 ground-truth 字节，其他四个项目的 file、CWE、位置、最近候选和窗口命中状态暂保留 null，原因标为 gold_bytes_unavailable，不能据此推断窗口漏检或 matcher 漏计。",
        "",
    ]
    for project, rows in corrected["fn_diagnostics"].items():
        lines.append(
            f"- {project}：{len(rows)} 个 FN，字段已保留，当前不可判定项 {sum(row['diagnosis'] == 'gold_bytes_unavailable' for row in rows)}。"
        )
    lines += [
        "",
        "VFAPI 的 13 个延期窗口和 Damn Vulnerable Flask 的 1 个延期窗口已进入续跑范围，但本收据未把它们伪装成已检查。补跑需要可用的模型/数据库运行环境。未知候选继续保留为 unknown，专项证据任务见 evidence-queue.json。",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scores", type=Path, required=True)
    parser.add_argument("--freeze", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--json-output", type=Path, required=True)
    args = parser.parse_args()
    scores = json.loads(args.scores.read_text())
    freeze = json.loads(args.freeze.read_text())
    result = corrected_scores(scores, freeze)
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    save(args.json_output, result)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(report(scores, result, freeze))


if __name__ == "__main__":
    main()
