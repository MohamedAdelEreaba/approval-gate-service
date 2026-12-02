import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import {
  AdminLocale, Analytics, ApiToken, AuditEvent, AuditVerify, DelegationView, FreezeWindow,
  Group, I18nCatalog, IntegrationsInfo, MetricsSummary, Page, PermissionInfo, Policy,
  PolicyChange, Role, SettingItem, Stage, UserRow,
} from './models';

/** Everything the admin/superadmin/auditor screens drive. */
@Injectable({ providedIn: 'root' })
export class AdminApiService {
  private http = inject(HttpClient);

  // -- policies -------------------------------------------------------------
  listPolicies(q = '', page = 1, pageSize = 25)
    : Observable<Page<Policy> & { environments: string[] }> {
    const params = new HttpParams().set('q', q).set('page', page).set('pageSize', pageSize);
    return this.http.get<Page<Policy> & { environments: string[] }>(
      '/api/policies', { params });
  }
  getPolicy(id: number): Observable<Policy> {
    return this.http.get<Policy>(`/api/policies/${id}`);
  }
  createPolicy(body: Partial<Policy>): Observable<Policy> {
    return this.http.post<Policy>('/api/policies', body);
  }
  updatePolicy(id: number, body: Partial<Policy>): Observable<Policy> {
    return this.http.put<Policy>(`/api/policies/${id}`, body);
  }
  deletePolicy(id: number): Observable<{ ok: boolean }> {
    return this.http.delete<{ ok: boolean }>(`/api/policies/${id}`);
  }
  addStage(policyId: number, body: Partial<Stage>): Observable<Policy> {
    return this.http.post<Policy>(`/api/policies/${policyId}/stages`, body);
  }
  updateStage(policyId: number, stageId: number, body: Partial<Stage>): Observable<Policy> {
    return this.http.put<Policy>(`/api/policies/${policyId}/stages/${stageId}`, body);
  }
  deleteStage(policyId: number, stageId: number): Observable<Policy> {
    return this.http.delete<Policy>(`/api/policies/${policyId}/stages/${stageId}`);
  }
  moveStage(policyId: number, stageId: number, direction: 'up' | 'down'): Observable<Policy> {
    return this.http.post<Policy>(`/api/policies/${policyId}/stages/${stageId}/move`, { direction });
  }
  dryRun(pipeline: string, environment: string, branch: string)
    : Observable<{ matched: Policy | null; stages: unknown[]; fallback: string | null }> {
    const params = new HttpParams().set('pipeline', pipeline)
      .set('environment', environment).set('branch', branch);
    return this.http.get<{ matched: Policy | null; stages: unknown[]; fallback: string | null }>(
      '/api/policies/dry-run', { params });
  }

  // -- permissions + roles --------------------------------------------------
  permissionCatalogue(): Observable<{ items: PermissionInfo[] }> {
    return this.http.get<{ items: PermissionInfo[] }>('/api/permissions');
  }
  listRoles(q = '', page = 1, pageSize = 25): Observable<Page<Role>> {
    const params = new HttpParams().set('q', q).set('page', page).set('pageSize', pageSize);
    return this.http.get<Page<Role>>('/api/roles', { params });
  }

  /** The whole catalogue, for pickers (stage approver, role assignment). */
  allRoles(): Observable<Page<Role>> {
    return this.listRoles('', 1, 200);
  }
  getRole(id: number): Observable<Role> {
    return this.http.get<Role>(`/api/roles/${id}`);
  }
  createRole(body: { key?: string; name: string; description?: string; permissions: string[] })
    : Observable<Role> {
    return this.http.post<Role>('/api/roles', body);
  }
  updateRole(id: number, body: { name: string; description?: string; permissions: string[] })
    : Observable<Role> {
    return this.http.put<Role>(`/api/roles/${id}`, body);
  }
  deleteRole(id: number): Observable<{ ok: boolean }> {
    return this.http.delete<{ ok: boolean }>(`/api/roles/${id}`);
  }

  // -- groups ---------------------------------------------------------------
  listGroups(q = '', page = 1, pageSize = 25): Observable<Page<Group>> {
    const params = new HttpParams().set('q', q).set('page', page).set('pageSize', pageSize);
    return this.http.get<Page<Group>>('/api/groups', { params });
  }

  /** The whole catalogue, for pickers. */
  allGroups(): Observable<Page<Group>> {
    return this.listGroups('', 1, 200);
  }
  getGroup(id: number): Observable<Group> {
    return this.http.get<Group>(`/api/groups/${id}`);
  }
  createGroup(body: { key?: string; name: string; description?: string; roleIds: number[] })
    : Observable<Group> {
    return this.http.post<Group>('/api/groups', body);
  }
  updateGroup(id: number, body: { name: string; description?: string; roleIds: number[] })
    : Observable<Group> {
    return this.http.put<Group>(`/api/groups/${id}`, body);
  }
  deleteGroup(id: number): Observable<{ ok: boolean }> {
    return this.http.delete<{ ok: boolean }>(`/api/groups/${id}`);
  }

