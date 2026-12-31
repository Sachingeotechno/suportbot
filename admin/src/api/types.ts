export type Role = "org_admin" | "editor" | "operator" | "viewer";
export type EffectiveRole = Role | "super_admin";

export interface User {
  id: string;
  email: string;
  full_name: string | null;
  is_super_admin: boolean;
  is_active: boolean;
  totp_enabled?: boolean;
}
export interface Membership {
  org_id: string;
  org_name: string;
  org_slug: string;
  role: Role;
  org_status?: "active" | "suspended";
}
export interface Me {
  user: User;
  memberships: Membership[];
}
export interface TokenPair {
  access_token: string;
  refresh_token: string;
  user: User;
}
export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  size: number;
}
export interface OrgUsage {
  month: string; tokens_in: number; tokens_out: number; used: number; replies: number; blocked: number;
  budget: number | null; remaining: number | null; exceeded: boolean;
}
export interface WebhookDelivery {
  id: string; bot_id: string | null; action_name: string | null; event: string; url: string;
  status: "pending" | "retrying" | "delivered" | "failed"; attempts: number; response_code: number | null;
  last_error: string | null; created_at: string; delivered_at: string | null; body: Record<string, unknown>;
}
export interface Org {
  id: string;
  name: string;
  slug: string;
  settings: Record<string, unknown>;
  status?: "active" | "suspended";
  created_at: string;
}
export interface Member {
  user_id: string;
  email: string;
  full_name: string | null;
  role: Role;
  is_active: boolean;
  temp_password?: string | null;
}
export interface Secret {
  id: string;
  name: string;
  kind: "llm_api_key" | "db_password" | "webhook_secret" | "api_token";
  created_at: string;
}
export interface AuditLog {
  id: number;
  user_id: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  diff: Record<string, unknown> | null;
  ip: string | null;
  created_at: string;
}

export interface QuickReply {
  label: string;
  text?: string | null;
}
export interface BotConfig {
  persona: string;
  avatar_url: string | null;
  system_prompt: string;
  greeting: Record<string, string>;
  quick_replies: QuickReply[];
  fallback_message: string;
  languages: ("en" | "hi" | "auto")[];
  tone: string;
  disclaimer: string;
  timezone: string;
  llm: { provider: "gemini" | "openai" | "anthropic" | "fake"; model: string; temperature: number; max_tokens: number; api_key_secret: string | null };
  embedding: { provider: "gemini" | "openai" | "fake"; model: string; api_key_secret: string | null };
  rag: { top_k: number; min_score: number; chunk_size: number; chunk_overlap: number };
  handoff: { enabled: boolean; business_hours: string | null; contact: string | null };
  voice?: VoiceSettings;
}
export interface Bot {
  id: string;
  name: string;
  slug: string;
  status: "draft" | "live" | "paused";
  draft_config: BotConfig;
  published_version_id: string | null;
  published_version: number | null;
  has_unpublished_changes: boolean;
  created_at: string;
  updated_at: string;
}
export interface BotVersion {
  id: string;
  version: number;
  published_by: string | null;
  published_at: string;
  is_live: boolean;
}
export interface KnowledgeSource {
  id: string;
  bot_id: string;
  kind: "file" | "url" | "qa";
  title: string;
  url: string | null;
  mime: string | null;
  size_bytes: number | null;
  status: "queued" | "processing" | "ready" | "failed";
  error: string | null;
  chunk_count: number;
  config: Record<string, string>;
  created_at: string;
  updated_at: string;
}
export interface Chunk {
  id: number;
  ord: number;
  content: string;
  metadata: Record<string, unknown>;
}
export interface SearchHit {
  chunk_id: number;
  source: string;
  score: number;
  vector_score: number | null;
  keyword_score: number | null;
  content: string;
}

// ---- phase 3: entities, records, actions -------------------------------------
export type FieldType =
  | "text" | "long_text" | "number" | "integer" | "boolean" | "date" | "time" | "datetime"
  | "phone" | "email" | "enum" | "reference" | "token" | "file";
