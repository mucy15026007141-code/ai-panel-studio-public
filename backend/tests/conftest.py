import pytest

from panel_studio.database import initialize_database
from panel_studio.repository import DiscussionRepository


@pytest.fixture
def engine_db(tmp_path):
    path = tmp_path / "discussion-engine.sqlite3"
    initialize_database(path, seed=False)
    return path


def make_draft(path, topic="校园公共空间如何使用？", count=2):
    guests = [("host", "主持", "主持人", "请比较各方方案。")]
    guests.extend(("expert", f"专家{index}", f"专业{index}", f"关注方案{index}。") for index in range(1, count + 1))
    return DiscussionRepository(path).create(topic, count, guests)
