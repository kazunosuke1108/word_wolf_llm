export type Phase = "waiting" | "discussion" | "voting" | "result" | "finished";

export interface PublicLogEntry {
  type: string;
  phase?: Phase;
  round?: number;
  player?: string;
  utterance?: string;
  message?: string;
  votes?: Record<string, string>;
  tally?: Record<string, number>;
  eliminated_player?: string;
  winner?: "majority" | "wolf";
  wolf_player?: string;
  timestamp: string;
}

export interface Assignment {
  player: string;
  topic: string;
  role: "majority" | "wolf";
}

export interface GameResult {
  votes: Record<string, string>;
  tally: Record<string, number>;
  tie_rule: string;
  tied_players: string[];
  eliminated_player: string;
  wolf_player: string;
  winner: "majority" | "wolf";
  majority_topic: string;
  minority_topic: string;
}

export interface GameState {
  id: string;
  phase: Phase;
  players: string[];
  max_rounds: number;
  discussion_turns_taken: number;
  voting_turns_taken: number;
  public_log: PublicLogEntry[];
  created_at: string | null;
  updated_at: string | null;
  finished_at?: string | null;
  result: GameResult | null;
  votes: Record<string, string>;
  topic_pair: { majority: string; minority: string } | null;
  wolf_player: string | null;
  current_round: number;
  current_player: string | null;
  assignments_public: Assignment[] | null;
}

export interface PrivateLogEntry {
  type: "discussion_turn" | "vote_turn";
  phase: Phase;
  round?: number;
  player: string;
  private_note: string;
  utterance?: string;
  vote_target?: string;
  validation_failures: Array<{ attempt: number; reason: string }>;
  retry_count: number;
  input_summary: Record<string, unknown>;
  model: string;
  raw_outputs: string[];
  used_fallback: boolean;
  timestamp: string;
}

export interface Replay {
  game_id: string;
  phase: Phase;
  players: string[];
  topic_pair: { majority: string; minority: string } | null;
  assignments: Assignment[];
  votes: Record<string, string>;
  result: GameResult | null;
  public_log: PublicLogEntry[];
  private_log: PrivateLogEntry[];
  system_log: Array<Record<string, unknown>>;
}

export interface RunResponse {
  steps_executed: number;
  game: GameState;
}

export interface LLMStatus {
  provider?: string;
  configured: boolean;
  valid: boolean | null;
  model: string;
  status: string;
  message: string;
  http_status?: number;
  details?: Record<string, unknown>;
}
