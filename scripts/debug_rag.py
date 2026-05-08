"""Debug script: trace RAG pipeline to find the source of duplicated LLM output.

Checks:
  1. Retrieved chunks — pairwise text overlap (Jaccard on trigrams)
  2. Exact prompt sent to LLM
  3. LLM raw output with repeated-sentence detection

Usage:
    python scripts/debug_rag.py "your question"
    python scripts/debug_rag.py "your question" --comprehensive --keyword "keyword"
    python scripts/debug_rag.py "your question" --retrieve-only
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SEP = "─" * 72


def trigrams(text: str) -> set[str]:
    words = re.findall(r"\w+", text.lower())
    return {" ".join(words[i:i+3]) for i in range(len(words) - 2)}


def jaccard(a: str, b: str) -> float:
    ta, tb = trigrams(a), trigrams(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def check_chunk_overlap(hits: list[dict]) -> None:
    print(f"\n{SEP}")
    print(f"STEP 1: Retrieved chunks ({len(hits)} total)")
    print(SEP)
    for i, h in enumerate(hits, 1):
        score = h.get("rerank_score", h.get("score", 0))
        print(f"  [{i}] score={score:.3f}  date={h.get('date','?')}")
        print(f"       url={h.get('url','')}")
        print(f"       text={h['text'][:120]!r}")
        print()

    print("Pairwise Jaccard similarity (trigrams) — flag if >0.40:")
    found_high = False
    for i in range(len(hits)):
        for j in range(i + 1, len(hits)):
            j_score = jaccard(hits[i]["text"], hits[j]["text"])
            if j_score > 0.25:
                found_high = True
                flag = "  *** HIGH ***" if j_score > 0.40 else ""
                print(f"  [{i+1}] vs [{j+1}]: {j_score:.3f}{flag}")
    if not found_high:
        print("  All pairs < 0.25 — chunks are distinct at retrieval level.")


def check_prompt(prompt: str) -> None:
    print(f"\n{SEP}")
    print("STEP 2: Exact prompt sent to LLM")
    print(SEP)
    print(f"  Total chars: {len(prompt)}")
    print(f"  Total tokens (est.): ~{len(prompt)//4}")
    print()
    print(prompt)


def check_output(output: str) -> None:
    print(f"\n{SEP}")
    print("STEP 3: LLM output — repeated sentence detection")
    print(SEP)
    sentences = [s.strip() for s in re.split(r"[.!?\n]+", output) if len(s.strip()) > 30]
    seen: dict[str, int] = {}
    duplicates: list[tuple[int, int, str]] = []
    for idx, s in enumerate(sentences):
        key = re.sub(r"\s+", " ", s.lower())
        if key in seen:
            duplicates.append((seen[key] + 1, idx + 1, s))
        else:
            seen[key] = idx

    if duplicates:
        print(f"  *** FOUND {len(duplicates)} exact repeated sentences ***")
        for first, second, s in duplicates:
            print(f"  First at sentence #{first}, repeated at #{second}:")
            print(f"    {s!r}")
            print()
    else:
        print("  No exact sentence repetitions found.")

    # Check for repeated paragraphs (blocks separated by blank lines)
    paragraphs = [p.strip() for p in output.split("\n\n") if len(p.strip()) > 80]
    para_seen: dict[str, int] = {}
    para_dups: list[tuple[int, int, str]] = []
    for idx, p in enumerate(paragraphs):
        key = re.sub(r"\s+", " ", p.lower()[:100])
        if key in para_seen:
            para_dups.append((para_seen[key] + 1, idx + 1, p[:120]))
        else:
            para_seen[key] = idx

    if para_dups:
        print(f"\n  *** FOUND {len(para_dups)} repeated paragraphs ***")
        for first, second, p in para_dups:
            print(f"  First at para #{first}, repeated at #{second}:")
            print(f"    {p!r}")
            print()

    # Check for high-overlap paragraphs
    print("\n  Pairwise paragraph Jaccard (>0.45 flagged):")
    high_para = False
    for i in range(len(paragraphs)):
        for j in range(i + 1, len(paragraphs)):
            js = jaccard(paragraphs[i], paragraphs[j])
            if js > 0.35:
                high_para = True
                flag = "  *** HIGH ***" if js > 0.45 else ""
                print(f"    Para [{i+1}] vs [{j+1}]: {js:.3f}{flag}")
                if js > 0.45:
                    print(f"      [{i+1}]: {paragraphs[i][:80]!r}")
                    print(f"      [{j+1}]: {paragraphs[j][:80]!r}")
    if not high_para:
        print("    All paragraphs distinct (< 0.35).")

    print(f"\n  Full output ({len(output)} chars):\n")
    print(output)


def patch_generate(captured: dict) -> None:
    """Monkey-patch llm.generate to capture the prompt before sending."""
    import src.rag.llm as llm_mod
    original = llm_mod.generate

    def patched(prompt: str, **kwargs):
        if "prompts" not in captured:
            captured["prompts"] = []
        captured["prompts"].append(prompt)
        result = original(prompt, **kwargs)
        if "outputs" not in captured:
            captured["outputs"] = []
        captured["outputs"].append(result)
        return result

    llm_mod.generate = patched


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--top-k", type=int, default=8)
    ap.add_argument("--retrieve-only", action="store_true")
    ap.add_argument("--comprehensive", action="store_true")
    ap.add_argument("--keyword", default=None)
    args = ap.parse_args()

    captured: dict = {}
    patch_generate(captured)

    if args.comprehensive:
        from src.rag.answer import synthesize_all
        from src.rag.retrieve import retrieve_all
        keyword = args.keyword or args.question
        hits = retrieve_all(keyword)
        check_chunk_overlap(hits[:20])  # show first 20 for map-reduce
        if args.retrieve_only:
            return
        print(f"\n{SEP}")
        print(f"Running synthesize_all ({len(hits)} posts, batches of 12)…")
        print(SEP)
        answer, _ = synthesize_all(args.question, keyword=keyword)
        if captured.get("prompts"):
            # Show first map prompt and the reduce prompt
            print(f"\n{SEP}")
            print(f"STEP 2a: First MAP prompt (of {len(captured['prompts'])-1} map calls)")
            print(SEP)
            p = captured["prompts"][0]
            print(f"  chars={len(p)}, est tokens={len(p)//4}")
            print(p)
            print(f"\n{SEP}")
            print("STEP 2b: REDUCE prompt")
            print(SEP)
            rp = captured["prompts"][-1]
            print(f"  chars={len(rp)}, est tokens={len(rp)//4}")
            print(rp)
        if captured.get("outputs"):
            check_output(answer)
            # Also check individual map outputs for inter-batch duplication
            map_outputs = captured["outputs"][:-1]
            if len(map_outputs) > 1:
                print(f"\n{SEP}")
                print(f"STEP 3b: Inter-batch map output overlap ({len(map_outputs)} batches)")
                print(SEP)
                for i in range(len(map_outputs)):
                    for j in range(i + 1, len(map_outputs)):
                        js = jaccard(map_outputs[i], map_outputs[j])
                        if js > 0.20:
                            print(f"  Batch [{i+1}] vs [{j+1}]: Jaccard={js:.3f}  *** OVERLAP ***")
                            print(f"    [{i+1}]: {map_outputs[i][:120]!r}")
                            print(f"    [{j+1}]: {map_outputs[j][:120]!r}")
                print("  (Only pairs >0.20 shown)")
    else:
        from src.rag.retrieve import retrieve
        hits = retrieve(args.question, top_k=args.top_k)
        if not hits:
            print("No hits found.")
            return
        check_chunk_overlap(hits)
        if args.retrieve_only:
            return
        from src.rag.answer import ask
        print(f"\n{SEP}")
        print("Running ask()…")
        print(SEP)
        answer, _ = ask(args.question, top_k=args.top_k)
        if captured.get("prompts"):
            check_prompt(captured["prompts"][0])
        check_output(answer)


if __name__ == "__main__":
    main()
