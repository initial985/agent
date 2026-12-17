from backend.rag.chunking import split_documents
from backend.rag.config import get_settings


def test_split_empty_and_invalid():
    assert split_documents([]) == []
    assert split_documents([{"id": "", "content": "x"}]) == []
    assert split_documents([{"id": "a", "content": "   "}]) == []


def test_split_metadata_and_unique_ids():
    docs = [
        {
            "id": "d1",
            "title": "标题",
            "category": "沟通",
            "tags": ["情绪"],
            "content": "第一段内容。\n\n第二段内容。",
            "source": "s1",
        }
    ]
    chunks = split_documents(docs)
    assert chunks
    assert all(c["doc_id"] == "d1" and c["title"] == "标题" for c in chunks)
    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))
    assert len({c["id"] for c in chunks}) == len(chunks)


def test_split_long_text_multiple_chunks():
    content = "这是一个测试句子。" * 400
    chunks = split_documents([{"id": "d2", "content": content}])
    assert len(chunks) > 1
    limit = get_settings().chunk_size + 5
    assert all(len(c["text"]) <= limit for c in chunks)