  // -- users ----------------------------------------------------------------
  listUsers(q = '', page = 1, pageSize = 50): Observable<Page<UserRow>> {
    const params = new HttpParams().set('q', q).set('page', page).set('pageSize', pageSize);
    return this.http.get<Page<UserRow>>('/api/users', { params });
  }
  getUser(id: number): Observable<UserRow> {
    return this.http.get<UserRow>(`/api/users/${id}`);
  }
  createUser(body: {
    username: string; displayName: string; email: string; password: string;
    roleIds: number[]; groupIds: number[];
  }): Observable<UserRow> {
    return this.http.post<UserRow>('/api/users', body);
  }
  addUserRole(id: number, roleId: number): Observable<UserRow> {
    return this.http.post<UserRow>(`/api/users/${id}/roles`, { roleId });
  }
  removeUserRole(id: number, roleId: number): Observable<UserRow> {
    return this.http.delete<UserRow>(`/api/users/${id}/roles/${roleId}`);
  }
  updateUser(id: number, body: { displayName: string; email: string; isActive: boolean })
    : Observable<UserRow> {
    return this.http.put<UserRow>(`/api/users/${id}`, body);
  }
  setPassword(id: number, password: string): Observable<{ ok: boolean }> {
    return this.http.post<{ ok: boolean }>(`/api/users/${id}/password`, { password });
  }
  addUserGroup(id: number, groupId: number): Observable<UserRow> {
    return this.http.post<UserRow>(`/api/users/${id}/groups`, { groupId });
  }
  removeUserGroup(id: number, groupId: number): Observable<UserRow> {
    return this.http.delete<UserRow>(`/api/users/${id}/groups/${groupId}`);
  }
  deleteUser(id: number): Observable<{ ok: boolean }> {
    return this.http.delete<{ ok: boolean }>(`/api/users/${id}`);
  }
  logoutEverywhere(id: number): Observable<{ ok: boolean }> {
    return this.http.post<{ ok: boolean }>(`/api/users/${id}/logout-everywhere`, {});
  }
  keycloakSync(): Observable<{ ok: boolean; message: string }> {
    return this.http.post<{ ok: boolean; message: string }>('/api/keycloak/sync', {});
  }

  // -- audit ----------------------------------------------------------------
  listAudit(action = '', target = '', page = 1, pageSize = 50): Observable<Page<AuditEvent>> {
    const params = new HttpParams().set('action', action).set('target', target)
      .set('page', page).set('pageSize', pageSize);
    return this.http.get<Page<AuditEvent>>('/api/audit', { params });
  }

  // -- delegations ----------------------------------------------------------
  delegations(): Observable<DelegationView> {
    return this.http.get<DelegationView>('/api/delegations');
  }
  createDelegation(delegateId: number, endsAt: string | null, note: string)
    : Observable<unknown> {
    return this.http.post('/api/delegations', { delegateId, endsAt, note });
  }
  revokeDelegation(id: number): Observable<{ ok: boolean }> {
    return this.http.delete<{ ok: boolean }>(`/api/delegations/${id}`);
  }

  // -- metrics + analytics --------------------------------------------------
  metrics(): Observable<MetricsSummary> {
    return this.http.get<MetricsSummary>('/api/metrics/summary');
  }
  analytics(days = 30): Observable<Analytics> {
    return this.http.get<Analytics>('/api/analytics',
      { params: new HttpParams().set('days', days) });
  }

  // -- audit integrity ------------------------------------------------------
  auditVerify(): Observable<AuditVerify> {
    return this.http.get<AuditVerify>('/api/audit/verify');
  }

  // -- my API tokens --------------------------------------------------------
  tokens(): Observable<{ items: ApiToken[] }> {
    return this.http.get<{ items: ApiToken[] }>('/api/tokens');
  }
  createToken(name: string, expiresInDays: number | null)
    : Observable<{ id: number; name: string; token: string; prefix: string; expiresAt: string | null }> {
    return this.http.post<{ id: number; name: string; token: string; prefix: string; expiresAt: string | null }>(
      '/api/tokens', { name, expiresInDays });
  }
  revokeToken(id: number): Observable<{ ok: boolean }> {
    return this.http.delete<{ ok: boolean }>(`/api/tokens/${id}`);
  }

