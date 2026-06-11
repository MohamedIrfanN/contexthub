import pytest

from contexthub.schema import Message
from contexthub.store import EMBED_DIM, Store


def msg(id_, content, role="user", project="/tmp/repo", provider="claude-code"):
    return Message(id=id_, provider=provider, session_id="s1", project_path=project,
                   role=role, content=content, timestamp="2026-06-10T12:00:00Z")


def vec(direction: int) -> list[float]:
    v = [0.0] * EMBED_DIM
    v[direction] = 1.0
    return v


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "test.db")
    if not s.vec_enabled:
        pytest.skip("sqlite-vec unavailable")
    return s


def test_unembedded_filters_roles_and_short_content(store):
    store.insert_messages([
        msg("m1", "a long enough user message to embed for sure"),
        msg("m2", "short"),
        msg("m3", "a long enough tool output that should be skipped!", role="tool"),
    ])
    pending = store.unembedded()
    assert [c for _, c in pending] == ["a long enough user message to embed for sure"]


def test_vectors_roundtrip_and_pending_shrinks(store):
    store.insert_messages([msg("m1", "x" * 50), msg("m2", "y" * 50)])
    pending = store.unembedded()
    store.insert_vectors([(rowid, vec(0)) for rowid, _ in pending[:1]])
    assert len(store.unembedded()) == 1


def test_semantic_search_orders_by_distance(store):
    store.insert_messages([
        msg("m1", "about authentication and tokens" + " " * 20),
        msg("m2", "about cooking pasta recipes" + " " * 20, provider="codex"),
    ])
    rowids = dict((c[:10], r) for r, c in store.unembedded())
    store.insert_vectors([(rowids["about auth"], vec(0)), (rowids["about cook"], vec(1))])

    near_auth = vec(0)
    near_auth[1] = 0.1
    results = store.semantic_search(near_auth, limit=2)
    assert [m.id for m in results] == ["m1", "m2"]
    assert [m.id for m in store.semantic_search(near_auth, provider="codex", limit=2)] == ["m2"]
