"""Build refs.bib from the arXiv API so every entry's title/authors/year come from the source record.

Venue fields are added only where the arXiv record's own comment states acceptance (VENUES below),
and each such claim is listed in research/paper/CITATIONS.md for manual re-checking.
"""
import re
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

KEYS = {
    "2305.05176": "chen2023frugalgpt", "2406.18665": "ong2024routellm", "2404.14618": "ding2024hybrid",
    "2310.12963": "aggarwal2023automix", "2403.12031": "hu2024routerbench", "2309.15789": "shnitzer2023routing",
    "2404.10136": "gupta2024cascades", "2310.03094": "yue2023mot", "2410.10347": "dekoninck2024unified",
    "2406.10118": "lovenia2024seacrowd", "2412.03304": "singh2024globalmmlu", "2210.03057": "shi2022mgsm",
    "2308.16884": "bandarkar2024belebele", "2503.10497": "xuan2025mmluprox", "2407.03211": "marchisio2024quant",
    "2601.07206": "li2026llmrouterbench", "2503.10657": "huang2025routereval", "2502.14301": "susanto2025seahelm",
    "2308.06077": "sakota2023forc", "2406.09334": "anugraha2024proxylm", "2610.23249": "hossen2026whopays",
    "2609.23085": "siddiqui2026joules", "2604.16937": "wu2026nofits", "2505.09388": "qwen2025qwen3",
    "2510.00202": "lu2025routerarena", "2610.07354": "pishehvar2026escalation", "2402.05672": "wang2024me5",
}
# Only acceptances stated in the arXiv record comment (verified 2026-11-27/28).
VENUES = {
    "2310.12963": "Advances in Neural Information Processing Systems (NeurIPS)",
    "2310.03094": "International Conference on Learning Representations (ICLR)",
    "2404.14618": "International Conference on Learning Representations (ICLR)",
    "2406.10118": "Proceedings of the 2024 Conference on Empirical Methods in Natural Language Processing (EMNLP)",
    "2308.16884": "Proceedings of the 62nd Annual Meeting of the Association for Computational Linguistics (ACL)",
    "2407.03211": "Findings of the Association for Computational Linguistics: EMNLP 2024",
    "2604.16937": "Findings of the Association for Computational Linguistics: ACL 2026",
}
NS = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}


def main():
    url = "https://export.arxiv.org/api/query?max_results=50&id_list=" + ",".join(KEYS)
    root = ET.fromstring(urllib.request.urlopen(url, timeout=60).read())
    entries, notes = [], []
    for e in root.findall("a:entry", NS):
        aid = re.sub(r"v\d+$", "", e.find("a:id", NS).text.split("/abs/")[-1])
        title = " ".join(e.find("a:title", NS).text.split())
        authors = " and ".join(a.find("a:name", NS).text.strip() for a in e.findall("a:author", NS))
        authors = authors.replace("Š", r"{\v{S}}")
        year = e.find("a:published", NS).text[:4]
        comment = e.find("x:comment", NS)
        fields = {"title": "{" + title + "}", "author": authors, "year": year,
                  "eprint": aid, "archiveprefix": "arXiv", "url": f"https://arxiv.org/abs/{aid}"}
        if aid in VENUES:
            kind = "inproceedings"
            fields["booktitle"] = VENUES[aid]
            notes.append(f"- `{KEYS[aid]}` ({aid}): venue from arXiv comment: "
                         f"\"{' '.join((comment.text if comment is not None else '').split())}\"")
        else:
            kind = "misc"
            fields["howpublished"] = f"arXiv preprint arXiv:{aid}"
        body = ",\n".join(f"  {k} = {{{v}}}" if k != "title" else f"  {k} = {v}" for k, v in fields.items())
        entries.append(f"@{kind}{{{KEYS[aid]},\n{body}\n}}")
    missing = set(KEYS) - {re.sub(r"v\d+$", "", e.find('a:id', NS).text.split('/abs/')[-1]) for e in root.findall('a:entry', NS)}
    assert not missing, f"not returned by arXiv: {missing}"
    paper = Path(__file__).resolve().parents[1] / "paper"
    paper.mkdir(exist_ok=True)
    (paper / "refs.bib").write_text("\n\n".join(entries) + "\n", encoding="utf-8")
    (paper / "CITATIONS.md").write_text(
        "# Citation verification\n\nEvery entry in refs.bib is generated from the arXiv API record "
        "(title, full author list, year). Venues are added only where the arXiv comment states acceptance:\n\n"
        + "\n".join(notes) + "\n", encoding="utf-8")
    print(len(entries), "entries")


if __name__ == "__main__":
    main()
