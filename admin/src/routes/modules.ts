import type { EffectiveRole, Role } from "../api/types";
import type { IconName } from "../components/Icon";

// Who can do what. The server enforces the same ranks (app/deps.py); this list only drives
// the menu and the "What each role can do" table, so keep it in step with the API.
export const ROLE_INFO: Record<EffectiveRole, { label: string; summary: string }> = {
  super_admin: { label: "Super admin", summary: "Runs the whole platform: every organization, user and bot, plus the platform activity log." },
  org_admin: { label: "Organization admin", summary: "Everything in this organization: team members and roles, API keys, phone and WhatsApp numbers, outside data, audit log." },
  editor: { label: "Editor", summary: "Builds and publishes bots: templates, knowledge, lists and forms, actions, test chat and the website chat." },
  operator: { label: "Operator", summary: "Day-to-day work: answers chats that need a person, adds and edits records like bookings." },
  viewer: { label: "Viewer", summary: "Read only: reports and the team list." },
};

export const ROLES: Role[] = ["org_admin", "editor", "operator", "viewer"];
export const roleLabel = (r: string) => ROLE_INFO[r as EffectiveRole]?.label ?? r;

export interface NavItem { path: string; label: string; min: EffectiveRole; icon: IconName; end?: boolean }
export interface NavGroup { title: string | null; items: NavItem[]; needsOrg?: boolean; superOnly?: boolean }

// The menu follows the order a bot is built in: home → build → deploy (test, go live) → monitor (daily work).
export const NAV: NavGroup[] = [
  {
    title: null,
    items: [
      { path: "/overview", label: "Home", min: "viewer", icon: "home" },
    ],
  },
  {
    title: "Build",
    needsOrg: true,
    items: [
      { path: "/bots", label: "My bots", min: "editor", icon: "bot" },
      { path: "/knowledge", label: "Knowledge", min: "editor", icon: "book" },
      { path: "/entities", label: "Lists & forms", min: "editor", icon: "list" },
      { path: "/actions", label: "Bot actions", min: "editor", icon: "bolt" },
      { path: "/sequences", label: "Token numbers", min: "editor", icon: "hash" },
      { path: "/datasources", label: "Outside data", min: "editor", icon: "database" },
    ],
  },
  {
    title: "Deploy",
    needsOrg: true,
    items: [
      { path: "/playground", label: "Test chat", min: "editor", icon: "chat" },
      { path: "/channels", label: "Channels", min: "editor", icon: "plug" },
    ],
  },
  {
    title: "Monitor",
    needsOrg: true,
    items: [
      { path: "/conversations", label: "Conversations", min: "operator", icon: "inbox" },
      { path: "/data", label: "Records", min: "operator", icon: "table" },
      { path: "/analytics", label: "Reports", min: "viewer", icon: "chart" },
    ],
  },
  {
    title: "Organization",
    items: [
      { path: "/orgs", label: "Team & roles", min: "viewer", icon: "users" },
      { path: "/secrets", label: "API keys & secrets", min: "editor", icon: "key" },
      { path: "/audit", label: "Audit log", min: "org_admin", icon: "shield" },
    ],
  },
  {
    title: "Platform",
    superOnly: true,
    items: [
      { path: "/platform", label: "Overview", min: "super_admin", icon: "grid", end: true },
      { path: "/users", label: "All users", min: "super_admin", icon: "user" },
      { path: "/platform/orgs", label: "All organizations", min: "super_admin", icon: "building" },
      { path: "/platform/bots", label: "All bots", min: "super_admin", icon: "bot" },
      { path: "/platform/activity", label: "Activity log", min: "super_admin", icon: "activity" },
    ],
  },
];

// Rows of the "What each role can do" table: [what, lowest role that can].
export const ACCESS: [string, Role][] = [
  ["See reports and the team list", "viewer"],
  ["Answer chats that need a person", "operator"],
  ["See, add and edit records (bookings, applications…)", "operator"],
  ["Create bots from templates, edit knowledge, lists, forms and actions", "editor"],
  ["Test chat, publish a bot, website chat keys", "editor"],
  ["Make outbound phone calls", "editor"],
  ["Invite people and change their roles", "org_admin"],
  ["Add API keys and secrets", "org_admin"],
  ["Connect phone numbers, WhatsApp and outside databases", "org_admin"],
  ["Set data retention, read the audit log", "org_admin"],
];
