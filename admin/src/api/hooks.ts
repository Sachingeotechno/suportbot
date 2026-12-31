import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, currentOrg, tokens } from "./client";
import type { ActivityRow, PlatformBot, PlatformOrg, PlatformStats, PlatformUser, PlatformUserDetail, OrgUsage, WebhookDelivery, AnalyticsDay, AnalyticsSummary, ConversationDetail, ConversationRow, DataSource, UnansweredItem, WhatsAppChannel, PhoneChannel, PhoneProvider, TransferType, Action, ApiKey, Bot, BotConfig, BotVersion, Chunk, Entity, EntityField, KnowledgeSource, Me, Member, Org, Page, RecordRow, Role, SearchHit, Secret, Template, User, WidgetSettings } from "./types";

export const useMe = (enabled = true) =>
  useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me"), enabled, retry: false });

export const useOrgs = () =>
  useQuery({ queryKey: ["orgs"], queryFn: () => api<Page<Org>>("/orgs?size=100") });

export function useCreateOrg() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { name: string; slug: string }) => api<Org>("/orgs", { method: "POST", body: b }),
    // Returned so mutateAsync waits for the new membership before the caller switches to the org.
    onSuccess: () => Promise.all(["orgs", "me", "platform-orgs"].map((k) => qc.invalidateQueries({ queryKey: [k] }))),
  });
}

export const useMembers = (orgId: string | null) =>
  useQuery({
    queryKey: ["members", orgId],
    queryFn: () => api<Member[]>(`/orgs/${orgId}/members`),
    enabled: !!orgId,
  });

function useMemberMutation<V, R>(orgId: string | null, fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["members", orgId] }),
  });
}

export const useAddMember = (orgId: string | null) =>
  useMemberMutation(orgId, (b: { email: string; full_name?: string; role: Role; password?: string }) =>
    api<Member>(`/orgs/${orgId}/members`, { method: "POST", body: b }),
  );
export const useUpdateMember = (orgId: string | null) =>
  useMemberMutation(orgId, ({ userId, role }: { userId: string; role: Role }) =>
    api<Member>(`/orgs/${orgId}/members/${userId}`, { method: "PATCH", body: { role } }),
  );
export const useRemoveMember = (orgId: string | null) =>
  useMemberMutation(orgId, (userId: string) => api(`/orgs/${orgId}/members/${userId}`, { method: "DELETE" }));
export const useResetPassword = (orgId: string | null) =>
  useMutation({
    mutationFn: (userId: string) =>
      api<{ temp_password: string }>(`/orgs/${orgId}/members/${userId}/reset-password`, { method: "POST" }),
  });

export const useSecrets = (orgId: string | null) =>
  useQuery({ queryKey: ["secrets", orgId], queryFn: () => api<Secret[]>("/secrets", { org: true }), enabled: !!orgId });

export function useCreateSecret(orgId: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { name: string; kind: Secret["kind"]; value: string }) =>
      api<Secret>("/secrets", { method: "POST", body: b, org: true }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["secrets", orgId] }),
  });
}
export function useDeleteSecret(orgId: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api(`/secrets/${id}`, { method: "DELETE", org: true }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["secrets", orgId] }),
  });
}

export const useAuditLogs = (orgId: string | null, page: number) =>
  useQuery({
    queryKey: ["audit", orgId, page],
    queryFn: () => api<Page<ActivityRow>>(`/audit-logs?page=${page}&size=50`, { org: true }),
    enabled: !!orgId,
  });

// ---- bots ------------------------------------------------------------------
export const useBots = (orgId: string | null) =>
  useQuery({ queryKey: ["bots", orgId], queryFn: () => api<Page<Bot>>("/bots?size=100", { org: true }), enabled: !!orgId });

export const useBot = (botId: string | undefined) =>
  useQuery({ queryKey: ["bot", botId], queryFn: () => api<Bot>(`/bots/${botId}`, { org: true }), enabled: !!botId });

export const useBotVersions = (botId: string | undefined) =>
  useQuery({ queryKey: ["bot-versions", botId], queryFn: () => api<BotVersion[]>(`/bots/${botId}/versions`, { org: true }), enabled: !!botId });