  // -- localization ---------------------------------------------------------
  i18nLocales(): Observable<{ items: AdminLocale[] }> {
    return this.http.get<{ items: AdminLocale[] }>('/api/i18n/admin/locales');
  }
  i18nCatalog(locale: string): Observable<I18nCatalog> {
    return this.http.get<I18nCatalog>('/api/i18n/admin/catalog',
      { params: new HttpParams().set('locale', locale) });
  }
  i18nSaveEntry(locale: string, key: string, value: string)
    : Observable<{ ok: boolean; value: string }> {
    return this.http.put<{ ok: boolean; value: string }>('/api/i18n/admin/entry',
      { locale, key, value });
  }
  i18nAddLocale(code: string, name: string, dir: 'ltr' | 'rtl'): Observable<AdminLocale> {
    return this.http.post<AdminLocale>('/api/i18n/admin/locales', { code, name, dir });
  }
  i18nPatchLocale(code: string, body: Partial<AdminLocale>): Observable<AdminLocale> {
    return this.http.patch<AdminLocale>(`/api/i18n/admin/locales/${code}`, body);
  }
  i18nDeleteLocale(code: string): Observable<{ ok: boolean }> {
    return this.http.delete<{ ok: boolean }>(`/api/i18n/admin/locales/${code}`);
  }

  /** Bulk-upload a CSV/XLSX of translations. Returns a summary of what changed. */
  i18nImport(file: File): Observable<{
    ok: boolean; created: number; updated: number; skippedEmpty: number;
    locales: string[]; unknownColumns: string[];
  }> {
    const form = new FormData();
    form.append('file', file);
    return this.http.post<{
      ok: boolean; created: number; updated: number; skippedEmpty: number;
      locales: string[]; unknownColumns: string[];
    }>('/api/i18n/admin/import', form);
  }

  // -- runtime settings -----------------------------------------------------
  settings(): Observable<{ items: SettingItem[] }> {
    return this.http.get<{ items: SettingItem[] }>('/api/settings');
  }
  setSetting(key: string, value: boolean | number | string)
    : Observable<{ ok: boolean; value: unknown }> {
    return this.http.put<{ ok: boolean; value: unknown }>('/api/settings', { key, value });
  }
  integrations(): Observable<IntegrationsInfo> {
    return this.http.get<IntegrationsInfo>('/api/settings/integrations');
  }

  // -- change-freeze calendars ----------------------------------------------
  freezes(): Observable<{ items: FreezeWindow[] }> {
    return this.http.get<{ items: FreezeWindow[] }>('/api/freeze-windows');
  }
  createFreeze(body: Partial<FreezeWindow>): Observable<FreezeWindow> {
    return this.http.post<FreezeWindow>('/api/freeze-windows', body);
  }
  updateFreeze(id: number, body: Partial<FreezeWindow>): Observable<FreezeWindow> {
    return this.http.put<FreezeWindow>(`/api/freeze-windows/${id}`, body);
  }
  deleteFreeze(id: number): Observable<{ ok: boolean }> {
    return this.http.delete<{ ok: boolean }>(`/api/freeze-windows/${id}`);
  }

  // -- policy change requests (four-eyes) -----------------------------------
  policyChanges(): Observable<{ items: PolicyChange[]; pending: number }> {
    return this.http.get<{ items: PolicyChange[]; pending: number }>('/api/policy-changes');
  }
  approvePolicyChange(id: number, note = ''): Observable<PolicyChange> {
    return this.http.post<PolicyChange>(`/api/policy-changes/${id}/approve`, { note });
  }
  rejectPolicyChange(id: number, note = ''): Observable<PolicyChange> {
    return this.http.post<PolicyChange>(`/api/policy-changes/${id}/reject`, { note });
  }

  // -- policy-as-code -------------------------------------------------------
  exportPolicies(): Observable<{ version: number; policies: Policy[] }> {
    return this.http.get<{ version: number; policies: Policy[] }>('/api/policies-export');
  }
  importPolicies(policies: unknown[], replace: boolean)
    : Observable<{ ok: boolean; created: number; updated: number; skipped: number }> {
    return this.http.post<{ ok: boolean; created: number; updated: number; skipped: number }>(
      '/api/policies-import', { policies, replace });
  }

  // -- bulk identity import/export (roles / groups / users) -----------------
  entityExport(section: 'roles' | 'groups' | 'users')
    : Observable<{ version: number; section: string; items: unknown[] }> {
    return this.http.get<{ version: number; section: string; items: unknown[] }>(
      `/api/${section}-export`);
  }
  entityImport(section: 'roles' | 'groups' | 'users', items: unknown[], replace: boolean)
    : Observable<{ ok: boolean; created: number; updated: number; skipped: number }> {
    return this.http.post<{ ok: boolean; created: number; updated: number; skipped: number }>(
      `/api/${section}-import`, { items, replace });
  }

  // -- full-system backup & restore -----------------------------------------
  backupExport(include: string[], secrets: boolean): Observable<Record<string, unknown>> {
    const params = new HttpParams().set('include', include.join(',')).set('secrets', secrets);
    return this.http.get<Record<string, unknown>>('/api/backup/export', { params });
  }
  backupImport(bundle: unknown, include: string[], replace: boolean)
    : Observable<{ ok: boolean; restored: Record<string, Record<string, number>> }> {
    return this.http.post<{ ok: boolean; restored: Record<string, Record<string, number>> }>(
      '/api/backup/import', { bundle, include, replace });
  }
}
