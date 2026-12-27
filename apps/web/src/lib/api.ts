/**
 * API client — the only file that knows how to talk to the backend.
 * Components import these functions instead of calling fetch() themselves,
 * so URLs, error handling, and (later) auth headers live in one place.
 */

/**
 * Where the API lives. Defaults to port 8000 on WHATEVER host served this
 * page — so opening the dashboard from a phone at http://192.168.x.x:3000
 * automatically talks to the API on the same machine. Over https the API is on
 * port 8443, where scripts/enable-calls.ps1 puts it: a secure page may not talk
 * to a plain one. Override with NEXT_PUBLIC_API_URL when they're on different hosts.
 */
export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ??
  (typeof window !== "undefined"
    ? window.location.protocol === "https:"
      ? `https://${window.location.hostname}:8443`
      : `http://${window.location.hostname}:8000`
    : "http://localhost:8000");

export type VoiceItem = {
  conversation?: string;
  heard?: string;
  say?: string;
  audio?: string | null;
  done?: boolean;
};
export type Conversation = { id: string; title: string };
export type Message = { id: string; role: "user" | "assistant"; content: string };

/** The login token lives in localStorage; every request attaches it. */
export function authHeaders(): Record<string, string> {
  const token =
    typeof window !== "undefined" ? localStorage.getItem("aria_token") : null;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** Token missing or expired. Not from the login page itself: that would reload it for ever. */
function goLogIn() {
  if (typeof window !== "undefined" && window.location.pathname !== "/login") {
    window.location.href = "/login";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...authHeaders(), ...init?.headers },
  });
  if (res.status === 401) goLogIn();
  if (!res.ok) {
    // Surface the API's explanation when it has one (e.g. "SMTP not configured").
    const detail = await res.json().then((b) => b.detail).catch(() => null);
    throw new Error(detail || `API error ${res.status} on ${path}`);
  }
  // 204 No Content has no body to parse.
  return res.status === 204 ? (undefined as T) : res.json();
}

export type MemoryItem = {
  id: string;
  title: string;
  kind: "note" | "document" | "fact" | "style";
  content: string;
};
export type MemoryHit = MemoryItem & { item_id: string; score: number };

export type ActionRequest = {
  id: string;
  agent: string;
  action_type: string;
  summary: string;
  payload: Record<string, unknown>;
  status: "pending" | "approved" | "executed" | "rejected" | "failed";
  result: string;
};
export type AuditEvent = { event: string; detail: string; created_at: string };

export type Job = {
  id: string;
  company: string;
  role: string;
  url: string;
  description: string;
  status: "saved" | "applied" | "interview" | "offer" | "rejected";
  notes: string;
  match_score: number | null;
  match_notes: string;
  cover_letter: string;
};
export type Recruiter = {
  id: string;
  name: string;
  company: string;
  email: string;
  notes: string;
};

export type Task = {
  id: string;
  title: string;
  notes: string;
  kind: "task" | "reminder" | "deadline" | "interview";
  status: "open" | "done";
  due_at: string | null;
  job_id: string | null;
};

export type LearningTopic = {
  id: string;
  name: string;
  status: "learning" | "comfortable" | "mastered";
  notes: string;
};

export type Notifications = {
  pending_approvals: number;
  due_tasks: { id: string; title: string; due_at: string | null; overdue: boolean }[];
  unread_emails: { sender: string; subject: string; snippet: string }[] | null;
  email_error: string | null;
};

export type WaAutonomy = {
  mode: string;
  emergency_stop: boolean;
  paused: boolean;
  autonomy_stopped: boolean;
  available_modes: { value: string; description: string }[];
};
export type WaContact = {
  id: string;
  name: string;
  handle: string;
  trust_level: string;
  relationship: string;
  notes: string;
  autonomy_enabled: boolean;
  allowed_actions: string[];
  forbidden_actions: string[];
  paused: boolean;
  taken_over: boolean;
  effective_mode: string;
  mode_reason: string;
};
export type WaObservation = {
  contact: WaContact;
  effective_mode: string;
  mode_reason: string;
  intent: string | null;
  needs_reply: boolean | null;
  sensitive: string[];
  urgency: string | null;
  language: string | null;
  draft: string | null;
  sent: boolean;
};
export type WaOverview = {
  mode: string;
  emergency_stop: boolean;
  channel_linked: boolean;
  contacts: (WaContact & { message_count: number })[];
};