function useBotMutation<V, R>(fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["bots"] });
      qc.invalidateQueries({ queryKey: ["bot"] });
      qc.invalidateQueries({ queryKey: ["bot-versions"] });
      qc.invalidateQueries({ queryKey: ["knowledge"] });
    },
  });
}

export const useCreateBot = () =>
  useBotMutation((b: { name: string; slug: string }) => api<Bot>("/bots", { method: "POST", body: b, org: true }));
export const useUpdateBot = (botId: string) =>
  useBotMutation((b: { name?: string; slug?: string; status?: Bot["status"]; config?: Partial<BotConfig> }) =>
    api<Bot>(`/bots/${botId}`, { method: "PATCH", body: b, org: true }),
  );
export const useDeleteBot = () => useBotMutation((botId: string) => api(`/bots/${botId}`, { method: "DELETE", org: true }));
export const usePublishBot = (botId: string) =>
  useBotMutation(() => api<BotVersion>(`/bots/${botId}/publish`, { method: "POST", org: true }));
export const useRollbackBot = (botId: string) =>
  useBotMutation((version: number) => api<BotVersion>(`/bots/${botId}/versions/${version}/rollback`, { method: "POST", org: true }));

// ---- knowledge -------------------------------------------------------------
export const useKnowledge = (botId: string | null) =>
  useQuery({
    queryKey: ["knowledge", botId],
    queryFn: () => api<KnowledgeSource[]>(`/bots/${botId}/knowledge`, { org: true }),
    enabled: !!botId,
    // Poll while anything is still being indexed.
    refetchInterval: (q) => (q.state.data?.some((s) => s.status === "queued" || s.status === "processing") ? 2000 : false),
  });

function useKnowledgeMutation<V, R>(botId: string | null, fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSuccess: () => qc.invalidateQueries({ queryKey: ["knowledge", botId] }) });
}

export const useAddSource = (botId: string | null) =>
  useKnowledgeMutation(botId, (form: FormData) => api<KnowledgeSource>(`/bots/${botId}/knowledge`, { method: "POST", form, org: true }));
export const useDeleteSource = (botId: string | null) =>
  useKnowledgeMutation(botId, (id: string) => api(`/knowledge/${id}`, { method: "DELETE", org: true }));
export const useReindexSource = (botId: string | null) =>
  useKnowledgeMutation(botId, (id: string) => api<KnowledgeSource>(`/knowledge/${id}/reindex`, { method: "POST", org: true }));
export const useChunks = (sourceId: string | null) =>
  useQuery({ queryKey: ["chunks", sourceId], queryFn: () => api<Chunk[]>(`/knowledge/${sourceId}/chunks`, { org: true }), enabled: !!sourceId });
export const useTestSearch = (botId: string | null) =>
  useMutation({ mutationFn: (query: string) => api<SearchHit[]>(`/bots/${botId}/knowledge/search`, { method: "POST", body: { query }, org: true }) });

// ---- entities / records / actions (phase 3) ----------------------------------
function useInvalidate(keys: string[][]) {
  const qc = useQueryClient();
  return () => keys.forEach((k) => qc.invalidateQueries({ queryKey: k }));
}

export const useEntities = (botId: string | null) =>
  useQuery({ queryKey: ["entities", botId], queryFn: () => api<Entity[]>(`/bots/${botId}/entities`, { org: true }), enabled: !!botId });

function useEntityMutation<V, R>(fn: (v: V) => Promise<R>) {
  const inv = useInvalidate([["entities"], ["records"], ["bots"], ["bot"]]);
  return useMutation({ mutationFn: fn, onSuccess: inv });
}
export const useCreateEntity = (botId: string | null) =>
  useEntityMutation((b: Omit<Partial<Entity>, "fields"> & { fields?: Partial<EntityField>[] }) => api<Entity>(`/bots/${botId}/entities`, { method: "POST", body: b, org: true }));
export const useUpdateEntity = () =>
  useEntityMutation(({ id, ...b }: Partial<Entity> & { id: string }) => api<Entity>(`/entities/${id}`, { method: "PATCH", body: b, org: true }));
