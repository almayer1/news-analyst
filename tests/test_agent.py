import json
import os
from types import SimpleNamespace

os.environ.setdefault("TAVILY_API_KEY", "test")

import pytest
from fastapi import HTTPException

import agent
from config import settings
from exceptions import IterationLimitReached
from models import Result, SearchResult


def search(query):
    return json.dumps({"tool": "search_web", "args": {"query": query}})


SEARCH = search("topic")
SEARCHES = [search("for"), search("against"), search("evidence")]


def report(*urls):
    return json.dumps({"tool": "write_report", "args": {
        "goal": "topic",
        "perspectives": [{"name": "One side", "summary": "Summary"}],
        "conclusion": "Conclusion",
        "sources": [{"url": url, "title": "Title"} for url in urls],
    }})


@pytest.fixture
def fake(monkeypatch):
    """Replace the LLM with scripted replies (the last one repeats) and the web search with a stub."""
    def setup(replies, search_error=None):
        calls = []

        def chat(model, messages, **kwargs):
            calls.append(messages)
            assert len(calls) <= 100, "agent is looping forever"
            content = replies[min(len(calls), len(replies)) - 1]
            return SimpleNamespace(message=SimpleNamespace(content=content))

        def search(query):
            if search_error:
                raise search_error
            return SearchResult(query=query, results=[Result(url="https://real.com", title="Real", content="text")])

        monkeypatch.setattr(agent.ollama, "chat", chat)
        monkeypatch.setitem(agent.TOOLS, "search_web", search)
        return calls

    return setup


def test_searches_then_writes_report(fake):
    fake([*SEARCHES, report("https://real.com")])
    result = agent.run("topic")
    assert result.conclusion == "Conclusion"
    assert [s.url for s in result.sources] == ["https://real.com"]


def test_long_search_results_are_shortened(monkeypatch):
    import tools

    results = [{"url": "https://real.com", "title": "Real", "content": "x" * 5000}]
    client = SimpleNamespace(search=lambda query, max_results: {"results": results})
    monkeypatch.setattr(tools, "TavilyClient", lambda api_key: client)
    assert len(tools.search_web("topic").results[0].content) == settings.max_result_chars


def test_failed_searches_count_toward_the_cap(fake):
    calls = fake([SEARCH], search_error=RuntimeError("search is down"))
    with pytest.raises(IterationLimitReached, match="search is down"):
        agent.run("topic")
    assert len(calls) == settings.max_iterations


def test_unknown_tool_counts_toward_the_cap(fake):
    calls = fake(['{"tool": "nope", "args": {}}'])
    with pytest.raises(IterationLimitReached):
        agent.run("topic")
    assert len(calls) == settings.max_iterations


def test_llm_is_told_about_the_last_error(fake):
    calls = fake(['{"tool": "write_report", "args": {}}', *SEARCHES, report("https://real.com")])
    agent.run("topic")
    assert "write_report failed" in calls[1][-1]["content"]
    assert "failed" not in calls[2][-1]["content"]


def test_made_up_sources_are_removed(fake):
    fake([*SEARCHES, report("https://made-up.com", "https://real.com")])
    assert [s.url for s in agent.run("topic").sources] == ["https://real.com"]


def test_report_needs_a_search_first(fake):
    fake([report("https://made-up.com")])
    with pytest.raises(IterationLimitReached):
        agent.run("topic")


def test_report_needs_enough_searches(fake):
    calls = fake([search("for"), report("https://real.com"), search("against"), search("evidence"), report("https://real.com")])
    agent.run("topic")
    assert "at least 3 searches" in calls[2][-2]["content"]
    assert len(calls) == 5


def test_repeated_searches_are_rejected(fake):
    calls = fake([SEARCH, SEARCH, *SEARCHES[:2], report("https://real.com")])
    agent.run("topic")
    assert "already ran this search" in calls[2][-2]["content"]


def test_llm_is_asked_for_the_report_when_searches_run_out(fake):
    calls = fake([search(str(n)) for n in range(settings.max_searches)] + [report("https://real.com")])
    agent.run("topic")
    assert "write_report now" in calls[-1][-1]["content"]


@pytest.mark.parametrize("url", ["https://www.real.com", "https://real.com/", "http://real.com"])
def test_small_url_changes_still_match(fake, url):
    fake([*SEARCHES, report(url)])
    assert [s.url for s in agent.run("topic").sources] == ["https://real.com"]


def test_invalid_replies_raise_a_clear_error(fake):
    calls = fake(["not json"])
    with pytest.raises(ValueError, match="LLM returned invalid response"):
        agent.run("topic")
    assert len(calls) == 3


@pytest.mark.parametrize("error, status", [
    (ConnectionError("down"), 503),
    (IterationLimitReached("cap"), 502),
])
def test_api_returns_clear_errors(tmp_path, monkeypatch, error, status):
    monkeypatch.chdir(tmp_path)
    import app
    from models import RequestResearch

    def fail(goal):
        raise error

    monkeypatch.setattr(app, "run", fail)
    with pytest.raises(HTTPException) as caught:
        app.research(RequestResearch(goal="topic"))
    assert caught.value.status_code == status
