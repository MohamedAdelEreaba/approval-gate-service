// Shapes returned by the FastAPI JSON API. Field names mirror the backend DTOs
// (camelCase) so services can pass responses straight through.

export type RunStatus = 'pending' | 'approved' | 'rejected' | 'expired' | 'canceled';

export interface Me {
  username: string;
  displayName: string;
  email: string;
  authSource: string;
  roles: string[];
  groups: string[];
  role: string;            // display label only — never used for a decision
  permissions: string[];   // the whole basis of what the UI shows
}

/** Mirrors app/permissions.py. Every guard and every button checks one of these. */
export const P = {
  QUEUE_VIEW: 'queue.view',
  RUN_VIEW_ALL: 'run.view_all',
  RUN_APPROVE: 'run.approve',
  RUN_CANCEL: 'run.cancel',
  RUN_RETRY_ANY: 'run.callback.retry',
  RUN_RETRY_OWN: 'run.callback.retry.own',
  POLICY_MANAGE: 'policy.manage',
  USER_MANAGE: 'user.manage',
  ROLE_MANAGE: 'role.manage',
  GROUP_MANAGE: 'group.manage',
  AUDIT_VIEW: 'audit.view',
  DASHBOARD_VIEW: 'dashboard.view',
  DELEGATION_USE: 'delegation.use',
  I18N_MANAGE: 'i18n.manage',
  SETTINGS_MANAGE: 'settings.manage',
  FREEZE_MANAGE: 'freeze.manage',
  SYSTEM_BACKUP: 'system.backup',
} as const;

export interface PermissionInfo {
  key: string;
  group: string;
  description: string;
}

export interface AuthConfig {
  localEnabled: boolean;
  keycloakEnabled: boolean;
  authMode: string;
  seedDemo: boolean;
  keycloakLoginUrl: string | null;
  environments: string[];
  queueMode: string;
  forgotPasswordEnabled?: boolean;
}

export interface Approval {
  by: string;
  note: string;
  at: string | null;
}

export interface RunStage {
  order: number;
  name: string;
  role: string;
  minApprovals: number;
  status: string;
  instructions: string;
  approvals: Approval[];
}

export interface Run {
  id: number;
  externalKey: string;
  pipeline: string;
  repo: string;
  buildId: string;
  runUrl: string;
  branch: string;
  environment: string;
  triggeredBy: string;
  status: RunStatus;
  policy: string;
  policyKey: string;
  stagesCleared: number;
  stagesTotal: number;
  currentStage: string | null;
  currentStageRole: string | null;
  approvalsOutstanding: number;
  requestedAt: string | null;
  expiresAt: string | null;
  completedAt: string | null;
  queuePosition: number;
  actionable: boolean;
  callbackState: string;
  callbackDetail: string;
  stages?: RunStage[];
  payload?: RunPayload;
}

export interface RunPayload {
  services?: { name: string; current?: string; next?: string; buildtype?: string }[];
  workItems?: { id?: string | number; title?: string; type?: string; state?: string }[];
  pr?: { id?: string | number; title?: string; url?: string; author?: string };
  commits?: { id?: string; message?: string; author?: string }[];
}

export interface Page<T> {
  items: T[];
  page: number;
  pages: number;
  pageSize?: number;
  total: number;
}

export interface NotificationFeed {
  latest: number;
  new: number;
  forYou: number;
  items: {
    id: number; pipeline: string; buildId: string; environment: string;
    branch: string; stage: string | null; role: string | null; forYou: boolean;
  }[];
}

export interface Stage {
  id: number;
  order: number;
  name: string;
  approverRole: string;
  minApprovals: number;
  instructions: string;
}

export interface Policy {
  id: number;
  key: string;
  name: string;
  description: string;
  pipelinePattern: string;
  environmentPattern: string;
  branchPattern: string;
  priority: number;
  enabled: boolean;
  requesterCannotApprove: boolean;
  ttlHours: number | null;
  windowEnabled: boolean;
  windowDays: string;
  windowStart: string;
  windowEnd: string;
  windowTz: string;
  escalateHours: number;
  escalateRole: string;
  slaHours: number;
  callbackMode: 'build' | 'azure_devops' | 'webhook';
  callbackConfig: CallbackConfig;
  autoApproveEnabled: boolean;
  autoApprove: { maxServices?: number; requireNoWorkItems?: boolean; branchPattern?: string };
  updatedBy: string;
  updatedAt: string | null;
  usage: number;
  stages: Stage[];
}