export const useDeleteEntity = () => useEntityMutation((id: string) => api(`/entities/${id}`, { method: "DELETE", org: true }));
export const useAddField = () =>
  useEntityMutation(({ entityId, ...b }: Partial<EntityField> & { entityId: string }) => api<EntityField>(`/entities/${entityId}/fields`, { method: "POST", body: b, org: true }));
export const useUpdateField = () =>
  useEntityMutation(({ id, ...b }: Partial<EntityField> & { id: string }) => api<EntityField>(`/fields/${id}`, { method: "PATCH", body: b, org: true }));
export const useDeleteField = () => useEntityMutation((id: string) => api(`/fields/${id}`, { method: "DELETE", org: true }));
export const useReorderFields = () =>
  useEntityMutation(({ entityId, field_ids }: { entityId: string; field_ids: string[] }) =>
    api<Entity>(`/entities/${entityId}/fields/reorder`, { method: "POST", body: { field_ids }, org: true }));

export const useRecords = (entityId: string | null, params: Record<string, string>, page: number) =>
  useQuery({
    queryKey: ["records", entityId, params, page],
    queryFn: () => {
      const qs = new URLSearchParams({ ...Object.fromEntries(Object.entries(params).filter(([, v]) => v)), page: String(page), size: "50" });
      return api<Page<RecordRow>>(`/entities/${entityId}/records?${qs}`, { org: true });
    },
    enabled: !!entityId,
  });
export const useSaveRecord = () =>
  useEntityMutation(({ entityId, id, data }: { entityId: string; id?: string; data: Record<string, unknown> }) =>
    id ? api<RecordRow>(`/records/${id}`, { method: "PATCH", body: { data }, org: true })
       : api<RecordRow>(`/entities/${entityId}/records`, { method: "POST", body: { data }, org: true }));
export const useDeleteRecord = () => useEntityMutation((id: string) => api(`/records/${id}`, { method: "DELETE", org: true }));
export const useImportRecords = () =>
  useEntityMutation(({ entityId, form }: { entityId: string; form: FormData }) =>
    api<{ created: number; errors: { row: number; errors: Record<string, string> }[]; dry_run: boolean }>(`/entities/${entityId}/import`, { method: "POST", form, org: true }));

export const useActions = (botId: string | null) =>
  useQuery({ queryKey: ["actions", botId], queryFn: () => api<Action[]>(`/bots/${botId}/actions`, { org: true }), enabled: !!botId });
function useActionMutation<V, R>(fn: (v: V) => Promise<R>) {
  const inv = useInvalidate([["actions"], ["bots"], ["bot"]]);
  return useMutation({ mutationFn: fn, onSuccess: inv });
}
export const useCreateAction = (botId: string | null) =>
  useActionMutation((b: Partial<Action>) => api<Action>(`/bots/${botId}/actions`, { method: "POST", body: b, org: true }));
export const useUpdateAction = () =>
  useActionMutation(({ id, ...b }: Partial<Action> & { id: string }) => api<Action>(`/actions/${id}`, { method: "PATCH", body: b, org: true }));
export const useDeleteAction = () => useActionMutation((id: string) => api(`/actions/${id}`, { method: "DELETE", org: true }));
export const useTestAction = () =>
  useMutation({ mutationFn: ({ id, args, dry_run }: { id: string; args: Record<string, unknown>; dry_run: boolean }) =>
    api<Record<string, any>>(`/actions/${id}/test`, { method: "POST", body: { args, dry_run }, org: true }) });

export const useTemplates = (orgId: string | null) =>
  useQuery({ queryKey: ["templates"], queryFn: () => api<Template[]>("/bots/templates", { org: true }), enabled: !!orgId });
export const useCreateFromTemplate = () =>
  useBotMutation(({ key, ...b }: { key: string; name?: string; slug?: string; sample_data?: boolean; config?: Record<string, unknown> }) =>
    api<Bot>(`/bots/from-template/${key}`, { method: "POST", body: b, org: true }));

