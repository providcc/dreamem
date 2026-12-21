"""Offline, synthetic decision-support checks. Run with PYTHONPATH=src."""

import inspect
import json
import os
from collections import Counter
from datetime import UTC, datetime
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from dreamem.dream import dream
from dreamem.hook import brief
from dreamem.store import Store

# Each row exercises an exact lookup, a paraphrase, a conflicting value,
# an unseen query, and a correction made by a subsequent session.
CASES = [
    ("导出格式", "CSV", "XLSX", "输出 文件类型", "蓝牙"),
    ("回复长度", "简短", "详细", "回答 简洁", "天气"),
    ("检索方式", "全文", "向量", "搜索 方式", "地铁"),
    ("核验环境", "实机", "模拟器", "验证 环境", "收件人"),
    ("图纸版本", "V2", "V3", "查找图纸的版本", "酒店"),
    ("日志目录", "logs", "tmp", "日志的目录", "保修期"),
    ("测试框架", "pytest", "unittest", "项目测试用什么框架", "时差"),
    ("设备接口", "USB", "UART", "设备使用何种接口", "餐厅"),
    ("同步策略", "本地", "云端", "文件同步的策略", "节气"),
    ("发布渠道", "预览", "稳定", "在哪个渠道发布", "税率"),
    ("音频采样率", "48kHz", "44kHz", "音频文件的采样率", "运费"),
    ("构建工具", "CMake", "Meson", "用于构建的工具", "报销"),
]


def _measure():
    now = datetime(2026, 12, 21, tzinfo=UTC)

    def session():
        return Store(today=now.date())

    def write(i, content, **kw):
        return session().save(
            f"workflow_case{i}.md", "workflow", "偏好", content, basis="user", **kw
        )

    names = []
    originals = []
    for i, (key, first, _, _, _) in enumerate(CASES):
        saved = write(i, f"默认{key}为 {first}。")
        originals.append(saved)
        names.append(saved["filename"])
    current = "mode" in inspect.signature(Store.search).parameters
    timings = []
    sizes = []
    passes = Counter()

    def lookup(query, expand=False):
        start = perf_counter()
        hits = session().search(
            query, limit=3, **({"mode": "related"} if current and expand else {})
        )
        timings.append((perf_counter() - start) * 1000)
        sizes.append(len(json.dumps(hits, ensure_ascii=False).encode()))
        return hits

    for i, (key, first, _, query, absent) in enumerate(CASES):
        direct = lookup(key)
        passes["exact_top1"] += bool(
            direct
            and direct[0]["filename"] == names[i]
            and first in direct[0]["snippet"]
        )
        hits = lookup(query, True)
        passes["paraphrase_top3"] += any(h["filename"] == names[i] for h in hits)
        passes["absent_empty"] += not lookup(absent, True)
    for i, (key, first, second, _, _) in enumerate(CASES):
        other = write(i, f"默认{key}为 {second}。")
        best = lookup(key)[0]
        texts = [
            best["snippet"],
            *(h["snippet"] for h in best.get("related_entries", [])),
        ]
        passes["both_values_and_warning"] += bool(
            best.get("review_required")
            and all(any(value in t for t in texts) for value in (first, second))
        )
        session().delete(
            names[i], other["entry_id"], expected_revision=other["revision"]
        )
        old = originals[i]
        write(
            i,
            f"默认{key}为 {second}。",
            entry_id=old["entry_id"],
            expected_revision=old["revision"],
        )
        result = lookup(key)[0]
        passes["corrected"] += (
            result["entry_id"] == old["entry_id"]
            and second in result["snippet"]
            and not result.get("review_required")
        )
    st = session()
    st.save("feedback_main.md", "feedback", "语言", "默认用中文回复。", basis="user")
    for utterance in ("Always reply in English", "仅这次查看"):
        (st.root / ".inbox/input.md").write_text(utterance)
        dream(force=True, now=now)
    return {
        "checks_per_group": len(CASES),
        "passed": dict(passes),
        "dispute_after_another_batch": bool(lookup("中文")[0].get("review_required")),
        "median_search_ms": round(median(timings), 2),
        "mean_result_bytes": round(sum(sizes) / len(sizes)),
        "context_bytes": len(brief(st.root).encode()),
    }


def measure():
    from unittest.mock import patch

    with (
        TemporaryDirectory() as home,
        patch.dict(
            os.environ,
            HOME=home,
            USER_MEM_DIR=home + "/memory",
            CODEX_HOME=home + "/.codex",
        ),
    ):
        return _measure()


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
