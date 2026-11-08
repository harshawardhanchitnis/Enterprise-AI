import pytest

from eai.models import Passage
from eai.retrieval.fusion import rrf
from eai.retrieval.rewrite import QueryRewriter
from eai.retrieval.tokenize import tokenize
from eai.runtime import build_runtime


def test_tokenize_splits_identifiers_and_keeps_whole():
    toks = tokenize("findByLastNameStartingWith owner_id")
    assert "findbylastnamestartingwith" in toks
    assert {"last", "name", "start" + "ing", "owner"} <= set(toks)
    assert "with" not in toks  # stopword


def test_rrf_rewards_agreement():
    fused = rrf([["a", "b", "c"], ["b", "a", "d"]], k=60)
    assert [pid for pid, _ in fused][:2] in (["a", "b"], ["b", "a"])
    assert fused[-1][0] in ("c", "d")
    assert rrf([["x"], []]) == [("x", 1 / 61)]


def test_query_rewriter_adds_identifiers():
    p = Passage(id="x", source="s", path="a.java", layer="code", language="java", kind="method",
                symbol="com.acme.CustomerRepository.findByFullNameStartingWith", start_line=1, end_line=2, text="")
    rw = QueryRewriter([p]).rewrite("which customer repository method finds by full name starting text")
    assert "CustomerRepository" in rw.added
    assert "findByFullNameStartingWith" in rw.added


def test_hybrid_search_finds_code_data_and_docs(indexed):
    settings, _ = indexed
    rt = build_runtime(settings, reranker=None, llm=None)
    try:
        code = rt.retriever.search("Java getter getPhone on the Customer entity", top_k=5, mode="hybrid")
        assert any(h.passage.symbol == "com.acme.shop.Customer.getPhone" for h in code.hits)
        data = rt.retriever.search("view with customer phone numbers", top_k=5, mode="hybrid")
        assert any(h.passage.symbol == "reporting.v_customer_phones" for h in data.hits)
        doc = rt.retriever.search("what is an order", top_k=5, mode="hybrid")
        assert any(h.passage.layer == "doc" for h in doc.hits)
        ids = [h.passage.id for h in code.hits]
        assert len(ids) == len(set(ids))
        # distinct passages from one file all survive (no object-name de-duplication)
        same_file = [h for h in rt.retriever.search("getPhone setPhone addOrder", top_k=10, mode="bm25").hits
                     if h.passage.path.endswith("Customer.java")]
        assert len({h.passage.id for h in same_file}) >= 3
    finally:
        rt.close()


def test_every_mode_runs(indexed):
    settings, _ = indexed
    rt = build_runtime(settings, reranker=None, llm=None)
    try:
        for mode in ("bm25", "vector", "hybrid", "hybrid_rerank"):
            res = rt.retriever.search("orders total", top_k=3, mode=mode)
            assert res.hits, mode
        assert rt.retriever.search("orders", mode="hybrid_rerank").mode == "hybrid"  # no reranker configured
    finally:
        rt.close()


def test_search_scoped_to_sources(indexed):
    settings, _ = indexed
    rt = build_runtime(settings, reranker=None, llm=None)
    try:
        for mode in ("bm25", "vector", "hybrid"):
            res = rt.retriever.search("customer phone numbers", top_k=5, mode=mode, sources={"docs", "analytics"})
            assert res.hits and {h.passage.source for h in res.hits} <= {"docs", "analytics"}, mode
            assert res.sources == ["analytics", "docs"]
        # identifiers from other sources are not added to a scoped query
        everywhere = rt.retriever.rewriter.rewrite("customer repository")
        assert "CustomerRepository" in everywhere.added
        assert "CustomerRepository" not in rt.retriever.rewriter.rewrite("customer repository", {"docs"}).added
    finally:
        rt.close()


def test_systems_group_sources(indexed):
    settings, _ = indexed
    assert settings.systems()["shop"] == ["shop"]  # no system given: a source is its own system
    assert settings.sources_for(["shop", "docs"]) == {"shop", "docs"}
    assert settings.sources_for(None) is None
    with pytest.raises(KeyError):
        settings.sources_for(["nope"])