export type StylePattern = {
  id: string;
  dimension: string;
  scope: string;
  value: string;
  confidence: number;
  evidence_count: number;
  source: string;
};
/** One layer of ARIA's voice: general, per relationship type, or per person. */
export type StyleScope = {
  scope: string;
  description: string;
  pattern_count: number;
  evidence: number;
  confidence: number;
  applies: boolean;
};
export type StyleProfile = {
  patterns: StylePattern[];
  prompt_block: string;
  scopes: StyleScope[];
};

export type WaDraft = {
  id: string;
  contact_id: string;
  contact_name: string;
  incoming: string;
  draft: string;
  status: string;
  final: string;
  rationale: string;
  created_at: string;
};

/** Everything the Autonomous Activity page shows, from one call. */
export type WaActivity = {
  mode: string;
  mode_description: string;
  emergency_stop: boolean;
  paused: boolean;
  autonomy_stopped: boolean;
  messages: {
    received: number;
    processed: number;
    pending: number;
    failed: number;
    backlog_seconds: number;
  };
  autonomous: {
    sent: number;
    queued: number;
    blocked: number;
    awaiting_approval: number;
    approved_by_user: number;
    corrected_by_user: number;
    unreviewed: number;
  };
  risk_breakdown: Record<string, number>;
  models_used: Record<string, number>;
  estimated_autonomous_cost_usd: number;
  autonomous_contacts: {
    id: string;
    name: string;
    handle: string;
    trust_level: string;
    allowed_actions: string[];
    forbidden_actions: string[];
    paused: boolean;
    taken_over: boolean;
    communication_confidence: number;
    reviewed_responses: number;
    correction_rate: number;
  }[];
  recent_learning: {
    kind: string;
    note: string;
    draft: string;
    final: string;
    created_at: string;
  }[];
  errors: {
    id: string;
    handle: string;
    body: string;
    attempts: number;
    last_error: string;
    received_at: string;
  }[];
};

export type AriaLiveEvent = {
  id: string;
  timestamp: string;
  type: string;
  source: string;
  status: "info" | "active" | "success" | "warning" | "error";
  summary: string;
  correlation_id: string | null;
  payload: Record<string, unknown>;
};

/**
 * Why ARIA did something, read from stored records. Every field is null when
 * nothing was recorded for it; `missing` names them. There are no defaults.
 */
export type JarvisExplanation = {
  identifier: string;
  kind: "autonomous_response" | "draft" | "outbound_message" | "inbound_message" | "event_timeline_only";
  contact_name: string | null;
  contact_handle: string | null;
  relationship: string | null;
  incoming: string | null;
  reply: string | null;
  decision: string | null;
  decision_reasons: string[];
  action_type: string | null;
  risk_level: string | null;
  risk_categories: string[];
  autonomy_mode: string | null;
  communication_confidence: number | null;
  model: string | null;
  draft_status: string | null;
  delivery: {
    status: string | null;
    detail: string | null;
    confirmed_by_transport: boolean;
    sent_at: string | null;
  };
  audit_trail: { event: string; detail: string; time: string }[];
  timeline: { id: string; time: string; type: string; source: string; status: string; summary: string }[];
  timeline_note: string;
  missing: string[];
};

export type WaAutonomousResponse = {
  id: string;
  contact_id: string;
  contact_name: string;
  incoming: string;
  response: string;
  decision: string;
  decision_reasons: string[];
  autonomy_mode: string;
  action_type: string;
  risk_level: string;
  risk_categories: string[];
  communication_confidence: number;
  model: string;
  estimated_cost_usd: number;
  send_status: string;
  send_error: string;
  user_reaction: string;
  correction: string;
  created_at: string;
};

export type WaReadiness = {
  advisory: string;
  contacts: {
    contact_id: string;
    contact_name: string;
    score: number;
    factors: Record<string, number>;
    notes: string[];
    blocking: string[];
  }[];
};

export type WaQueueStats = {
  received: number;
  pending: number;
  processing: number;
  done: number;
  dead: number;
  backlog_seconds: number;
};

/** Something ARIA noticed on her own, without being asked. */
export type Insight = {
  id: string;
  key: string;
  severity: "urgent" | "attention" | "fyi";
  title: string;
  detail: string;
  link: string;
  action: string;
  status: string;
  created_at: string;
};