export const FIELD_TYPES: FieldType[] = ["text", "long_text", "number", "integer", "boolean", "date", "time", "datetime", "phone", "email", "enum", "reference", "token", "file"];
export interface Validation {
  regex?: string; min?: number; max?: number; min_length?: number; max_length?: number;
  min_date?: string; max_date?: string; multiple?: boolean;
}
export interface EntityField {
  id: string;
  entity_id: string;
  key: string;
  label: Record<string, string>;
  type: FieldType;
  required: boolean;
  ask_prompt: Record<string, string> | null;
  validation: Validation;
  options: string[] | null;
  ref_entity_id: string | null;
  default_value: unknown;
  pii: boolean;
  visible_to_bot: boolean;
  ord: number;
}
export interface Entity {
  id: string;
  bot_id: string;
  key: string;
  label: Record<string, string>;
  description: string | null;
  display_field: string | null;
  bot_can_read: boolean;
  bot_can_create: boolean;
  bot_can_update_own: boolean;
  created_at: string;
  fields: EntityField[];
  record_count: number;
}
export interface RecordRow {
  id: string;
  entity_id: string;
  data: Record<string, unknown>;
  display: Record<string, string>;
  status: string | null;
  ref_code: string | null;
  created_via: string;
  created_at: string;
  updated_at: string;
}
export type ActionType = "composite" | "create_record" | "lookup_record" | "update_record_status" | "check_availability" | "external_query";
export interface Action {
  id: string;
  bot_id: string;
  name: string;
  type: ActionType;
  description: string;
  entity_id: string | null;
  data_source_id?: string | null;
  config: Record<string, any>;
  requires_confirmation: boolean;
  enabled: boolean;
}
export interface Template {
  key: string;
  name: string;
  description: string;
  entities: string[];
  actions: string[];
}

// ---- phase 4: channels -------------------------------------------------------
export interface WidgetSettings {
  title: string | null;
  subtitle: string | null;
  primary_color: string;
  position: "right" | "left";
  launcher_text: string;
  show_launcher_text: boolean;
  open_on_load: boolean;
}
export interface ApiKey {
  id: string;
  bot_id: string;
  prefix: string;
  kind: "public_widget" | "server";
  allowed_origins: string[] | null;
  revoked_at: string | null;
  created_at: string;
  key?: string;
}

// ---- phase 5: operations -----------------------------------------------------
export interface Contact { id: string; channel: string; name: string | null; phone: string | null; external_id: string | null }
export type ConvMode = "bot" | "human" | "closed";
export interface ConversationRow {
  id: string;
  bot_id: string;
  bot_name: string | null;
  channel: string;
  mode: ConvMode;
  outcome: string | null;
  assigned_to: string | null;
  handoff_reason: string | null;
  handoff_at: string | null;
  contact: Contact | null;
  started_at: string;
  last_message_at: string;
  last_message: { role: string; text: string } | null;
  message_count: number;
  waiting: boolean;
  /** All conversations of this person (same number or contact), any bot or channel. */
  conversation_count?: number;
  channels?: string[];
}
export interface ChatMessage {
  id: number;
  role: "user" | "assistant" | "tool" | "system" | "operator";
  text: string;
  created_at: string;
  citations: { n?: number; title?: string; url?: string }[];
  record: Record<string, any> | null;
  buttons: { label: string; payload: string }[];
  feedback: number | null;
  unanswered: boolean;
  author: string | null;
  tool_name?: string;
  tool_args?: Record<string, unknown>;
  tool_result?: Record<string, unknown>;
}
export interface ConversationDetail extends Omit<ConversationRow, "last_message" | "message_count" | "waiting"> {
  assigned_name: string | null;
  lang: string | null;
  messages: ChatMessage[];
  records: { id: string; entity: string; entity_label: string; ref_code: string | null; status: string | null; created_at: string }[];
  /** With /thread: every conversation of this person, oldest first (the last one is this conversation). */
  sessions?: { id: string; bot_name: string | null; channel: string; outcome: string | null; started_at: string; messages: ChatMessage[] }[];
}
export interface AnalyticsSummary {
  from: string; to: string; timezone: string;
  conversations: number; handoffs: number; bookings: number;
  resolution_rate: number | null; handoff_rate: number | null;
  user_messages: number; bot_replies: number; operator_replies: number;
  thumbs_up: number; thumbs_down: number; unanswered: number;
  tokens_in: number; tokens_out: number; avg_latency_ms: number | null;
  llm_model: string | null; llm_cost_usd: number | null;
}
export interface AnalyticsDay { day: string; conversations: number; bookings: number; handoffs: number; messages: number }
export interface UnansweredItem { message_id: number; conversation_id: string; question: string; reply: string; reason: "no_answer" | "thumbs_down"; created_at: string }
export interface DataSource {
  id: string;
  bot_id: string | null;
  name: string;
  kind: "postgres" | "rest";
  description: string | null;
  config: Record<string, any>;
  secret: string | null;
  created_at: string;
}
export interface WhatsAppChannel {
  configured: boolean;
  phone_number_id: string | null;
  access_token_secret: string | null;
  app_secret_secret: string | null;
  verify_token: string | null;
  enabled: boolean;
  webhook_path: string;
}