export interface CallbackConfig {
  url: string;
  method: string;
  headers: { key: string; value: string }[];
  payload: string;
  authType: 'none' | 'basic' | 'bearer';
  username: string;
  passwordSet?: boolean;   // read: whether a secret is stored
  tokenSet?: boolean;
  password?: string;       // write-only: sent only when (re)set
  token?: string;
}

/** A named bundle of permissions; also what a policy stage names as its approvers. */
export interface Role {
  id: number;
  key: string;
  name: string;
  description: string;
  source: string;
  isSystem: boolean;
  permissions: string[];
  directHolders: number;
  holders: number;
  onStages: boolean;
  members?: { id: number; username: string; source: string; active: boolean; via: string }[];
  groups?: { id: number; key: string }[];
}

/** A collection of people. Grants nothing itself — only the roles attached to it. */
export interface Group {
  id: number;
  key: string;
  name: string;
  description: string;
  source: string;
  memberCount: number;
  roles: { id: number; key: string }[];
  members?: { id: number; username: string; source: string; active: boolean }[];
}

export interface UserRow {
  id: number;
  username: string;
  displayName: string;
  email: string;
  authSource: string;
  role: string;
  isActive: boolean;
  roles: string[];
  groups: string[];
  lastLoginAt: string | null;
  directRoles?: { id: number; key: string; source: string; permissions: string[] }[];
  groupMemberships?: { groupId: number; key: string; source: string; roles: string[] }[];
  permissions?: string[];
}

export interface AuditEvent {
  id: number;
  at: string | null;
  action: string;
  actor: string;
  target: string;
  summary: string;
}

export interface Delegation {
  id: number;
  delegator: string | null;
  delegate: string | null;
  startsAt: string | null;
  endsAt: string | null;
  note: string;
  active: boolean;
}

export interface DelegationView {
  mine: Delegation[];
  toMe: Delegation[];
  canDelegate: boolean;
  candidates: { id: number; username: string; displayName: string }[];
}

export interface MetricsSummary {
  byStatus: Record<RunStatus, number>;
  activeStages: number;
  failedCallbacks: number;
  activeDelegations: number;
  avgCompletionSeconds: number;
  completedCount: number;
}


export interface RunComment {
  id: number;
  author: string;
  body: string;
  at: string | null;
}

export interface ApiToken {
  id: number;
  name: string;
  prefix: string;
  createdAt: string | null;
  lastUsedAt: string | null;
  expiresAt: string | null;
  revoked: boolean;
  active: boolean;
}

export interface Analytics {
  days: number;
  completed: number;
  completionSeconds: { p50: number; p90: number; p99: number; avg: number; max: number };
  trend: { day: string; count: number }[];
  byPolicy: { policy: string; total: number; approved: number; rejected: number }[];
  byApprover: { approver: string; approved: number; rejected: number }[];
}

export interface AuditVerify {
  ok: boolean;
  checked: number;
  brokenAt: number | null;
  reason: string;
}

export interface BulkResult {
  action: string;
  applied: number;
  total: number;
  results: { id: number; ok: boolean; status?: string; message: string }[];
}

export interface AdminLocale {
  code: string;
  name: string;
  dir: 'ltr' | 'rtl';
  enabled: boolean;
  isDefault: boolean;
  strings?: number;
}

export interface I18nEntry {
  key: string;
  base: string;      // the English reference
  value: string;     // this locale's value
  translated: boolean;
}

export interface I18nCatalog {
  locale: AdminLocale;
  entries: I18nEntry[];
  total: number;
}

export interface SettingItem {
  key: string;
  group: string;
  type: 'bool' | 'int' | 'string' | 'secret';
  default: boolean | number | string;
  value: boolean | number | string;
  label: string;
  description: string;
  secretSet?: boolean;   // secrets only: whether a value is currently stored
}

export interface FreezeWindow {
  id: number;
  name: string;
  startsAt: string | null;
  endsAt: string | null;
  environmentPattern: string;
  reason: string;
  enabled: boolean;
  active: boolean;
  createdBy: string;
}

export interface PolicyChange {
  id: number;
  policyId: number | null;
  policyKey: string;
  action: 'create' | 'update' | 'delete';
  summary: string;
  status: 'pending' | 'approved' | 'rejected' | 'applied';
  author: string;
  reviewer: string;
  reviewNote: string;
  before: Record<string, unknown>;
  proposed: Record<string, unknown>;
  createdAt: string | null;
  reviewedAt: string | null;
}

export interface NotifyPrefs {
  email: boolean;
  events: Record<string, boolean>;
}

export interface IntegrationsInfo {
  oidc: {
    mode: string; issuer: string; clientId: string; clientSecretSet: boolean;
    configured: boolean; note: string;
  };
}