/**
 * An account of a period: what arrived, what ARIA did, what she is waiting on.
 * Assembled from records by the API — never summarised by a model — so
 * `quiet: true` means genuinely nothing happened, not that ARIA could not tell.
 */
export type BriefingItem = {
  title: string;
  detail: string;
  link: string;
  reference_id: string;
};
export type BriefingSection = {
  key: string;
  heading: string;
  summary: string;
  needs_attention: boolean;
  items: BriefingItem[];
};
export type Briefing = {
  since: string;
  until: string;
  hours: number;
  headline: string;
  quiet: boolean;
  sections: BriefingSection[];
};

export type DocumentSummary = {
  id: string;
  filename: string;
  format: string;
  pages: number;
  characters: number;
  sections: string[];
  facts_extracted: boolean;
  created_at: string;
};

/**
 * Something a model claims the document says. `quote` is the supporting text
 * from the document itself — a fact ARIA cannot quote is not accepted.
 */
export type DocumentFact = {
  id: string;
  document_id: string;
  fact: string;
  category: string;
  quote: string;
  status: string;
};

export type DocumentAnswer = {
  answer: string;
  document: string;
  ran_on: string;
  scope: string;
};

export type ResearchEvidence = {
  content: string;
  citation: string;
  source: string;
  score: number;
  reference_id: string;
};

/**
 * A research report over ARIA's OWN corpus. `scope_note` states what was and
 * was not searched — she has no web access, and that is said rather than
 * implied.
 */
export type ResearchReport = {
  question: string;
  answer: string;
  sub_questions: string[];
  evidence: ResearchEvidence[];
  sources_searched: string[];
  scope_note: string;
  ran_on: string;
  remembered: boolean;
};

export type ResearchSources = {
  available: string[];
  unavailable: string[];
  note: string;
};

/** How close ARIA is to being able to write convincingly as MORICE. */
export type VoiceReadiness = {
  samples: number;
  confidence: number;
  required_confidence: number;
  samples_needed: number;
  ready_for_autonomy: boolean;
};

export type ComputerStep = { action: string } & Record<string, unknown>;
export type ComputerTask = {
  id: string;
  objective: string;
  state:
    | "ready"
    | "executing"
    | "verifying"
    | "paused"
    | "awaiting_approval"
    | "awaiting_information"
    | "completed"
    | "failed"
    | "cancelled";
  state_reason: string;
  allowed_apps: string[];
  step_limit: number;
  history: { at: string; step: Partial<ComputerStep>; outcome: string; detail: string }[];
  current_step: { step: ComputerStep; target?: string; reason?: string } | null;
  result: string;
  verification: string;
  created_at: string;
};
export type ComputerDevice = {
  id: string;
  name: string;
  online: boolean;
  apps: string[];
  status: { observing?: boolean; controlling?: boolean; voice?: boolean; listening?: boolean };
  last_seen_at: string | null;
};
export type ComputerOverview = {
  emergency_stop: boolean;
  devices: ComputerDevice[];
  tasks: ComputerTask[];
};
export type ComputerCommand = "pause" | "resume" | "cancel" | "approve" | "deny" | "answer";

/** The PC she runs on. Null is a reading that could not be taken. */
export type PcReadings = {
  cpu_pct: number | null;
  memory_pct: number | null;
  memory_free_gb: number | null;
  disk_pct: number | null;
  disk_free_gb: number | null;
  battery_pct: number | null;
  plugged_in: boolean | null;
  up_seconds: number | null;
};
export type Readiness = { ready: boolean; checks: Record<string, { ok: boolean; detail: string }> };