export interface VoiceSettings {
  enabled: boolean; model: string; voice_name: string | null; max_minutes: number; api_key_secret: string | null;
  greeting?: string | null; end_call?: boolean; caller_number?: "confirm" | "use"; silence_seconds?: number | null;
}
export const DEFAULT_VOICE: VoiceSettings = {
  enabled: false, model: "gemini-4-live", voice_name: null, max_minutes: 5, api_key_secret: null,
  greeting: null, end_call: false, caller_number: "confirm",
};

export type PhoneProvider = "twilio" | "plivo" | "smartping";
export type TransferType = "none" | "queue" | "external_number";
export interface PhoneChannel {
  configured: boolean;
  provider: PhoneProvider;
  account_sid: string | null;
  auth_id: string | null;
  api_base_url: string | null;
  transfer_type: TransferType;
  transfer_queue_id: string | null;
  transfer_number: string | null;
  stream_key: string | null;
  auth_token_secret: string | null;
  phone_number: string | null;
  sms_after_booking: boolean;
  public_url: string | null;
  enabled: boolean;
  webhook_path: string;
}

export interface PlatformUserOrg { org_id: string; org_name: string; org_slug: string; role: Role; bots: number }
export interface PlatformUser {
  id: string; email: string; full_name: string | null; is_active: boolean; is_super_admin: boolean; totp_enabled: boolean;
  created_at: string; last_login_at: string | null; signed_up_self: boolean; orgs: PlatformUserOrg[];
}
export interface PlatformUserDetail extends PlatformUser {
  activity: ActivityRow[];
}
export interface ActivityRow {
  id: number; created_at: string; action: string; user_id: string | null; actor_email: string | null; actor_name: string | null;
  actor_super: boolean; org_id: string | null; org_name: string | null; target_type: string | null; target_id: string | null;
  target_label: string | null; diff: Record<string, unknown> | null; ip: string | null;
}
export interface PlatformStats {
  users: number; blocked_users: number; orgs: number; suspended_orgs: number; bots: number; live_bots: number;
  signups_7d: number; logins_24h: number; failed_logins_24h: number; conversations_30d: number;
}
export interface PlatformOrg {
  id: string; name: string; slug: string; status: "active" | "suspended"; created_at: string; members: number; owners: string[];
  bots: number; live_bots: number; conversations_30d: number; tokens_month: number;
}
export interface PlatformBot {
  id: string; name: string; slug: string; status: "draft" | "live" | "paused"; published: boolean; org_id: string; org_name: string;
  org_status: "active" | "suspended"; created_at: string; updated_at: string; conversations_30d: number; last_conversation_at: string | null;
}
