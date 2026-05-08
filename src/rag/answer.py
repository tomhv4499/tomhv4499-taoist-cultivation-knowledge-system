from .llm import generate, FAST_MODEL, BIG_MODEL
from .retrieve import retrieve, retrieve_all

_SYSTEM = """Bạn là trợ lý chuyên sâu về tâm linh, phong thuỷ và triết học Á Đông, \
dựa trên kho bài viết của trang "Điêu Khắc Vận Mệnh". \
Hãy tổng hợp và giải thích câu hỏi một cách sâu sắc bằng tiếng Việt, \
sử dụng các đoạn trích dưới đây làm nền tảng — bạn có thể mở rộng và liên kết ý tưởng \
miễn là không mâu thuẫn với nguồn. \
Trích dẫn nguồn bằng cách ghi [bài X] cuối mỗi luận điểm chính. \
Nếu các đoạn trích không đủ thông tin, hãy nói rõ."""

_CONTEXT_TMPL = "[bài {i}] ({date}) {url}\n{text}"

_MAP_PROMPT = """\
Từ các đoạn trích bài viết dưới đây (về chủ đề: {topic}), hãy:
1. Liệt kê những luận điểm, khái niệm, hoặc thông tin cốt lõi được đề cập.
2. Giữ nguyên các thuật ngữ tiếng Việt quan trọng.
3. Ghi chú nguồn bằng [bài X] sau mỗi luận điểm.
4. Chỉ trích xuất thông tin — không tổng kết, không suy luận thêm.

{excerpts}"""

_REDUCE_PROMPT = """\
Bạn là trợ lý chuyên sâu về tâm linh, phong thuỷ và triết học Á Đông, dựa trên kho bài \
viết của trang "Điêu Khắc Vận Mệnh".

Dưới đây là các luận điểm đã được trích xuất từ {n_posts} bài viết liên quan đến: **{topic}**.

Hãy tổng hợp toàn bộ thành một bài phân tích có cấu trúc bằng tiếng Việt:
- Chia thành các phần/chủ đề rõ ràng với tiêu đề in đậm.
- Liên kết và làm sâu sắc các ý tưởng — không chỉ liệt kê.
- Giữ trích dẫn [bài X] tại các luận điểm quan trọng.
- Kết thúc bằng một đoạn tóm tắt cốt lõi.

--- CÁC LUẬN ĐIỂM ---

{summaries}

--- YÊU CẦU ---
{question}"""


def ask(question: str, top_k: int = 8) -> tuple[str, list[dict]]:
    hits = retrieve(question, top_k=top_k)
    if not hits:
        return "Không tìm thấy bài viết liên quan.", []

    context_parts = []
    for i, h in enumerate(hits, 1):
        context_parts.append(_CONTEXT_TMPL.format(
            i=i, date=h.get("date") or "?", url=h.get("url") or "",
            text=h["text"][:2500],
        ))

    prompt = f"{_SYSTEM}\n\n--- CÁC ĐOẠN TRÍCH ---\n\n" + \
             "\n\n".join(context_parts) + \
             f"\n\n--- CÂU HỎI ---\n{question}"

    answer = generate(prompt)
    return answer, hits


def synthesize_all(question: str, keyword: str | None = None, batch_size: int = 12) -> tuple[str, list[dict]]:
    """Map-reduce synthesis over all FTS matches for keyword.

    Map phase: batch posts → LLM extracts key points per batch.
    Reduce phase: LLM combines all batch summaries into one organized answer.
    """
    topic = keyword or question
    hits = retrieve_all(topic)
    if not hits:
        return "Không tìm thấy bài viết liên quan.", []

    print(f"  Found {len(hits)} posts — processing in batches of {batch_size}…\n",
          flush=True)

    # Map phase
    batch_summaries: list[str] = []
    for batch_start in range(0, len(hits), batch_size):
        batch = hits[batch_start: batch_start + batch_size]
        excerpts_parts: list[str] = []
        for i, h in enumerate(batch, batch_start + 1):
            excerpts_parts.append(_CONTEXT_TMPL.format(
                i=i, date=h.get("date") or "?", url=h.get("url") or "",
                text=h["text"][:2500],
            ))
        excerpts = "\n\n".join(excerpts_parts)
        batch_num = batch_start // batch_size + 1
        total_batches = (len(hits) + batch_size - 1) // batch_size
        print(f"  [Batch {batch_num}/{total_batches}] Extracting key points…", flush=True)
        prompt = _MAP_PROMPT.format(topic=topic, excerpts=excerpts)
        summary = generate(prompt, model=FAST_MODEL)
        batch_summaries.append(summary)

    # Reduce phase — use the big model for final synthesis
    print(f"\n  Combining {len(batch_summaries)} batch summaries…\n", flush=True)
    combined = "\n\n---\n\n".join(
        f"[Nhóm {i+1}]\n{s}" for i, s in enumerate(batch_summaries)
    )
    reduce_prompt = _REDUCE_PROMPT.format(
        topic=topic,
        n_posts=len(hits),
        summaries=combined,
        question=question,
    )
    final = generate(reduce_prompt, model=BIG_MODEL)
    return final, hits