/** Download a file from an authenticated GET (exports). */
export async function downloadFile(path: string, filename: string) {
  const res = await fetch(`/api/admin${path}`, { headers: { Authorization: `Bearer ${tokens.access}`, "X-Org-Id": currentOrg.get() ?? "" } });
  if (!res.ok) {
    const e = (await res.json().catch(() => ({})))?.error ?? {};
    throw new Error(e.message ?? res.statusText);
  }
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

// ---- channels (phase 4) --------------------------------------------------------
export const useWidget = (botId: string | null) =>
  useQuery({ queryKey: ["widget", botId], queryFn: () => api<WidgetSettings>(`/bots/${botId}/widget`, { org: true }), enabled: !!botId });
export function useUpdateWidget(botId: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: Partial<WidgetSettings>) => api<WidgetSettings>(`/bots/${botId}/widget`, { method: "PATCH", body: b, org: true }),
    onSuccess: (w) => qc.setQueryData(["widget", botId], w),
  });
}
export const useApiKeys = (botId: string | null) =>
  useQuery({ queryKey: ["api-keys", botId], queryFn: () => api<ApiKey[]>(`/bots/${botId}/api-keys`, { org: true }), enabled: !!botId });
function useKeyMutation<V, R>(fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSuccess: () => qc.invalidateQueries({ queryKey: ["api-keys"] }) });
}
export const useCreateKey = (botId: string | null) =>
  useKeyMutation((b: { kind: ApiKey["kind"]; allowed_origins: string[] }) => api<ApiKey>(`/bots/${botId}/api-keys`, { method: "POST", body: b, org: true }));
export const useUpdateKey = () =>
  useKeyMutation(({ id, allowed_origins }: { id: string; allowed_origins: string[] }) =>
    api<ApiKey>(`/api-keys/${id}`, { method: "PATCH", body: { allowed_origins }, org: true }));
export const useRevokeKey = () => useKeyMutation((id: string) => api(`/api-keys/${id}`, { method: "DELETE", org: true }));

// ---- phase 5: conversations, analytics, data sources, WhatsApp, import/export ----
export const useConversations = (orgId: string | null, params: Record<string, string>, page: number) =>
  useQuery({
    queryKey: ["conversations", orgId, params, page],
    queryFn: () => {
      const qs = new URLSearchParams({ ...Object.fromEntries(Object.entries(params).filter(([, v]) => v)), page: String(page), size: "30" });
      return api<Page<ConversationRow>>(`/conversations?${qs}`, { org: true });
    },
    enabled: !!orgId,
  });
export const useConversation = (id: string | null) =>
  useQuery({ queryKey: ["conversation", id], queryFn: () => api<ConversationDetail>(`/conversations/${id}`, { org: true }), enabled: !!id });
/** The person's whole history: this conversation plus their earlier ones (same number or contact). */
export const useThread = (id: string | null) =>
  useQuery({ queryKey: ["conversation", id, "thread"], queryFn: () => api<ConversationDetail>(`/conversations/${id}/thread`, { org: true }), enabled: !!id });
export const useWaiting = (orgId: string | null, enabled: boolean) =>
  useQuery({ queryKey: ["waiting", orgId], queryFn: () => api<{ waiting: number }>("/conversations/waiting", { org: true }), enabled: !!orgId && enabled, refetchInterval: 60_000 });
function useConvMutation<V, R>(fn: (v: V) => Promise<R>) {
  const inv = useInvalidate([["conversations"], ["conversation"], ["waiting"]]);
  return useMutation({ mutationFn: fn, onSuccess: inv });
}
export const useTakeover = () => useConvMutation((id: string) => api<ConversationDetail>(`/conversations/${id}/takeover`, { method: "POST", org: true }));
export const useRelease = () => useConvMutation((id: string) => api<ConversationDetail>(`/conversations/${id}/release`, { method: "POST", org: true }));
export const useOperatorReply = () =>
  useConvMutation(({ id, text }: { id: string; text: string }) => api(`/conversations/${id}/messages`, { method: "POST", body: { text }, org: true }));

