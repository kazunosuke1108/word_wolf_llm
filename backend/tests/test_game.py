from __future__ import annotations

import asyncio
import random
from typing import Any

from app.game import (
    ask_validated_action,
    compute_result,
    current_player,
    new_game_state,
    serialize_state,
    start_game,
    step_game,
    validate_discussion_response,
    validate_voting_response,
)
from app.llm import GeminiQuotaError


class FallbackOnlyLLM:
    model = "test"

    def configured(self) -> bool:
        return False

    async def generate_json(self, prompt: str) -> Any:
        raise AssertionError("fallback client should not be called")

    async def check_key(self) -> dict[str, Any]:
        return {}


class QuotaLLM:
    model = "gemini-test"

    def configured(self) -> bool:
        return True

    async def generate_json(self, prompt: str) -> Any:
        raise GeminiQuotaError("quota exceeded")

    async def check_key(self) -> dict[str, Any]:
        return {}


def test_start_hides_secret_assignments_from_public_state() -> None:
    random.seed(1)
    state = start_game(new_game_state(player_count=4, max_rounds=10))

    public_state = serialize_state({"id": "game-1", "created_at": None, "updated_at": None, **state})

    assert public_state["phase"] == "discussion"
    assert public_state["topic_pair"] is None
    assert public_state["wolf_player"] is None
    assert public_state["assignments_public"] is None


def test_discussion_steps_move_to_voting_after_round() -> None:
    random.seed(2)
    state = start_game(new_game_state(player_count=3, max_rounds=1))
    state = {"id": "game-1", "created_at": None, "updated_at": None, **state}
    llm = FallbackOnlyLLM()

    assert current_player(state) == "PlayerA"
    for _ in range(3):
        state = asyncio.run(step_game(state, llm))

    assert state["phase"] == "voting"
    assert state["discussion_turns_taken"] == 3
    assert [item["type"] for item in state["public_log"]].count("utterance") == 3


def test_result_tie_is_resolved_by_player_order() -> None:
    state = start_game(new_game_state(player_count=4, max_rounds=1))
    state = {"id": "game-1", "created_at": None, "updated_at": None, **state}
    state["phase"] = "result"
    state["wolf_player"] = "PlayerC"
    state["votes"] = {
        "PlayerA": "PlayerB",
        "PlayerB": "PlayerA",
        "PlayerC": "PlayerA",
        "PlayerD": "PlayerB",
    }

    compute_result(state)

    assert state["result"]["tied_players"] == ["PlayerA", "PlayerB"]
    assert state["result"]["eliminated_player"] == "PlayerA"
    assert state["result"]["winner"] == "wolf"


def test_response_validation_rejects_wrong_keys_and_self_vote() -> None:
    ok, reason = validate_discussion_response(
        {"private_note": "x", "utterance": "それは便利です。", "vote_target": "PlayerB"},
        "犬",
    )
    assert not ok
    assert "invalid keys" in str(reason)

    ok, reason = validate_voting_response(
        {"private_note": "x", "vote_target": "PlayerA"},
        "PlayerA",
        ["PlayerA", "PlayerB"],
    )
    assert not ok
    assert reason == "self voting is not allowed"


def test_quota_error_falls_back_without_retry_loop() -> None:
    state = start_game(new_game_state(player_count=4, max_rounds=1))
    state = {"id": "game-1", "created_at": None, "updated_at": None, **state}

    action = asyncio.run(ask_validated_action(state, "PlayerA", "discussion", QuotaLLM()))

    assert action["used_fallback"] is True
    assert action["retry_count"] == 1
    assert action["payload"]["utterance"] == "私は普段の使い方で考えるタイプかな。"
