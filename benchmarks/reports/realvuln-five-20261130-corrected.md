# RealVuln 五项目复测与论文 3.1 金标对比

本报告保留 2026-11-27 的五项目 CodeQL、Scout 和原始并集结果，并按官方 RealVuln 3.1 发布清单校正分母。没有修改论文金标。Damn Vulnerable Flask 的 ID 003 从漏洞改为陷阱，因此历史结果只调整 FN/TN。

## 固定输入

| 项目 | commit | 官方漏洞 | 官方陷阱 | gold 字节 SHA | 来源 |
|---|---|---:|---:|---|---|
| realvuln-intentionally-vulnerable-python-application | `3804a18ae666b296675f9a60bc617e527beae520` | 7 | 2 | `未随包提供` | release-manifest-only |
| realvuln-insecure-web | `5d1b791bb6c2d1397843f29ee6a0d5c9386dd667` | 9 | 2 | `未随包提供` | release-manifest-only |
| realvuln-dsvw | `7d40f4b7939c901610ed9b85724552d60e7d63fa` | 27 | 4 | `未随包提供` | release-manifest-only |
| realvuln-vfapi | `f36f177e1a32aa49272f4eb52f8be0af3e8f6bc3` | 9 | 2 | `未随包提供` | release-manifest-only |
| realvuln-damn-vulnerable-flask-application | `55f63201c85190e760a8fa34a580a9bf918dbf36` | 14 | 5 | `c084f59ceb6de8173d30515ebb64a0d6a3364072e14c5495c9ed985d2e3c36d2` | realvuln-3.1-archive |

## 校正后的三种评分口径

| 口径 | TP | FP | FN | Recall | Precision | F3 |
|---|---:|---:|---:|---:|---:|---:|
| codeql | 21 | 41 | 45 | 31.82% | 33.87% | 32.01 |
| scout | 34 | 13 | 32 | 51.52% | 72.34% | 53.04 |
| raw_union | 39 | 70 | 27 | 59.09% | 35.78% | 55.48 |

## 窗口状态

| 项目 | inspected | deferred | uninspected | planned |
|---|---:|---:|---:|---:|
| realvuln-intentionally-vulnerable-python-application | 1 | 0 | 0 | 1 |
| realvuln-insecure-web | 3 | 0 | 0 | 3 |
| realvuln-dsvw | 5 | 0 | 0 | 5 |
| realvuln-vfapi | 8 | 13 | 0 | 21 |
| realvuln-damn-vulnerable-flask-application | 10 | 1 | 0 | 11 |

## FN 诊断状态

逐 FN 诊断已写入校正 JSON。当前压缩包只提供 Damn Vulnerable Flask 的完整 ground-truth 字节，其他四个项目的 file、CWE、位置、最近候选和窗口命中状态暂保留 null，原因标为 gold_bytes_unavailable，不能据此推断窗口漏检或 matcher 漏计。

- realvuln-intentionally-vulnerable-python-application：2 个 FN，字段已保留，当前不可判定项 2。
- realvuln-insecure-web：3 个 FN，字段已保留，当前不可判定项 3。
- realvuln-dsvw：12 个 FN，字段已保留，当前不可判定项 12。
- realvuln-vfapi：1 个 FN，字段已保留，当前不可判定项 1。
- realvuln-damn-vulnerable-flask-application：10 个 FN，字段已保留，当前不可判定项 10。

VFAPI 的 13 个延期窗口和 Damn Vulnerable Flask 的 1 个延期窗口已进入续跑范围，但本收据未把它们伪装成已检查。补跑需要可用的模型/数据库运行环境。未知候选继续保留为 unknown，专项证据任务见 evidence-queue.json。