const range = (from: string, to: string) => new URLSearchParams(Object.entries({ from, to }).filter(([, v]) => v)).toString();
export const useAnalyticsSummary = (botId: string | null, from: string, to: string) =>
  useQuery({ queryKey: ["analytics", "summary", botId, from, to], queryFn: () => api<AnalyticsSummary>(`/bots/${botId}/analytics/summary?${range(from, to)}`, { org: true }), enabled: !!botId });
export const useAnalyticsDays = (botId: string | null, from: string, to: string) =>
  useQuery({ queryKey: ["analytics", "days", botId, from, to], queryFn: () => api<{ days: AnalyticsDay[]; timezone: string }>(`/bots/${botId}/analytics/timeseries?${range(from, to)}`, { org: true }), enabled: !!botId });
export const useTopQuestions = (botId: string | null, from: string, to: string) =>
  useQuery({ queryKey: ["analytics", "top", botId, from, to], queryFn: () => api<{ question: string; count: number }[]>(`/bots/${botId}/analytics/top-questions?${range(from, to)}`, { org: true }), enabled: !!botId });
export const useUnanswered = (botId: string | null, page: number) =>
  useQuery({ queryKey: ["analytics", "unanswered", botId, page], queryFn: () => api<Page<UnansweredItem>>(`/bots/${botId}/analytics/unanswered?page=${page}&size=20`, { org: true }), enabled: !!botId });
function useAnalyticsMutation<V, R>(fn: (v: V) => Promise<R>) {
  const inv = useInvalidate([["analytics"], ["knowledge"]]);
  return useMutation({ mutationFn: fn, onSuccess: inv });
}
export const useAnswerUnanswered = (botId: string | null) =>
  useAnalyticsMutation(({ id, question, answer }: { id: number; question: string; answer: string }) =>
    api(`/bots/${botId}/analytics/unanswered/${id}/answer`, { method: "POST", body: { question, answer }, org: true }));
export const useDismissUnanswered = (botId: string | null) =>
  useAnalyticsMutation((id: number) => api(`/bots/${botId}/analytics/unanswered/${id}/dismiss`, { method: "POST", org: true }));

export const useDataSources = (botId: string | null) =>
  useQuery({ queryKey: ["datasources", botId], queryFn: () => api<DataSource[]>(`/bots/${botId}/datasources`, { org: true }), enabled: !!botId });
function useDsMutation<V, R>(fn: (v: V) => Promise<R>) {
  const inv = useInvalidate([["datasources"]]);
  return useMutation({ mutationFn: fn, onSuccess: inv });
}
export const useCreateDataSource = (botId: string | null) =>
  useDsMutation((b: Partial<DataSource>) => api<DataSource>(`/bots/${botId}/datasources`, { method: "POST", body: b, org: true }));
export const useUpdateDataSource = () =>
  useDsMutation(({ id, ...b }: Partial<DataSource> & { id: string }) => api<DataSource>(`/datasources/${id}`, { method: "PATCH", body: b, org: true }));
export const useDeleteDataSource = () => useDsMutation((id: string) => api(`/datasources/${id}`, { method: "DELETE", org: true }));
export const useTestDataSource = () =>
  useMutation({ mutationFn: (id: string) => api<{ ok: boolean; message: string }>(`/datasources/${id}/test`, { method: "POST", org: true }) });

export const useWhatsApp = (botId: string | null) =>
  useQuery({ queryKey: ["whatsapp", botId], queryFn: () => api<WhatsAppChannel>(`/bots/${botId}/channels/whatsapp`, { org: true }), enabled: !!botId });
export function useSaveWhatsApp(botId: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { phone_number_id: string; access_token_secret: string; app_secret_secret: string; enabled: boolean }) =>
      api<WhatsAppChannel>(`/bots/${botId}/channels/whatsapp`, { method: "PUT", body: b, org: true }),
    onSuccess: (w) => qc.setQueryData(["whatsapp", botId], w),
  });
}
export function useRemoveWhatsApp(botId: string | null) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: () => api(`/bots/${botId}/channels/whatsapp`, { method: "DELETE", org: true }), onSuccess: () => qc.invalidateQueries({ queryKey: ["whatsapp", botId] }) });
}
export const useImportBot = () =>
  useBotMutation((b: { data: unknown; name?: string; slug?: string; sample_data?: boolean }) =>
    api<{ bot: Bot; notes: string[] }>("/bots/import", { method: "POST", body: b, org: true }));

