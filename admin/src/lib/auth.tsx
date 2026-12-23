import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, currentOrg, setOnUnauthorized, tokens } from "../api/client";
import { useMe } from "../api/hooks";
import type { EffectiveRole, Me, TokenPair } from "../api/types";

const RANK: Record<EffectiveRole, number> = { viewer: 1, operator: 2, editor: 3, org_admin: 4, super_admin: 5 };

interface AuthState {
  me: Me | undefined;
  loading: boolean;
  orgId: string | null;
  role: EffectiveRole | null;
  can: (min: EffectiveRole) => boolean;
  setOrgId: (id: string | null) => void;
  login: (email: string, password: string, totpCode?: string) => Promise<void>;
  signup: (body: SignupBody) => Promise<SignupResult>;
  logout: () => Promise<void>;
}

export interface SignupBody {
  full_name: string; email: string; password: string; org_name: string; bot_name: string; template: string | null;
}
export type SignupResult = TokenPair & { org_id: string; bot_id: string };

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [hasToken, setHasToken] = useState(!!tokens.access);
  const [orgId, setOrg] = useState<string | null>(currentOrg.get());
  const meQ = useMe(hasToken);

  useEffect(() => {
    setOnUnauthorized(() => setHasToken(false));
  }, []);

  const setOrgId = useCallback(
    (id: string | null) => {
      currentOrg.set(id);
      setOrg(id);
      // Org-scoped data must never leak across a switch.
      qc.removeQueries({ predicate: (q) => !["me", "orgs"].includes(q.queryKey[0] as string) });
    },
    [qc],
  );

  // Default to the first membership when nothing (or something stale) is selected.
  const me = hasToken ? meQ.data : undefined;
  useEffect(() => {
    if (!me || me.user.is_super_admin) return;
    if (!orgId || !me.memberships.some((m) => m.org_id === orgId)) {
      const active = me.memberships.find((m) => m.org_status !== "suspended") ?? me.memberships[0];
      setOrgId(active?.org_id ?? null);
    }
  }, [me, orgId, setOrgId]);

  const role: EffectiveRole | null = useMemo(() => {
    if (!me || !orgId) return null;
    if (me.user.is_super_admin) return "super_admin";
    return me.memberships.find((m) => m.org_id === orgId)?.role ?? null;
  }, [me, orgId]);

  const value: AuthState = {
    me,
    loading: hasToken && meQ.isLoading,
    orgId,
    role,
    can: (min) => !!role && RANK[role] >= RANK[min],
    setOrgId,
    login: async (email, password, totpCode) => {
      const t = await api<TokenPair>("/auth/login", { method: "POST", body: { email, password, ...(totpCode ? { totp_code: totpCode } : {}) } });
      tokens.set(t.access_token, t.refresh_token);
      setHasToken(true);
      await qc.invalidateQueries({ queryKey: ["me"] });
    },
    signup: async (body) => {
      const t = await api<SignupResult>("/auth/signup", { method: "POST", body });
      tokens.set(t.access_token, t.refresh_token);
      setOrgId(t.org_id);
      setHasToken(true);
      await qc.invalidateQueries({ queryKey: ["me"] });
      return t;
    },
    logout: async () => {
      const rt = tokens.refresh;
      if (rt) await api("/auth/logout", { method: "POST", body: { refresh_token: rt } }).catch(() => {});
      tokens.clear();
      currentOrg.set(null);
      setOrg(null);
      setHasToken(false);
      qc.clear();
    },
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}
