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
import Templates from "./pages/Templates";
import DataBrowser from "./pages/DataBrowser";
import Entities from "./pages/Entities";
import Knowledge from "./pages/Knowledge";
import Login from "./pages/Login";
import Signup from "./pages/Signup";
import Users from "./pages/Users";
import { PlatformActivity, PlatformBots, PlatformOrgs, PlatformOverview } from "./pages/Platform";
import Organizations from "./pages/Organizations";
import Playground from "./pages/Playground";
import Secrets from "./pages/Secrets";
import TokenRules from "./pages/TokenRules";
import Layout from "./routes/Layout";

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: 1 } } });

// After sign-in: super admins start on the platform overview, everyone else on their bots.
function Home() {
  const { me } = useAuth();
  return <Navigate to={me?.user.is_super_admin ? "/platform" : "/bots"} replace />;
}

function App() {
  const { me, loading } = useAuth();
  const { pathname } = useLocation();
  if (loading) return <div className="p-10 text-sm text-slate-500">Loading…</div>;
  if (!me) return pathname === "/signup" ? <Signup /> : <Login />;
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Home />} />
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
        <Route path="/templates" element={<Templates />} />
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