// ---- phase 6: account security, org limits, webhook log ------------------------
export const useTotpSetup = () =>
  useMutation({ mutationFn: () => api<{ secret: string; otpauth_uri: string }>("/auth/me/totp/setup", { method: "POST" }) });
export function useTotpEnable() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (code: string) => api("/auth/me/totp/enable", { method: "POST", body: { code } }),
                       onSuccess: () => qc.invalidateQueries({ queryKey: ["me"] }) });
}
export function useTotpDisable() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (b: { password: string; code: string }) => api("/auth/me/totp/disable", { method: "POST", body: b }),
                       onSuccess: () => qc.invalidateQueries({ queryKey: ["me"] }) });
}
export const useChangePassword = () =>
  useMutation({ mutationFn: (b: { current_password: string; new_password: string }) => api("/auth/me/password", { method: "POST", body: b }) });
export const useResetTotp = (orgId: string | null) =>
  useMutation({ mutationFn: (userId: string) => api(`/orgs/${orgId}/members/${userId}/reset-2fa`, { method: "POST" }) });

export const useOrg = (orgId: string | null) =>
  useQuery({ queryKey: ["org", orgId], queryFn: () => api<Org>(`/orgs/${orgId}`), enabled: !!orgId });
export const useOrgUsage = (orgId: string | null) =>
  useQuery({ queryKey: ["org-usage", orgId], queryFn: () => api<OrgUsage>(`/orgs/${orgId}/usage`), enabled: !!orgId });
export function useUpdateOrgSettings(orgId: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (settings: Record<string, unknown>) => api<Org>(`/orgs/${orgId}`, { method: "PATCH", body: { settings } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["org", orgId] }); qc.invalidateQueries({ queryKey: ["org-usage", orgId] }); },
  });
}

export const useWebhookDeliveries = (botId: string | null, status: string, page: number) =>
  useQuery({
    queryKey: ["webhooks", botId, status, page],
    queryFn: () => api<Page<WebhookDelivery>>(`/bots/${botId}/webhook-deliveries?page=${page}&size=20${status ? `&status=${status}` : ""}`, { org: true }),
    enabled: !!botId,
  });
export function useRetryDelivery() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (id: string) => api(`/webhook-deliveries/${id}/retry`, { method: "POST", org: true }),
                       onSuccess: () => qc.invalidateQueries({ queryKey: ["webhooks"] }) });
}

// ---- phone calls through Twilio (decision 74) or Plivo (decision 78) ----
export const usePhone = (botId: string | null) =>
  useQuery({ queryKey: ["phone", botId], queryFn: () => api<PhoneChannel>(`/bots/${botId}/channels/phone`, { org: true }), enabled: !!botId });
export function useSavePhone(botId: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { provider: PhoneProvider; account_sid: string | null; auth_id: string | null; auth_token_secret: string | null; phone_number: string;
                      sms_after_booking: boolean; public_url: string | null; api_base_url: string | null; transfer_type: TransferType;
                      transfer_queue_id: string | null; transfer_number: string | null; rotate_stream_key?: boolean; enabled: boolean }) =>
      api<PhoneChannel>(`/bots/${botId}/channels/phone`, { method: "PUT", body: b, org: true }),
    onSuccess: (d) => qc.setQueryData(["phone", botId], d),
  });
}
export function useRemovePhone(botId: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api(`/bots/${botId}/channels/phone`, { method: "DELETE", org: true }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["phone", botId] }),
  });
}

export function useOutboundCall(botId: string | null) {
  return useMutation({
    mutationFn: (b: { phone_number: string; name: string | null; purpose: string | null }) =>
      api<{ status: string; to: string }>(`/bots/${botId}/channels/phone/call`, { method: "POST", body: b, org: true }),
  });
}

