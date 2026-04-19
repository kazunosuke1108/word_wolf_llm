import { useEffect, useMemo, useState } from "react";
import {
  apiTarget,
  createGame,
  fetchLlmStatus,
  fetchPublicLog,
  fetchReplay,
  startGame,
  stepGame,
} from "./api";
import type { GameState, LLMStatus, PrivateLogEntry, PublicLogEntry, Replay } from "./types";

const phaseLabels: Record<GameState["phase"], string> = {
  waiting: "待機中",
  discussion: "会話",
  voting: "投票",
  result: "結果",
  finished: "終了",
};

const AUTO_STEP_DELAY_MS = Number(import.meta.env.VITE_AUTO_STEP_DELAY_MS ?? 6500);

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function formatTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("ja-JP", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function logText(item: PublicLogEntry): string {
  if (item.type === "utterance") return `${item.player}: ${item.utterance}`;
  if (item.type === "vote_result") return item.message ?? "投票結果";
  if (item.type === "result") return item.message ?? "結果";
  return item.message ?? item.type;
}

function privateAction(entry: PrivateLogEntry): string {
  if (entry.type === "vote_turn") return `投票先: ${entry.vote_target}`;
  return entry.utterance ? `発言: ${entry.utterance}` : "発言";
}

function App() {
  const [game, setGame] = useState<GameState | null>(null);
  const [publicLog, setPublicLog] = useState<PublicLogEntry[]>([]);
  const [replay, setReplay] = useState<Replay | null>(null);
  const [llmStatus, setLlmStatus] = useState<LLMStatus | null>(null);
  const [message, setMessage] = useState("新規ゲームを作成してください。");
  const [busy, setBusy] = useState(false);

  const canStart = game?.phase === "waiting";
  const canStep = Boolean(game && game.phase !== "waiting" && game.phase !== "finished");
  const canRun = Boolean(game && game.phase !== "finished");

  const progress = useMemo(() => {
    if (!game) return "0 / 0";
    const totalTurns = game.max_rounds * game.players.length;
    return `${game.discussion_turns_taken} / ${totalTurns}`;
  }, [game]);

  async function refresh(nextGame: GameState) {
    setGame(nextGame);
    setPublicLog(await fetchPublicLog(nextGame.id));
    if (nextGame.phase === "result" || nextGame.phase === "finished") {
      setReplay(await fetchReplay(nextGame.id));
    } else {
      setReplay(null);
    }
  }

  async function withBusy(action: () => Promise<void>) {
    setBusy(true);
    setMessage("実行中です。");
    try {
      await action();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "エラーが発生しました。");
    } finally {
      setBusy(false);
    }
  }

  async function runWithPacing(initialGame: GameState) {
    let current = initialGame;
    let steps = 0;

    if (current.phase === "waiting") {
      current = await startGame(current.id);
      await refresh(current);
      setMessage("会話を開始しました。");
    }

    const safetyLimit = current.max_rounds * current.players.length + current.players.length + 3;
    while (current.phase !== "finished" && steps < safetyLimit) {
      const phaseBeforeStep = current.phase;
      current = await stepGame(current.id);
      steps += 1;
      await refresh(current);
      setMessage(`${steps}ステップ進行しました。`);

      const stepUsedLlm = phaseBeforeStep === "discussion" || phaseBeforeStep === "voting";
      if (current.phase !== "finished" && stepUsedLlm && llmStatus?.configured && AUTO_STEP_DELAY_MS > 0) {
        setMessage(`${steps}ステップ進行しました。次の LLM 呼び出しまで待機中です。`);
        await sleep(AUTO_STEP_DELAY_MS);
      }
    }

    if (current.phase !== "finished") {
      throw new Error("自動実行の安全上限に達しました。");
    }
    setMessage(`${steps}ステップ進行しました。ゲーム終了です。`);
  }

  useEffect(() => {
    fetchLlmStatus(false)
      .then(setLlmStatus)
      .catch(() => setLlmStatus(null));
  }, []);

  return (
    <main className="app-shell">
      <section className="topbar">
        <div className="brand">
          <img src="/wolf-mark.svg" alt="" className="brand-mark" />
          <div>
            <p className="eyebrow">LLM Word Wolf</p>
            <h1>ワードウルフ進行卓</h1>
          </div>
        </div>
        <div className="connection">
          <span>API</span>
          <strong>{apiTarget()}</strong>
        </div>
      </section>

      <section className="control-panel">
        <div className="button-row">
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              withBusy(async () => {
                const next = await createGame();
                await refresh(next);
                setMessage("ゲームを作成しました。");
              })
            }
          >
            新規ゲーム
          </button>
          <button
            type="button"
            disabled={busy || !canStart}
            onClick={() =>
              game &&
              withBusy(async () => {
                const next = await startGame(game.id);
                await refresh(next);
                setMessage("会話を開始しました。");
              })
            }
          >
            ゲーム開始
          </button>
          <button
            type="button"
            disabled={busy || !canStep}
            onClick={() =>
              game &&
              withBusy(async () => {
                const next = await stepGame(game.id);
                await refresh(next);
                setMessage("1ステップ進行しました。");
              })
            }
          >
            1ステップ進行
          </button>
          <button
            type="button"
            disabled={busy || !canRun}
            onClick={() =>
              game &&
              withBusy(async () => {
                await runWithPacing(game);
              })
            }
          >
            最後まで実行
          </button>
        </div>
        <p className="message">{message}</p>
      </section>

      <section className="status-grid">
        <div className="metric">
          <span>フェーズ</span>
          <strong>{game ? phaseLabels[game.phase] : "-"}</strong>
        </div>
        <div className="metric">
          <span>ラウンド</span>
          <strong>{game ? `${game.current_round} / ${game.max_rounds}` : "-"}</strong>
        </div>
        <div className="metric">
          <span>手番</span>
          <strong>{game?.current_player ?? "-"}</strong>
        </div>
        <div className="metric">
          <span>会話ターン</span>
          <strong>{progress}</strong>
        </div>
        <div className="metric">
          <span>LLM</span>
          <strong>{llmStatus?.configured ? `${llmStatus.provider ?? "llm"} / ${llmStatus.model}` : "fallback"}</strong>
        </div>
      </section>

      <section className="player-strip" aria-label="プレイヤー">
        {(game?.players ?? ["PlayerA", "PlayerB", "PlayerC", "PlayerD"]).map((player) => (
          <div className={`player-token ${game?.current_player === player ? "active" : ""}`} key={player}>
            <span>{player.replace("Player", "")}</span>
            <strong>{player}</strong>
          </div>
        ))}
      </section>

      <section className="main-grid">
        <div className="panel">
          <div className="panel-heading">
            <h2>公開ログ</h2>
            <span>{publicLog.length}件</span>
          </div>
          <div className="log-list">
            {publicLog.length === 0 ? (
              <p className="empty">まだログはありません。</p>
            ) : (
              publicLog.map((item, index) => (
                <article className="log-entry" key={`${item.timestamp}-${index}`}>
                  <time>{formatTime(item.timestamp)}</time>
                  <p>{logText(item)}</p>
                  {item.round ? <span>Round {item.round}</span> : null}
                </article>
              ))
            )}
          </div>
        </div>

        <div className="panel">
          <div className="panel-heading">
            <h2>結果</h2>
            <span>{game?.result ? "確定" : "未確定"}</span>
          </div>
          {game?.result ? (
            <div className="result-block">
              <p className="winner">{game.result.winner === "majority" ? "多数派の勝ち" : "ワードウルフの勝ち"}</p>
              <dl>
                <div>
                  <dt>追放対象</dt>
                  <dd>{game.result.eliminated_player}</dd>
                </div>
                <div>
                  <dt>ワードウルフ</dt>
                  <dd>{game.result.wolf_player}</dd>
                </div>
                <div>
                  <dt>多数派のお題</dt>
                  <dd>{game.result.majority_topic}</dd>
                </div>
                <div>
                  <dt>少数派のお題</dt>
                  <dd>{game.result.minority_topic}</dd>
                </div>
              </dl>
              <div className="vote-list">
                {Object.entries(game.result.votes).map(([player, target]) => (
                  <p key={player}>
                    {player} → {target}
                  </p>
                ))}
              </div>
            </div>
          ) : (
            <p className="empty">結果待ちです。</p>
          )}
        </div>
      </section>

      <section className="panel replay-panel">
        <div className="panel-heading">
          <h2>感想戦</h2>
          <span>{replay ? `${replay.private_log.length}件` : "終了後"}</span>
        </div>
        {replay ? (
          <div className="replay-grid">
            <div>
              <h3>お題</h3>
              <div className="assignment-list">
                {replay.assignments.map((assignment) => (
                  <p key={assignment.player}>
                    <strong>{assignment.player}</strong>
                    <span>{assignment.topic}</span>
                    <em>{assignment.role === "wolf" ? "ワードウルフ" : "多数派"}</em>
                  </p>
                ))}
              </div>
            </div>
            <div>
              <h3>内部メモ</h3>
              <div className="private-list">
                {replay.private_log.map((entry, index) => (
                  <article className="private-entry" key={`${entry.timestamp}-${index}`}>
                    <header>
                      <strong>{entry.player}</strong>
                      <span>{entry.model}</span>
                    </header>
                    <p>{entry.private_note}</p>
                    <small>
                      {privateAction(entry)}
                      {entry.retry_count > 0 ? ` / retry ${entry.retry_count}` : ""}
                      {entry.used_fallback ? " / fallback" : ""}
                    </small>
                  </article>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <p className="empty">結果発表後に表示されます。</p>
        )}
      </section>
    </main>
  );
}

export default App;
