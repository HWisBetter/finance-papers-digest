"""月度被引数刷新：重新拉 JF/JFE/RFS 论文的 cited_by_count。

每月1日由 GitHub Actions 自动触发，也可手动跑：
    .venv/Scripts/python.exe refresh_citations.py
"""
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s | %(message)s",
                    datefmt="%H:%M:%S")
logger = logging.getLogger(__name__)

from src.citations import fetch_citation_counts
from src.enrich import _lookup_doi
from src.highlight import annotate_all
from src.renderer import render

REFRESH_SOURCES = {"JF", "JFE", "RFS"}


def refresh(papers: list[dict]) -> int:
    targets = [p for p in papers if p.get("source") in REFRESH_SOURCES]
    candidates = []
    for paper in targets:
        doi = (_lookup_doi(paper) or paper.get("doi") or "").strip().lower()
        doi = doi.removeprefix("https://doi.org/")
        if doi.startswith("10.") and "/" in doi:
            candidates.append((paper, doi))
    if not candidates:
        raise RuntimeError("No usable DOIs for JF/JFE/RFS; check the archive schema")
    counts = fetch_citation_counts([doi for _, doi in candidates])
    if not counts:
        raise RuntimeError("OpenAlex returned no matching citation counts")
    matched = updated = 0
    for paper, doi in candidates:
        if doi in counts:
            matched += 1
            if paper.get("cited_by_count") != counts[doi]:
                paper["cited_by_count"] = counts[doi]
                updated += 1
    logger.info("目标 %d 篇，匹配 %d 篇，更新 %d 篇", len(targets), matched, updated)
    if matched < len(targets):
        logger.warning("未匹配 %d 篇，保留原值", len(targets) - matched)
    return updated


def main() -> None:
    root = Path(__file__).resolve().parent
    path = root / "data" / "papers.json"
    papers = json.loads(path.read_text(encoding="utf-8"))
    if not refresh(papers):
        return
    path.write_text(json.dumps(papers, ensure_ascii=False, indent=2), encoding="utf-8")

    # 重新渲染（活跃榜排名随之更新）
    highlighted = annotate_all(papers)
    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    for paper in highlighted:
        paper["is_new"] = paper.get("first_seen") == today
    render(highlighted, root / "docs")
    logger.info("网站重新渲染完成")


if __name__ == "__main__":
    main()
