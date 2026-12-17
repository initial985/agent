from backend.rag.loaders import load_library, load_upload


def test_load_upload_markdown():
    docs = load_upload("a.md", "# 标题\n\n正文内容".encode("utf-8"))
    assert docs and docs[0]["title"] == "a"
    assert "正文内容" in docs[0]["content"]


def test_load_upload_empty():
    assert load_upload("a.txt", b"   ") == []


def test_upload_id_stable():
    first = load_upload("a.txt", b"hello world")[0]["id"]
    second = load_upload("a.txt", b"hello world")[0]["id"]
    assert first == second


def test_load_library():
    docs = load_library("backend/data/rag_knowledge.json")
    assert len(docs) > 0
    assert all(d.get("content") for d in docs)