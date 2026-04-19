from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .game import (
    GameRuleError,
    new_game_state,
    replay_payload,
    serialize_state,
    start_game,
    step_game,
    topic_pairs_for_api,
)
from .llm import create_llm_client
from .store import GameStore

app = FastAPI(title="Word Wolf LLM Game Service", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

store = GameStore()
llm_client = create_llm_client()


class GameCreate(BaseModel):
    player_count: int = Field(default=4, ge=3, le=8)
    max_rounds: int = Field(default=10, ge=1, le=20)


def get_state_or_404(game_id: str) -> dict[str, Any]:
    state = store.get_game(game_id)
    if state is None:
        raise HTTPException(status_code=404, detail="game not found")
    return state


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "word-wolf-backend",
        "llm_provider": llm_client.provider,
        "llm_configured": llm_client.configured(),
        "llm_model": llm_client.model,
        "llm_status": llm_client.status(),
    }


@app.get("/llm/status")
async def llm_status(verify: bool = Query(default=False)) -> dict[str, Any]:
    if verify:
        return await llm_client.check_key()
    return {
        "provider": llm_client.provider,
        "configured": llm_client.configured(),
        "valid": None,
        "model": llm_client.model,
        "status": "not_checked",
        "message": "Pass verify=true to make a minimal LLM request.",
        "details": llm_client.status(),
    }


@app.get("/gemini/status")
async def gemini_status_compat(verify: bool = Query(default=False)) -> dict[str, Any]:
    return await llm_status(verify=verify)


@app.get("/topics")
def topics() -> dict[str, Any]:
    return {"topic_pairs": topic_pairs_for_api()}


@app.post("/games")
def create_game(request: GameCreate) -> dict[str, Any]:
    try:
        state = new_game_state(player_count=request.player_count, max_rounds=request.max_rounds)
    except GameRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return serialize_state(store.create_game(state))


@app.get("/games/{game_id}")
def get_game(game_id: str) -> dict[str, Any]:
    return serialize_state(get_state_or_404(game_id))


@app.post("/games/{game_id}/start")
def start(game_id: str) -> dict[str, Any]:
    state = get_state_or_404(game_id)
    start_game(state)
    return serialize_state(store.save_game(state))


@app.post("/games/{game_id}/step")
async def step(game_id: str) -> dict[str, Any]:
    state = get_state_or_404(game_id)
    try:
        next_state = await step_game(state, llm_client)
    except GameRuleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return serialize_state(store.save_game(next_state))


@app.post("/games/{game_id}/run")
async def run(game_id: str) -> dict[str, Any]:
    state = get_state_or_404(game_id)
    steps = 0
    if state["phase"] == "waiting":
        start_game(state)
        state = store.save_game(state)

    max_steps = state["max_rounds"] * len(state["players"]) + len(state["players"]) + 3
    while state["phase"] != "finished" and steps < max_steps:
        state = await step_game(state, llm_client)
        state = store.save_game(state)
        steps += 1

    if state["phase"] != "finished":
        raise HTTPException(status_code=500, detail="run safety limit reached")
    return {"steps_executed": steps, "game": serialize_state(state)}


@app.get("/games/{game_id}/public-log")
def public_log(game_id: str) -> dict[str, Any]:
    state = get_state_or_404(game_id)
    return {"game_id": game_id, "public_log": state["public_log"]}


@app.get("/games/{game_id}/replay")
def replay(game_id: str) -> dict[str, Any]:
    return replay_payload(get_state_or_404(game_id))
