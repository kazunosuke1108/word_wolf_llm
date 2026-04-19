from __future__ import annotations

import json
import random
import re
from typing import Any, Literal

import httpx

from .llm import GeminiQuotaError, LLMClient
from .store import utc_now
from .topics import TOPIC_PAIRS, TopicPair

Phase = Literal["waiting", "discussion", "voting", "result", "finished"]

MAX_RETRIES = 3
MAX_UTTERANCE_CHARS = 140
MAX_PRIVATE_NOTE_CHARS = 160


class GameRuleError(ValueError):
    pass


def player_names(player_count: int) -> list[str]:
    if player_count < 3:
        raise GameRuleError("player_count must be at least 3")
    if player_count > 8:
        raise GameRuleError("player_count must be at most 8")
    return [f"Player{chr(ord('A') + index)}" for index in range(player_count)]


def new_game_state(player_count: int = 4, max_rounds: int = 10) -> dict[str, Any]:
    players = player_names(player_count)
    return {
        "phase": "waiting",
        "players": players,
        "max_rounds": max_rounds,
        "discussion_turns_taken": 0,
        "voting_turns_taken": 0,
        "votes": {},
        "topic_pair": None,
        "assignments": {},
        "wolf_player": None,
        "public_log": [],
        "private_log": [],
        "system_log": [],
        "result": None,
    }