export const api = {
  pcReadings: () => request<PcReadings>("/system"),
  readiness: () => request<Readiness>("/ready"),
  computer: () => request<ComputerOverview>("/computer"),
  computerStart: (objective: string, apps: string[], request_key: string) =>
    request<ComputerTask>("/computer/tasks", {
      method: "POST",
      body: JSON.stringify({ objective, apps, request_key }),
    }),
  computerControl: (id: string, command: ComputerCommand, answer = "") =>
    request<ComputerTask>(`/computer/tasks/${id}/control`, {
      method: "POST",
      body: JSON.stringify({ command, answer }),
    }),
  computerPairingCode: () =>
    request<{ code: string; expires_at: string }>("/computer/pairing-code", { method: "POST" }),
  computerRemoveDevice: (id: string) =>
    request<void>(`/computer/devices/${id}`, { method: "DELETE" }),
  /** The authorised window as a picture, or null when there is none to show. */
  computerPreview: async (id: string): Promise<Blob | null> => {
    const res = await fetch(`${API_URL}/computer/devices/${id}/preview`, {
      headers: authHeaders(),
      cache: "no-store",
    });
    return res.status === 200 ? res.blob() : null;
  },
  voiceReadiness: () => request<VoiceReadiness>("/style/readiness"),
  addStyleSamples: (
    text: string,
    label = "pasted messages",
    relationship?: string,
  ) =>
    request<{
      added: number;
      total_samples: number;
      confidence: number;
      ready_for_autonomy: boolean;
      note: string;
      scope: string;
      scope_description: string;
    }>("/style/samples", {
      method: "POST",
      body: JSON.stringify({
        text,
        label,
        relationship: relationship || null,
      }),
    }),

  listInsights: () => request<Insight[]>("/proactive"),

  getBriefing: (hours = 24) => request<Briefing>(`/briefing?hours=${hours}`),

  listDocuments: () => request<DocumentSummary[]>("/documents"),
  /** Multipart, so Content-Type is left to the browser — it must set the
   *  boundary itself, and overriding it makes the upload unparseable. */
  uploadDocument: async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(`${API_URL}/documents`, {
      method: "POST",
      headers: authHeaders(),
      body: form,
    });
    if (!res.ok) {
      const detail = await res
        .json()
        .then((b) => b.detail)
        .catch(() => null);
      throw new Error(detail || `Upload failed (${res.status})`);
    }
    return (await res.json()) as DocumentSummary;
  },
  deleteDocument: (id: string) =>
    request<void>(`/documents/${id}`, { method: "DELETE" }),
  extractFacts: (id: string) =>
    request<DocumentFact[]>(`/documents/${id}/extract-facts`, { method: "POST" }),
  listFacts: (id: string) => request<DocumentFact[]>(`/documents/${id}/facts`),
  decideFact: (factId: string, accept: boolean) =>
    request<DocumentFact>(`/documents/facts/${factId}/decide`, {
      method: "POST",
      body: JSON.stringify({ accept }),
    }),
  askDocument: (id: string, question: string) =>
    request<DocumentAnswer>(`/documents/${id}/ask`, {
      method: "POST",
      body: JSON.stringify({ question }),
    }),

  research: (question: string, depth = 2, remember = false) =>
    request<ResearchReport>("/research", {
      method: "POST",
      body: JSON.stringify({ question, depth, remember }),
    }),
  researchSources: () => request<ResearchSources>("/research/sources"),
  dismissInsight: (id: string) =>
    request<Insight>(`/proactive/${id}/dismiss`, { method: "POST" }),
  runProactiveChecks: () =>
    request<{ new_insights: number; keys: string[] }>("/proactive/run", {
      method: "POST",
    }),

  listDrafts: () => request<WaDraft[]>("/whatsapp/drafts"),
  decideDraft: (id: string, decision: string, final = "") =>
    request<{ status: string; lessons: string[]; sent: boolean }>(
      `/whatsapp/drafts/${id}/decide`,
      { method: "POST", body: JSON.stringify({ decision, final }) },
    ),

  getStyleProfile: (opts: { contactId?: string; scope?: string } = {}) => {
    const query = new URLSearchParams();
    if (opts.contactId) query.set("contact_id", opts.contactId);
    if (opts.scope) query.set("scope", opts.scope);
    const suffix = query.toString();
    return request<StyleProfile>(`/style${suffix ? `?${suffix}` : ""}`);
  },
  refreshAllStyleScopes: () =>
    request<{
      scopes: { scope: string; description: string; samples: number }[];
      minimum_samples_per_scope: number;
    }>("/style/refresh-all", { method: "POST" }),
  refreshStyle: () =>
    request<{ dimensions: Record<string, string>; sample_size: number }>(
      "/style/refresh",
      { method: "POST" },
    ),
  addStyleRule: (rule: string) =>
    request<StylePattern>("/style/rules", {
      method: "POST",
      body: JSON.stringify({ rule }),
    }),
  forgetStylePattern: (id: string) =>
    request<void>(`/style/patterns/${id}`, { method: "DELETE" }),
  previewLessons: (draft: string, final: string) =>
    request<{ recorded: boolean; lessons: string[] }>("/style/preview-lessons", {
      method: "POST",
      body: JSON.stringify({ draft, final }),
    }),
  recordStyleFeedback: (kind: string, draft: string, final: string) =>
    request<{ recorded: boolean; lessons: string[] }>("/style/feedback", {
      method: "POST",
      body: JSON.stringify({ kind, draft, final }),
    }),

  waOverview: () => request<WaOverview>("/whatsapp/overview"),
  waAutonomy: () => request<WaAutonomy>("/whatsapp/autonomy"),
  waSetAutonomy: (patch: { mode?: string; emergency_stop?: boolean }) =>
    request<WaAutonomy>("/whatsapp/autonomy", {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  waEmergencyStop: () =>
    request<WaAutonomy>("/whatsapp/emergency-stop", { method: "POST" }),
  waSetTrust: (contactId: string, trust_level: string) =>
    request<WaContact>(`/whatsapp/contacts/${contactId}`, {
      method: "PATCH",
      body: JSON.stringify({ trust_level }),
    }),
  waSimulate: (handle: string, name: string, body: string) =>
    request<WaObservation>("/whatsapp/simulate", {
      method: "POST",
      body: JSON.stringify({ handle, name, body }),
    }),

  // --- autonomy: monitoring, control, and per-contact policy ---
  waActivity: () => request<WaActivity>("/whatsapp/activity"),
  waAutonomousResponses: () =>
    request<WaAutonomousResponse[]>("/whatsapp/autonomous"),
  waReactToResponse: (id: string, reaction: string, correction = "", note = "") =>
    request<{ reaction: string; lessons: string[] }>(
      `/whatsapp/autonomous/${id}/react`,
      { method: "POST", body: JSON.stringify({ reaction, correction, note }) },
    ),
  waReadiness: () => request<WaReadiness>("/whatsapp/readiness"),
  waQueue: () => request<WaQueueStats>("/whatsapp/queue"),
  waRetryQueued: (id: string) =>
    request<unknown>(`/whatsapp/queue/${id}/retry`, { method: "POST" }),

  waPause: (resume = false) =>
    request<WaAutonomy>(`/whatsapp/pause?resume=${resume}`, { method: "POST" }),
  waStopAutonomy: (resume = false) =>
    request<WaAutonomy>(`/whatsapp/stop-autonomy?resume=${resume}`, {
      method: "POST",
    }),
  waTakeOver: (contactId: string, release = false) =>
    request<WaContact>(
      `/whatsapp/contacts/${contactId}/take-over?release=${release}`,
      { method: "POST" },
    ),
  waPauseContact: (contactId: string, resume = false) =>
    request<WaContact>(
      `/whatsapp/contacts/${contactId}/pause?resume=${resume}`,
      { method: "POST" },
    ),
  /** Per-contact autonomy policy: the "John may handle greetings" editor. */
  waSetContactPolicy: (
    contactId: string,
    policy: {
      autonomy_enabled?: boolean;
      allowed_actions?: string[];
      forbidden_actions?: string[];
      trust_level?: string;
    },
  ) =>
    request<WaContact>(`/whatsapp/contacts/${contactId}`, {
      method: "PATCH",
      body: JSON.stringify(policy),
    }),
  waEvaluate: (handle: string, body: string, proposed_reply = "") =>
    request<{
      decision: string;
      reasons: string[];
      action_type: string;
      risk_level: string;
      risk_categories: string[];
      risk_reasons: string[];
      injection_suspected: boolean;
      effective_mode: string;
      communication_confidence: number;
      correction_rate: number;
    }>("/whatsapp/evaluate", {
      method: "POST",
      body: JSON.stringify({ handle, body, proposed_reply }),
    }),

  getNotifications: () => request<Notifications>("/notifications"),
  readInbox: () =>
    request<{ sender: string; subject: string; date: string; snippet: string }[]>(
      "/communication/inbox",
    ),

  // Tactical HUD & Jarvis APIs
  getLearningReport: () =>
    request<{
      status: string;
      period: string;
      total_learning_events: number;
      edits_analyzed: number;
      autonomous_approvals: number;
      empirical_observations: number;
      top_habits: { habit: string; probability: number; trend: number }[];
      top_negative_preferences: { directive: string; scope: string; weight: number }[];
      negative_preferences: { directive: string; scope: string; weight: number }[];
      recent_transformations: { kind: string; draft: string; final: string; note: string }[];
      summary: string;
    }>("/whatsapp/jarvis/learning-report"),

  getSelfAudit: () =>
    request<{
      status: string;
      communication_confidence: number;
      behavior_confidence: number;
      overall_health: string;
      personality_drift: {
        overall_drift_score: number;
        has_critical_drift: boolean;
        signals: { metric: string; score: number; drifting: boolean; detail: string }[];
        recommendation: string;
      };
      benchmark_fidelity: {
        total_scenarios: number;
        overall_behavioral_fidelity: number;
        mean_response_decision: number;
        mean_action_match: number;
      };
      autonomy_readiness: { contact: string; reliability: number; ready: boolean; risk: string }[];
      top_habits: { habit: string; probability: number; confidence: number }[];
      top_negative_preferences: { directive: string; scope: string; weight: number }[];
      recent_divergence_sample_size: number;
      mean_divergence_score: number;
    }>("/whatsapp/jarvis/self-audit"),

  sendJarvisCommand: (command: string, contact_id?: string | null) =>
    request<{
      recognized: boolean;
      command_type: string;
      action_taken: string;
      target_scope: string;
      applied_rule: string;
      detail: string;
    }>("/whatsapp/jarvis/command", {
      method: "POST",
      body: JSON.stringify({ command, contact_id: contact_id ?? null }),
    }),

  getDailySummary: () =>
    request<{
      date: string;
      inbound_count: number;
      outbound_count: number;
      autonomous_count: number;
      active_open_loops_count: number;
      summary: string;
    }>("/whatsapp/jarvis/daily-summary"),

  getAttentionNeeded: () =>
    request<{
      total_items_needing_attention: number;
      pending_drafts_count: number;
      stuck_conversations_count: number;
      divergence_alerts_count: number;
      items: {
        category: string;
        title: string;
        urgency: string;
        details: string;
        contact_id?: string;
        draft_id?: string;
        confidence?: number;
        draft_text?: string;
      }[];
    }>("/whatsapp/jarvis/attention-needed"),

  getWaStatus: () =>
    request<{
      status: string;
      phone_number?: string;
      mode?: string;
      autonomy_mode?: string;
      emergency_stop?: boolean;
      paused?: boolean;
      connected?: boolean;
    }>("/whatsapp/status"),

  getWaContacts: () =>
    request<WaContact[]>("/whatsapp/contacts"),

  getCostsSummary: () =>
    request<{
      totals: Record<"today" | "week" | "month" | "all_time", { calls: number; estimated_cost_usd: number }>;
      by_model: { model: string; tier: string; calls: number; estimated_cost_usd: number }[];
    }>("/costs"),

  getTelegramStatus: () =>
    request<{ configured: boolean; webhook_secret_configured: boolean }>("/telegram/status"),
  setTelegramWebhook: (webhook_url: string) =>
    request<{ ok: boolean; result?: boolean; description?: string }>(
      `/telegram/set-webhook?webhook_url=${encodeURIComponent(webhook_url)}`,
      { method: "POST" },
    ),
  getInstagramStatus: () =>
    request<{
      configured: boolean;
      account_id: string | null;
      verify_token_configured: boolean;
    }>("/instagram/status"),

  listTopics: () => request<LearningTopic[]>("/learning/topics"),
  addTopic: (name: string) =>
    request<LearningTopic>("/learning/topics", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
  updateTopic: (id: string, status: LearningTopic["status"]) =>
    request<LearningTopic>(`/learning/topics/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
  deleteTopic: (id: string) =>
    request<void>(`/learning/topics/${id}`, { method: "DELETE" }),
  explain: (concept: string, context: string) =>
    request<{ text: string }>("/learning/explain", {
      method: "POST",
      body: JSON.stringify({ concept, context }),
    }),
  reviewCode: (code: string, question: string) =>
    request<{ text: string }>("/learning/review", {
      method: "POST",
      body: JSON.stringify({ code, question }),
    }),
  learningPath: (goal: string) =>
    request<{ text: string }>("/learning/path", {
      method: "POST",
      body: JSON.stringify({ goal }),
    }),

  listTasks: (status?: string) =>
    request<Task[]>(`/tasks${status ? `?status=${status}` : ""}`),
  addTask: (t: { title: string; kind: string; due_at: string | null; notes?: string }) =>
    request<Task>("/tasks", { method: "POST", body: JSON.stringify(t) }),
  updateTask: (id: string, patch: Partial<Pick<Task, "status" | "title" | "notes">>) =>
    request<Task>(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  deleteTask: (id: string) => request<void>(`/tasks/${id}`, { method: "DELETE" }),

  listJobs: () => request<Job[]>("/jobs"),
  addJob: (j: Pick<Job, "company" | "role" | "url" | "description">) =>
    request<Job>("/jobs", { method: "POST", body: JSON.stringify(j) }),
  updateJob: (id: string, patch: Partial<Pick<Job, "status" | "notes" | "description">>) =>
    request<Job>(`/jobs/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  deleteJob: (id: string) => request<void>(`/jobs/${id}`, { method: "DELETE" }),
  analyzeJob: (id: string) => request<Job>(`/jobs/${id}/analyze`, { method: "POST" }),
  draftCoverLetter: (id: string, extra = "") =>
    request<Job>(`/jobs/${id}/cover-letter`, {
      method: "POST",
      body: JSON.stringify({ extra }),
    }),
  interviewPrep: (id: string) =>
    request<{ text: string }>(`/jobs/${id}/interview-prep`, { method: "POST" }),
  listRecruiters: () => request<Recruiter[]>("/recruiters"),
  addRecruiter: (r: { name: string; company: string; email: string | null; notes: string }) =>
    request<Recruiter>("/recruiters", { method: "POST", body: JSON.stringify(r) }),
  deleteRecruiter: (id: string) =>
    request<void>(`/recruiters/${id}`, { method: "DELETE" }),

  authStatus: () => request<{ auth_enabled: boolean }>("/auth/status"),
  login: (password: string) =>
    request<{ token: string }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),

  draftReply: (platform: string, conversation: string, instructions: string) =>
    request<{ text: string }>("/communication/draft", {
      method: "POST",
      body: JSON.stringify({ platform, conversation, instructions }),
    }),
  summarize: (conversation: string) =>
    request<{ text: string }>("/communication/summarize", {
      method: "POST",
      body: JSON.stringify({ conversation }),
    }),
  requestEmailSend: (to: string, subject: string, body: string) =>
    request<ActionRequest>("/communication/email-request", {
      method: "POST",
      body: JSON.stringify({ to, subject, body }),
    }),

  listActions: (status?: string) =>
    request<ActionRequest[]>(`/actions${status ? `?status=${status}` : ""}`),
  approveAction: (id: string) =>
    request<ActionRequest>(`/actions/${id}/approve`, { method: "POST" }),
  rejectAction: (id: string, reason: string) =>
    request<ActionRequest>(`/actions/${id}/reject`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  getAudit: (id: string) => request<AuditEvent[]>(`/actions/${id}/audit`),
  createDemoAction: (message: string) =>
    request<ActionRequest>("/actions/demo", {
      method: "POST",
      body: JSON.stringify({ message }),
    }),

  listMemories: () => request<MemoryItem[]>("/memory"),
  addMemory: (m: Pick<MemoryItem, "title" | "content" | "kind">) =>
    request<MemoryItem>("/memory", { method: "POST", body: JSON.stringify(m) }),
  deleteMemory: (id: string) => request<void>(`/memory/${id}`, { method: "DELETE" }),
  searchMemories: (q: string) =>
    request<MemoryHit[]>(`/memory/search?q=${encodeURIComponent(q)}`),

  listConversations: () => request<Conversation[]>("/conversations"),
  createConversation: () => request<Conversation>("/conversations", { method: "POST" }),
  deleteConversation: (id: string) =>
    request<void>(`/conversations/${id}`, { method: "DELETE" }),
  listMessages: (id: string) => request<Message[]>(`/conversations/${id}/messages`),

  /**
   * Send a message and stream the reply. Calls `onChunk` for every piece of
   * text as the model generates it, so the UI can render words live.
   */
  /** Get her voice ready: the first use after a while takes seconds. */
  voiceWarm: () => request<void>("/voice/warm", { method: "POST" }),

  /** One thing he says in a call, and her answer as it is ready: see routers/voice.py. */
  async *voiceTurn(
    turn: { text?: string; audio_base64?: string; conversation_id: string },
    signal: AbortSignal,
  ): AsyncGenerator<VoiceItem> {
    const res = await fetch(`${API_URL}/voice/turn`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(turn),
      signal,
    });
    if (res.status === 401) goLogIn();
    if (!res.ok || !res.body) {
      const detail = await res.json().then((b) => b.detail).catch(() => null);
      throw new Error(typeof detail === "string" ? detail : `ARIA could not take the call (${res.status})`);
    }
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let rest = "";
    let done = false;
    for (;;) {
      const chunk = await reader.read();
      const lines = (rest + (chunk.value ?? "")).split("\n");
      rest = lines.pop()!;
      for (const line of lines) {
        const item = JSON.parse(line) as VoiceItem;
        done ||= item.done === true;
        yield item;
      }
      if (chunk.done) break;
    }
    if (!done) throw new Error("The line dropped before she finished.");
  },

  async sendMessage(
    conversationId: string,
    content: string,
    onChunk: (text: string) => void,
    spoken = false,
  ): Promise<void> {
    // This is the one call that cannot go through `request()` — it needs the
    // raw body to stream rather than a parsed one — so it has to repeat what
    // `request()` does. It previously repeated only the Content-Type, which
    // meant chat was the single unauthenticated call in the client: with
    // ARIA_PASSWORD set, every message came back 401 and the user was told
    // "API error 401" instead of being sent to the login page.
    const res = await fetch(`${API_URL}/conversations/${conversationId}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ content, spoken }),
    });
    if (res.status === 401) goLogIn();
    if (!res.ok || !res.body) throw new Error(`API error ${res.status}`);

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    // Read the response body chunk by chunk until the model finishes.
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      onChunk(decoder.decode(value, { stream: true }));
    }
  },

  getRecentEvents: (limit = 50, correlationId?: string) =>
    request<AriaLiveEvent[]>(
      `/events/recent?limit=${limit}${correlationId ? `&correlation_id=${encodeURIComponent(correlationId)}` : ""}`
    ),

  getJarvisExplanation: (identifier: string) =>
    request<JarvisExplanation>(`/events/explanation/${encodeURIComponent(identifier)}`),

  // Trading Supervisor endpoints
  getTradingOverview: () => request<TradingOverview>("/trading/overview"),
  getTradingIncidents: (status?: string) =>
    request<TradingIncident[]>(`/trading/incidents${status ? `?status=${status}` : ""}`),
  getTradingAudit: (limit = 50) =>
    request<TradingAuditEvent[]>(`/trading/audit?limit=${limit}`),
  keepBotStopped: (botId: string, on: boolean) =>
    request<{ bot_id: string; kept_stopped: boolean }>(`/trading/bots/${botId}/keep-stopped`, {
      method: "POST",
      body: JSON.stringify({ on }),
    }),
  dispatchTradingReport: (title = "On-Demand Report") =>
    request<{ status: string; outbound_id: string | null; report_preview: string }>(
      "/trading/reports/dispatch",
      {
        method: "POST",
        body: JSON.stringify({ title }),
      }
    ),
};

// Money and percentages arrive as text, so no digit is lost on the way.
export type TradingOverview = {
  as_of: string;
  combined: {
    equity_usd: string | null;
    opening_equity_usd: string;
    return_usd: string | null;
    return_pct: string | null;
    complete: boolean;
    missing: Record<string, string>;
    counted: string[];
    partial_equity_usd: string | null;
    partial_opening_usd: string;
  };
  bots: {
    bot_id: string;
    status: string;
    detail: string;
    observed_at: string;
    source_time: string | null;
    source_age_s: number | null;
    counts_toward_total: boolean;
    experiment_id: string | null;
    mode: string | null;
    execution_kind: string | null;
    market_data_kind: string | null;
    qualification_status: string | null;
    process_state: string | null;
    block_reason: string | null;
    warmup_state: string | null;
    problems: { code: string; severity: string; detail: string }[];
    official: {
      equity_usd: string | null;
      realized_pnl_net_usd: string | null;
      drawdown_pct: string | null;
      open_positions: number;
    } | null;
    rejections: Record<string, number>;
    restart: { enabled: boolean; kept_stopped: boolean };
  }[];
  poller: { running: boolean; last_run_at: string | null; last_error: string | null };
};

export type TradingIncident = {
  id: string;
  incident_number: string;
  bot_id: string;
  experiment_id: string | null;
  cause: string;
  severity: string;
  status: string;
  summary: string;
  detail: string;
  recovery_action: string | null;
  opened_at: string | null;
  acknowledged_at: string | null;
  resolved_at: string | null;
  created_at: string | null;
};

export type TradingAuditEvent = {
  id: string;
  event: string;
  action_request_id: string;
  detail: string;
  timestamp: string | null;
};