// ---- Super admin: every user on the platform -------------------------------------
export const usePlatformUsers = (q: string, page: number) =>
  useQuery({
    queryKey: ["platform-users", q, page],
    queryFn: () => api<Page<PlatformUser>>(`/users?size=50&page=${page}${q ? `&q=${encodeURIComponent(q)}` : ""}`),
    placeholderData: (prev) => prev,
  });

export const usePlatformUser = (id: string | null) =>
  useQuery({ queryKey: ["platform-user", id], queryFn: () => api<PlatformUserDetail>(`/users/${id}`), enabled: !!id });

export function useSetUserActive() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, is_active }: { id: string; is_active: boolean }) => api<PlatformUser>(`/users/${id}`, { method: "PATCH", body: { is_active } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["platform-users"] });
      qc.invalidateQueries({ queryKey: ["platform-user"] });
    },
  });
}

/** Your own name or email (a new email needs the current password). */
export function useUpdateMe() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { full_name?: string; email?: string; current_password?: string }) => api<User>("/auth/me", { method: "PATCH", body: b }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me"] }),
  });
}

/** Super admin: correct a user's name or email. */
export function useUpdateUser() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...b }: { id: string; full_name?: string; email?: string }) => api<PlatformUser>(`/users/${id}`, { method: "PATCH", body: b }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["platform-users"] });
      qc.invalidateQueries({ queryKey: ["platform-user"] });
    },
  });
}

/** Super admin: new temporary password for a user (shown once). */
export const useResetUserPassword = () =>
  useMutation({ mutationFn: (id: string) => api<{ temp_password: string }>(`/users/${id}/reset-password`, { method: "POST" }) });

// ---- platform console (super admins) ---------------------------------------
const qs = (o: Record<string, string | number | boolean | null | undefined>) =>
  Object.entries(o).filter(([, v]) => v !== "" && v != null && v !== false).map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&");

export const usePlatformStats = () => useQuery({ queryKey: ["platform-stats"], queryFn: () => api<PlatformStats>("/platform/stats") });

export const usePlatformOrgs = (q: string, status: string, page: number) =>
  useQuery({
    queryKey: ["platform-orgs", q, status, page],
    queryFn: () => api<Page<PlatformOrg>>(`/platform/orgs?${qs({ q, status, page, size: 50 })}`),
    placeholderData: (prev) => prev,
  });

export const usePlatformBots = (q: string, status: string, page: number) =>
  useQuery({
    queryKey: ["platform-bots", q, status, page],
    queryFn: () => api<Page<PlatformBot>>(`/platform/bots?${qs({ q, status, page, size: 50 })}`),
    placeholderData: (prev) => prev,
  });

export interface ActivityFilter { q?: string; category?: string; failed?: boolean; days?: number | null; user_id?: string; org_id?: string }
export const usePlatformActivity = (f: ActivityFilter, page: number, size = 50) =>
  useQuery({
    queryKey: ["platform-activity", f, page, size],
    queryFn: () => api<Page<ActivityRow>>(`/platform/activity?${qs({ ...f, page, size })}`),
    placeholderData: (prev) => prev,
  });

function usePlatformMutation<V, R>(fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      for (const k of ["platform-orgs", "platform-bots", "platform-stats", "platform-activity", "platform-users", "orgs", "bots"])
        qc.invalidateQueries({ queryKey: [k] });
    },
  });
}
export const useSetOrgStatus = () =>
  usePlatformMutation(({ id, status }: { id: string; status: "active" | "suspended" }) =>
    api<PlatformOrg>(`/platform/orgs/${id}`, { method: "PATCH", body: { status } }));
export const useDeleteOrg = () =>
  usePlatformMutation(({ id, confirm }: { id: string; confirm: string }) =>
    api<void>(`/platform/orgs/${id}?confirm=${encodeURIComponent(confirm)}`, { method: "DELETE" }));
export const useSetBotStatus = () =>
  usePlatformMutation(({ id, status }: { id: string; status: "live" | "paused" }) =>
    api<PlatformBot>(`/platform/bots/${id}`, { method: "PATCH", body: { status } }));
