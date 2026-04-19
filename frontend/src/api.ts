import type { GameState, LLMStatus, PublicLogEntry, Replay, RunResponse } from "./types";

function isLoopback(hostname: string): boolean {
  return hostname === "localhost" || hostname === "127.0.0.1" || hostname === "0.0.0.0" || hostname === "::1";
}

function serviceUrl(envValue: string | undefined, port: number): string {
  const browserHost = window.location.hostname || "localhost";
  const defaultUrl = `${window.location.protocol}//${browserHost}:${port}`;
  if (!envValue) return defaultUrl;

  try {
    const parsed = new URL(envValue);
    if (isLoopback(parsed.hostname) && !isLoopback(browserHost)) {
      parsed.hostname = browserHost;
      parsed.protocol = window.location.protocol;
      return parsed.toString().replace(/\/$/, "");
    }
    return parsed.toString().replace(/\/$/, "");
  } catch {
    return defaultUrl;
  }
}

const API_URL = serviceUrl(import.meta.env.VITE_API_URL, 8003);

async function parseResponse<T>(response: Response): Promise<T> {
  const body = await response.text();
  if (!response.ok) {
    throw new Error(body || response.statusText);
  }
  return JSON.parse(body) as T;
}

async function request(url: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch {
    throw new Error(`APIに接続できません: ${url}`);
  }
}

export async function createGame(): Promise<GameState> {
  const response = await request(`${API_URL}/games`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ player_count: 4, max_rounds: 10 }),
  });
  return parseResponse<GameState>(response);
}

export async function startGame(gameId: string): Promise<GameState> {
  const response = await request(`${API_URL}/games/${gameId}/start`, { method: "POST" });
  return parseResponse<GameState>(response);
}

export async function stepGame(gameId: string): Promise<GameState> {
  const response = await request(`${API_URL}/games/${gameId}/step`, { method: "POST" });
  return parseResponse<GameState>(response);
}

export async function runGame(gameId: string): Promise<RunResponse> {
  const response = await request(`${API_URL}/games/${gameId}/run`, { method: "POST" });
  return parseResponse<RunResponse>(response);
}

export async function fetchGame(gameId: string): Promise<GameState> {
  const response = await request(`${API_URL}/games/${gameId}`);
  return parseResponse<GameState>(response);
}

export async function fetchPublicLog(gameId: string): Promise<PublicLogEntry[]> {
  const response = await request(`${API_URL}/games/${gameId}/public-log`);
  const payload = await parseResponse<{ public_log: PublicLogEntry[] }>(response);
  return payload.public_log;
}

export async function fetchReplay(gameId: string): Promise<Replay> {
  const response = await request(`${API_URL}/games/${gameId}/replay`);
  return parseResponse<Replay>(response);
}

export async function fetchLlmStatus(verify = false): Promise<LLMStatus> {
  const response = await request(`${API_URL}/llm/status?verify=${verify ? "true" : "false"}`);
  return parseResponse<LLMStatus>(response);
}

export function apiTarget(): string {
  return API_URL;
}
