import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import "./index.css";
import { AuthProvider, useAuth } from "./lib/auth";
import AuditLog from "./pages/AuditLog";
import BotBuilder from "./pages/BotBuilder";
import Bots from "./pages/Bots";
import Channels from "./pages/Channels";
import Actions from "./pages/Actions";
import Account from "./pages/Account";
import Analytics from "./pages/Analytics";
import Conversations from "./pages/Conversations";
import DataSources from "./pages/DataSources";
import NewBot from "./pages/NewBot";
import NewOrg from "./pages/NewOrg";
import DataBrowser from "./pages/DataBrowser";
import Entities from "./pages/Entities";
import Knowledge from "./pages/Knowledge";
import Login from "./pages/Login";
import Signup from "./pages/Signup";
import Users from "./pages/Users";
import { PlatformActivity, PlatformBots, PlatformOrgs, PlatformOverview } from "./pages/Platform";
import Organizations from "./pages/Organizations";
import Overview from "./pages/Overview";
import Playground from "./pages/Playground";
import Secrets from "./pages/Secrets";
import { useBots } from "./api/hooks";
import TokenRules from "./pages/TokenRules";
import Layout from "./routes/Layout";

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: 1 } } });

// After sign-in: super admins on the platform overview, people without an organization on
// New organization, everyone else on Home (decisions 87, 91).
function Home() {
  const { me, orgId, can } = useAuth();
  const bots = useBots(orgId);
  if (me?.user.is_super_admin) return <Navigate to="/platform" replace />;
  // Right after sign-in the organization is picked a moment later (lib/auth): wait for it instead of
  // sending someone who already has one to New organization.
  if (!orgId) return me?.memberships.length ? null : <Navigate to="/orgs/new" replace />;
  if (can("editor") && bots.isLoading) return null;
  return <Navigate to={can("editor") && !bots.data?.items.length ? "/bots/new" : "/overview"} replace />;
}

function App() {
  const { me, loading } = useAuth();
  const { pathname } = useLocation();
  if (loading) return <div className="p-10 text-sm text-slate-500">Loading…</div>;
  if (!me) return pathname === "/signup" ? <Signup /> : <Login />;
  return (
    <Routes>
      {/* Full-screen, one step per page, outside the dashboard layout. */}
      <Route path="/bots/new" element={<NewBot />} />
      <Route path="/orgs/new" element={<NewOrg />} />
      <Route element={<Layout />}>
        <Route index element={<Home />} />
        <Route path="/overview" element={<Overview />} />
        <Route path="/orgs" element={<Organizations />} />
        <Route path="/secrets" element={<Secrets />} />
        <Route path="/audit" element={<AuditLog />} />
        <Route path="/bots" element={<Bots />} />
        <Route path="/bots/:botId" element={<BotBuilder />} />
        <Route path="/knowledge" element={<Knowledge />} />
        <Route path="/playground" element={<Playground />} />
        <Route path="/entities" element={<Entities />} />
        <Route path="/data" element={<DataBrowser />} />
        <Route path="/actions" element={<Actions />} />
        <Route path="/sequences" element={<TokenRules />} />
        <Route path="/channels" element={<Channels />} />
        <Route path="/conversations" element={<Conversations />} />
        <Route path="/analytics" element={<Analytics />} />
        <Route path="/datasources" element={<DataSources />} />
        <Route path="/templates" element={<Navigate to="/bots/new" replace />} />
        <Route path="/account" element={<Account />} />
        <Route path="/users" element={<Users />} />
        <Route path="/platform" element={<PlatformOverview />} />
        <Route path="/platform/orgs" element={<PlatformOrgs />} />
        <Route path="/platform/bots" element={<PlatformBots />} />
        <Route path="/platform/activity" element={<PlatformActivity />} />
        <Route path="*" element={<Home />} />
      </Route>
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <App />
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
