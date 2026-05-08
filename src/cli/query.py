"""RAG query CLI.

Usage:
    python -m src.cli.query "câu hỏi của bạn"
    python -m src.cli.query "câu hỏi" --retrieve-only   # skip LLM, show top hits
    python -m src.cli.query "câu hỏi" --top-k 5
    python -m src.cli.query "huyền quan" --comprehensive --keyword "huyền quan"
"""
import argparse
import sys

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("question", help="Question in Vietnamese")
    ap.add_argument("--top-k", type=int, default=8)
    ap.add_argument("--retrieve-only", action="store_true",
                    help="Print retrieved chunks without calling the LLM")
    ap.add_argument("--comprehensive", action="store_true",
                    help="Retrieve ALL FTS matches and synthesize via map-reduce")
    ap.add_argument("--keyword",
                    help="Keyword for --comprehensive FTS search (defaults to question)")
    args = ap.parse_args()

    if args.comprehensive:
        from src.rag.answer import synthesize_all
        keyword = args.keyword or args.question
        print(f"\nComprehensive synthesis for: {keyword!r}\n")
        answer, hits = synthesize_all(args.question, keyword=keyword)
        print("\n\n--- TỔNG HỢP ---\n")
        print(answer)
        print(f"\n--- {len(hits)} nguồn ---")
        for i, h in enumerate(hits, 1):
            print(f"  [{i}] {h.get('date','?')}  {h.get('url','')}")
        return

    from src.rag.retrieve import retrieve

    print(f"\nSearching for: {args.question!r}\n")
    hits = retrieve(args.question, top_k=args.top_k)

    if not hits:
        print("No relevant posts found.")
        return

    if args.retrieve_only:
        for i, h in enumerate(hits, 1):
            print(f"[{i}] score={h['rerank_score']:.3f}  date={h.get('date','?')}  {h.get('url','')}")
            print(f"    {h['text'][:200]!r}")
            print()
        return

    from src.rag.answer import ask
    print("Generating answer …\n")
    answer, _ = ask(args.question, top_k=args.top_k)
    print(answer)
    print("\n--- Sources ---")
    for i, h in enumerate(hits, 1):
        print(f"  [{i}] {h.get('date','?')}  {h.get('url','')}")


if __name__ == "__main__":
    main()
