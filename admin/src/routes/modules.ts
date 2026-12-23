// The 12 admin modules from design §5, with the build phase that delivers each.
export const MODULES = [
  { path: "/orgs", label: "Organizations & users", phase: 1, min: "viewer" },
  { path: "/templates", label: "Templates", phase: 5, min: "editor" },
  { path: "/bots", label: "Bot builder", phase: 2, min: "editor" },
  { path: "/knowledge", label: "Knowledge base", phase: 2, min: "editor" },
  { path: "/entities", label: "Lists & forms", phase: 3, min: "editor" },
  { path: "/data", label: "Data browser", phase: 3, min: "operator" },
  { path: "/actions", label: "Bot actions", phase: 3, min: "editor" },
  { path: "/datasources", label: "Data sources", phase: 5, min: "editor" },
  { path: "/sequences", label: "Token rules", phase: 3, min: "editor" },
  { path: "/playground", label: "Playground", phase: 2, min: "editor" },
  { path: "/conversations", label: "Conversations", phase: 5, min: "operator" },
  { path: "/analytics", label: "Analytics", phase: 5, min: "viewer" },
  { path: "/channels", label: "Channels", phase: 4, min: "editor" },
] as const;

export const SETTINGS = [
  { path: "/secrets", label: "Secrets", min: "editor" },
  { path: "/audit", label: "Audit log", min: "org_admin" },
] as const;
