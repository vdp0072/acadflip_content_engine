export interface TopicRequestPayload {
  topic: string;
  subtopics: string[];
  target_audience: string;
  lecture_notes?: string | null;
  reference_material?: string | null;
  difficulty_override?: string | null;
  force_regenerate?: boolean;
}

export interface GenerationAcceptedResponse {
  job_id: string;
  status: string;
  status_url: string;
  reused: boolean;
  request_key?: string | null;
}

export interface AuthLoginResponse {
  token: string;
  username: string;
}

export interface ArtifactItem {
  name: string;
  size_bytes: number;
  updated_at: string;
  download_url: string;
}

export interface JobArtifactsResponse {
  job_id: string;
  artifacts: ArtifactItem[];
  cost_per_run_usd?: number | null;
  cost_status?: string | null;
}

export interface DeckLearningObjective {
  id: string;
  text: string;
  taxonomy_level: string;
}

export interface DeckLessonPlanItem {
  section: string;
  linked_los: string[];
  duration_min: number;
}

export interface DeckSlide {
  slide_id: string;
  slide_type: string;
  title: string;
  linked_los: string[];
  teaching_explanation: string;
  formulas: string[];
  examples: string[];
  misconceptions: string[];
  checkpoints: string[];
}

export interface DeckMcq {
  question: string;
  options: string[];
  correct_option: string;
  explanation: string;
  linked_lo: string;
  difficulty: string;
}

export interface DeckQuizQuestion {
  question: string;
  sample_answer: string;
  difficulty: string;
  linked_lo?: string | null;
}

export interface DeckMetadata {
  topic: string;
  estimated_duration: string;
  difficulty: string;
  model_trace: Record<string, string>;
  schema_version: string;
}

export interface InteractiveDeck {
  learning_objectives: DeckLearningObjective[];
  lesson_plan: DeckLessonPlanItem[];
  slides: DeckSlide[];
  mcqs: DeckMcq[];
  quiz: DeckQuizQuestion[];
  metadata: DeckMetadata;
}

export interface CostBreakdownRow {
  job_id: string;
  stage_name: string;
  usage_type: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  input_cost_usd: number;
  output_cost_usd: number;
  total_cost_usd: number;
}

export interface CostRecord {
  job_id: string;
  timestamp_utc: string;
  cost_per_run_usd: number;
  cost_status: string;
  missing_model_rates: string[];
  pricing_source_url: string;
  pricing_basis: string;
  breakdown: CostBreakdownRow[];
  stages: Array<Record<string, unknown>>;
}

export interface JobStatusResponse {
  job_id: string;
  state: string;
  current_stage?: string | null;
  completed_stages: string[];
  updated_at?: string | null;
  result?: {
    deck?: InteractiveDeck;
    metrics_summary?: Record<string, unknown>;
  } | null;
  error?: string | null;
  metrics_summary?: Record<string, unknown> | null;
}