def current_round(state: dict[str, Any]) -> int:
    players = state["players"]
    max_rounds = state["max_rounds"]
    turn_count = state["discussion_turns_taken"]
    if turn_count >= max_rounds * len(players):
        return max_rounds
    return (turn_count // len(players)) + 1


def current_player(state: dict[str, Any]) -> str | None:
    players = state["players"]
    phase = state["phase"]
    if phase == "discussion":
        if state["discussion_turns_taken"] >= state["max_rounds"] * len(players):
            return None
        return players[state["discussion_turns_taken"] % len(players)]
    if phase == "voting":
        if state["voting_turns_taken"] >= len(players):
            return None
        return players[state["voting_turns_taken"]]
    return None


def log_system(state: dict[str, Any], message: str, detail: dict[str, Any] | None = None) -> None:
    state["system_log"].append(
        {
            "type": "system",
            "message": message,
            "detail": detail or {},
            "timestamp": utc_now(),
        }
    )


def public_assignments(state: dict[str, Any]) -> list[dict[str, str]] | None:
    if state["phase"] not in {"result", "finished"}:
        return None
    return [
        {
            "player": player,
            "topic": state["assignments"].get(player, ""),
            "role": "wolf" if player == state["wolf_player"] else "majority",
        }
        for player in state["players"]
    ]


def serialize_state(state: dict[str, Any]) -> dict[str, Any]:
    result_visible = state["phase"] in {"result", "finished"}
    return {
        "id": state["id"],
        "phase": state["phase"],
        "players": state["players"],
        "max_rounds": state["max_rounds"],
        "discussion_turns_taken": state["discussion_turns_taken"],
        "voting_turns_taken": state["voting_turns_taken"],
        "public_log": state["public_log"],
        "created_at": state.get("created_at"),
        "updated_at": state.get("updated_at"),
        "finished_at": state.get("finished_at"),
        "result": state["result"] if result_visible else None,
        "votes": state["votes"] if result_visible else {},
        "topic_pair": state["topic_pair"] if result_visible else None,
        "wolf_player": state["wolf_player"] if result_visible else None,
        "current_round": current_round(state),
        "current_player": current_player(state),
        "assignments_public": public_assignments(state),
    }


def start_game(state: dict[str, Any]) -> dict[str, Any]:
    if state["phase"] != "waiting":
        return state

    pair = random.choice(TOPIC_PAIRS)
    wolf_player = random.choice(state["players"])
    assignments = {
        player: pair.minority if player == wolf_player else pair.majority
        for player in state["players"]
    }
    state.update(
        {
            "phase": "discussion",
            "topic_pair": {"majority": pair.majority, "minority": pair.minority},
            "assignments": assignments,
            "wolf_player": wolf_player,
        }
    )
    state["public_log"].append(
        {
            "type": "system",
            "phase": "discussion",
            "message": "ゲーム開始。会話を始めます。",
            "timestamp": utc_now(),
        }
    )
    log_system(
        state,
        "game_started",
        {"players": state["players"], "max_rounds": state["max_rounds"]},
    )
    return state


def public_history_text(state: dict[str, Any]) -> str:
    lines: list[str] = []
    for item in state["public_log"]:
        if item["type"] == "utterance":
            lines.append(f"Round {item['round']} {item['player']}: {item['utterance']}")
        elif item["type"] == "vote_result":
            lines.append(f"Vote result: {json.dumps(item['votes'], ensure_ascii=False)}")
        elif "message" in item:
            lines.append(str(item["message"]))
    return "\n".join(lines[-60:]) or "まだ公開会話はありません。"


def compact_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def build_prompt(
    state: dict[str, Any],
    player: str,
    operation: Literal["discussion", "voting"],
    retry_messages: list[str] | None = None,
) -> tuple[str, dict[str, Any]]:
    topic = state["assignments"][player]
    schema = (
        '{"private_note":"短い内部メモ","utterance":"公開発言"}'
        if operation == "discussion"
        else '{"private_note":"短い内部メモ","vote_target":"PlayerC"}'
    )
    task = "1文だけ公開発言してください。" if operation == "discussion" else "疑わしいプレイヤー1名へ投票してください。"
    prompt_summary = {
        "operation": operation,
        "player": player,
        "phase": state["phase"],
        "round": current_round(state),
        "public_log_count": len(state["public_log"]),
        "players": state["players"],
        "output_schema": schema,
    }
    retry_block = ""
    if retry_messages:
        retry_block = "\n前回までの不正理由:\n" + "\n".join(f"- {message}" for message in retry_messages)

    prompt = f"""
あなたはワードウルフのプレイヤーです。

ルール:
- 複数人のうち1人だけ違うお題を持っています。
- 会話では自分のお題を直接言わず、周辺情報から違和感を探します。
- 投票では自分以外の実在プレイヤーを1名だけ選びます。

あなたの情報:
- プレイヤー名: {player}
- あなたのお題: {topic}
- 現在フェーズ: {state['phase']}
- 現在ラウンド: {current_round(state)}
- プレイヤー一覧: {", ".join(state['players'])}

公開会話履歴:
{public_history_text(state)}

今回やるべき操作:
{task}

出力フォーマット:
{schema}

禁止事項:
- 他プレイヤーの発言を作らない
- 説明文を書かない
- 指定 JSON 以外を返さない
- discussion フェーズで投票しない
- voting フェーズで発言しない
- 自分のお題を直接言い当てない
- 司会進行しない
{retry_block}
""".strip()
    return prompt, prompt_summary


def sentence_count(text: str) -> int:
    return len(re.findall(r"[。.!?！？]", text))


def validate_discussion_response(payload: dict[str, Any], player_topic: str) -> tuple[bool, str | None]:
    expected_keys = {"private_note", "utterance"}
    keys = set(payload.keys())
    if keys != expected_keys:
        extra = sorted(keys - expected_keys)
        missing = sorted(expected_keys - keys)
        return False, f"invalid keys: extra={extra}, missing={missing}"
    private_note = payload["private_note"]
    utterance = payload["utterance"]
    if not isinstance(private_note, str) or not isinstance(utterance, str):
        return False, "private_note and utterance must be strings"
    if not utterance.strip():
        return False, "utterance must not be empty"
    if len(utterance) > MAX_UTTERANCE_CHARS:
        return False, f"utterance must be <= {MAX_UTTERANCE_CHARS} chars"
    if sentence_count(utterance) > 2:
        return False, "utterance must be one short sentence"
    if len(private_note) > MAX_PRIVATE_NOTE_CHARS:
        return False, f"private_note must be <= {MAX_PRIVATE_NOTE_CHARS} chars"
    if player_topic and player_topic in utterance:
        return False, "utterance must not directly include the assigned topic"
    return True, None


def validate_voting_response(
    payload: dict[str, Any],
    player: str,
    players: list[str],
) -> tuple[bool, str | None]:
    expected_keys = {"private_note", "vote_target"}
    keys = set(payload.keys())
    if keys != expected_keys:
        extra = sorted(keys - expected_keys)
        missing = sorted(expected_keys - keys)
        return False, f"invalid keys: extra={extra}, missing={missing}"
    private_note = payload["private_note"]
    vote_target = payload["vote_target"]
    if not isinstance(private_note, str) or not isinstance(vote_target, str):
        return False, "private_note and vote_target must be strings"
    if len(private_note) > MAX_PRIVATE_NOTE_CHARS:
        return False, f"private_note must be <= {MAX_PRIVATE_NOTE_CHARS} chars"
    if vote_target not in players:
        return False, "vote_target must be an existing player"
    if vote_target == player:
        return False, "self voting is not allowed"
    return True, None


def fallback_discussion() -> dict[str, str]:
    return {
        "private_note": "フォールバック発言。お題は直接出さない。",
        "utterance": "私は普段の使い方で考えるタイプかな。",
    }


def fallback_vote(player: str, players: list[str]) -> dict[str, str]:
    candidates = [candidate for candidate in players if candidate != player]
    target = random.choice(candidates)
    return {
        "private_note": "フォールバック投票。自分以外からランダムに選ぶ。",
        "vote_target": target,
    }


async def ask_validated_action(
    state: dict[str, Any],
    player: str,
    operation: Literal["discussion", "voting"],
    llm_client: LLMClient,
) -> dict[str, Any]:
    failures: list[dict[str, Any]] = []
    retry_messages: list[str] = []
    raw_outputs: list[str] = []
    prompt_summary: dict[str, Any] = {}
    model = llm_client.model if llm_client.configured() else "fallback:no-gemini-api-key"

    if llm_client.configured():
        for attempt in range(1, MAX_RETRIES + 1):
            prompt, prompt_summary = build_prompt(state, player, operation, retry_messages)
            try:
                generation = await llm_client.generate_json(prompt)
                payload = generation.json_payload
                raw_outputs.append(generation.raw_text)
                model = generation.model
            except GeminiQuotaError as exc:
                reason = f"GeminiQuotaError: {exc}"
                failures.append({"attempt": attempt, "reason": reason})
                retry_messages.append(reason)
                break
            except (httpx.HTTPError, KeyError, ValueError, json.JSONDecodeError) as exc:
                reason = f"{type(exc).__name__}: {exc}"
                failures.append({"attempt": attempt, "reason": reason})
                retry_messages.append(reason)
                continue

            if operation == "discussion":
                ok, reason = validate_discussion_response(payload, state["assignments"][player])
            else:
                ok, reason = validate_voting_response(payload, player, state["players"])
            if ok:
                return {
                    "payload": payload,
                    "model": model,
                    "raw_outputs": raw_outputs,
                    "validation_failures": failures,
                    "retry_count": attempt - 1,
                    "prompt_summary": prompt_summary,
                    "used_fallback": False,
                }
            failures.append({"attempt": attempt, "reason": reason})
            retry_messages.append(reason or "invalid response")

    _, prompt_summary = build_prompt(state, player, operation, retry_messages)
    fallback = fallback_discussion() if operation == "discussion" else fallback_vote(player, state["players"])
    return {
        "payload": fallback,
        "model": model,
        "raw_outputs": raw_outputs,
        "validation_failures": failures,
        "retry_count": len(failures),
        "prompt_summary": prompt_summary,
        "used_fallback": True,
    }


async def advance_discussion(state: dict[str, Any], llm_client: LLMClient) -> dict[str, Any]:
    player = current_player(state)
    if player is None:
        state["phase"] = "voting"
        return state

    round_number = current_round(state)
    action = await ask_validated_action(state, player, "discussion", llm_client)
    payload = action["payload"]
    state["public_log"].append(
        {
            "type": "utterance",
            "phase": "discussion",
            "round": round_number,
            "player": player,
            "utterance": payload["utterance"],
            "timestamp": utc_now(),
        }
    )
    state["private_log"].append(
        {
            "type": "discussion_turn",
            "phase": "discussion",
            "round": round_number,
            "player": player,
            "private_note": payload["private_note"],
            "utterance": payload["utterance"],
            "validation_failures": action["validation_failures"],
            "retry_count": action["retry_count"],
            "input_summary": action["prompt_summary"],
            "model": action["model"],
            "raw_outputs": action["raw_outputs"],
            "used_fallback": action["used_fallback"],
            "timestamp": utc_now(),
        }
    )
    state["discussion_turns_taken"] += 1

    if state["discussion_turns_taken"] >= state["max_rounds"] * len(state["players"]):
        state["phase"] = "voting"
        state["public_log"].append(
            {
                "type": "system",
                "phase": "voting",
                "message": "会話が終了しました。投票に移ります。",
                "timestamp": utc_now(),
            }
        )
    return state


async def advance_voting(state: dict[str, Any], llm_client: LLMClient) -> dict[str, Any]:
    player = current_player(state)
    if player is None:
        state["phase"] = "result"
        return state

    action = await ask_validated_action(state, player, "voting", llm_client)
    payload = action["payload"]
    state["votes"][player] = payload["vote_target"]
    state["public_log"].append(
        {
            "type": "vote_cast",
            "phase": "voting",
            "player": player,
            "message": f"{player} は投票しました。",
            "timestamp": utc_now(),
        }
    )
    state["private_log"].append(
        {
            "type": "vote_turn",
            "phase": "voting",
            "player": player,
            "private_note": payload["private_note"],
            "vote_target": payload["vote_target"],
            "validation_failures": action["validation_failures"],
            "retry_count": action["retry_count"],
            "input_summary": action["prompt_summary"],
            "model": action["model"],
            "raw_outputs": action["raw_outputs"],
            "used_fallback": action["used_fallback"],
            "timestamp": utc_now(),
        }
    )
    state["voting_turns_taken"] += 1

    if state["voting_turns_taken"] >= len(state["players"]):
        state["phase"] = "result"
        compute_result(state)
    return state


def compute_result(state: dict[str, Any]) -> dict[str, Any]:
    tally = {player: 0 for player in state["players"]}
    for vote_target in state["votes"].values():
        tally[vote_target] += 1
    max_votes = max(tally.values())
    tied = [player for player in state["players"] if tally[player] == max_votes]
    eliminated = tied[0]
    wolf_player = state["wolf_player"]
    majority_win = eliminated == wolf_player
    winner = "majority" if majority_win else "wolf"
    state["result"] = {
        "votes": dict(state["votes"]),
        "tally": tally,
        "tie_rule": "tied players are resolved by fixed player order",
        "tied_players": tied if len(tied) > 1 else [],
        "eliminated_player": eliminated,
        "wolf_player": wolf_player,
        "winner": winner,
        "majority_topic": state["topic_pair"]["majority"],
        "minority_topic": state["topic_pair"]["minority"],
    }
    state["public_log"].append(
        {
            "type": "vote_result",
            "phase": "result",
            "message": f"投票結果: {eliminated} が追放対象になりました。",
            "votes": dict(state["votes"]),
            "tally": tally,
            "eliminated_player": eliminated,
            "timestamp": utc_now(),
        }
    )
    state["public_log"].append(
        {
            "type": "result",
            "phase": "result",
            "message": "多数派の勝ちです。" if majority_win else "ワードウルフの勝ちです。",
            "winner": winner,
            "wolf_player": wolf_player,
            "assignments": public_assignments(state),
            "timestamp": utc_now(),
        }
    )
    log_system(state, "result_computed", state["result"])
    return state


def finish_result(state: dict[str, Any]) -> dict[str, Any]:
    if state["phase"] == "result":
        state["phase"] = "finished"
        state["finished_at"] = utc_now()
        state["public_log"].append(
            {
                "type": "system",
                "phase": "finished",
                "message": "ゲーム終了。",
                "timestamp": utc_now(),
            }
        )
        log_system(state, "game_finished")
    return state


async def step_game(state: dict[str, Any], llm_client: LLMClient) -> dict[str, Any]:
    phase = state["phase"]
    if phase == "waiting":
        raise GameRuleError("game is not started")
    if phase == "discussion":
        return await advance_discussion(state, llm_client)
    if phase == "voting":
        return await advance_voting(state, llm_client)
    if phase == "result":
        return finish_result(state)
    if phase == "finished":
        return state
    raise GameRuleError(f"unknown phase: {phase}")


def replay_payload(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "game_id": state["id"],
        "phase": state["phase"],
        "players": state["players"],
        "topic_pair": state["topic_pair"],
        "assignments": [
            {
                "player": player,
                "topic": state["assignments"].get(player),
                "role": "wolf" if player == state["wolf_player"] else "majority",
            }
            for player in state["players"]
        ],
        "votes": state["votes"],
        "result": state["result"],
        "public_log": state["public_log"],
        "private_log": state["private_log"],
        "system_log": state["system_log"],
    }


def topic_pairs_for_api() -> list[dict[str, str]]:
    return [
        {"majority": pair.majority, "minority": pair.minority}
        for pair in TOPIC_PAIRS
        if isinstance(pair, TopicPair)
    ]
