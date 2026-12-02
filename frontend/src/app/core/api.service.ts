import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { BulkResult, NotificationFeed, NotifyPrefs, Page, Run, RunComment } from './models';

/** The approver-facing surface: the queue, run detail, and decisions. */
@Injectable({ providedIn: 'root' })
export class ApiService {
  private http = inject(HttpClient);

  listRuns(opts: { status?: string; environment?: string; page?: number; pageSize?: number } = {})
    : Observable<Page<Run>> {
    let params = new HttpParams();
    if (opts.status) params = params.set('status', opts.status);
    if (opts.environment) params = params.set('environment', opts.environment);
    if (opts.page) params = params.set('page', opts.page);
    if (opts.pageSize) params = params.set('pageSize', opts.pageSize);
    return this.http.get<Page<Run>>('/api/runs', { params });
  }

  getRun(id: number): Observable<Run> {
    return this.http.get<Run>(`/api/runs/${id}`);
  }

  eligibility(id: number): Observable<{ allowed: boolean; reason: string; stage: string | null }> {
    return this.http.get<{ allowed: boolean; reason: string; stage: string | null }>(
      `/api/runs/${id}/eligibility`);
  }

  decide(id: number, action: 'approve' | 'reject', note: string)
    : Observable<{ ok: boolean; status: string; message: string; run: Run }> {
    return this.http.post<{ ok: boolean; status: string; message: string; run: Run }>(
      `/api/runs/${id}/${action}`, { note });
  }

  cancel(id: number, note: string): Observable<{ ok: boolean; status: string; message: string }> {
    return this.http.post<{ ok: boolean; status: string; message: string }>(
      `/api/runs/${id}/cancel`, { note });
  }

  retryCallback(id: number): Observable<{ ok: boolean; callbackState: string; detail: string }> {
    return this.http.post<{ ok: boolean; callbackState: string; detail: string }>(
      `/api/runs/${id}/callback/retry`, {});
  }

  notifications(since: number): Observable<NotificationFeed> {
    return this.http.get<NotificationFeed>('/api/notifications',
      { params: new HttpParams().set('since', since) });
  }

  myRuns(): Observable<{ items: Run[]; total: number }> {
    return this.http.get<{ items: Run[]; total: number }>('/api/runs/mine');
  }

  bulk(action: 'approve' | 'reject' | 'cancel', ids: number[], note = '')
    : Observable<BulkResult> {
    return this.http.post<BulkResult>(`/api/runs/bulk/${action}`, { ids, note });
  }

  comments(runId: number): Observable<{ items: RunComment[] }> {
    return this.http.get<{ items: RunComment[] }>(`/api/runs/${runId}/comments`);
  }

  addComment(runId: number, body: string): Observable<RunComment> {
    return this.http.post<RunComment>(`/api/runs/${runId}/comments`, { body });
  }

  // -- account self-service -------------------------------------------------
  changePassword(currentPassword: string, newPassword: string): Observable<{ ok: boolean }> {
    return this.http.post<{ ok: boolean }>('/api/account/password',
      { currentPassword, newPassword });
  }
  forgotPassword(identifier: string): Observable<{ ok: boolean; message: string }> {
    return this.http.post<{ ok: boolean; message: string }>('/api/auth/forgot', { identifier });
  }
  resetPassword(token: string, newPassword: string): Observable<{ ok: boolean }> {
    return this.http.post<{ ok: boolean }>('/api/auth/reset', { token, newPassword });
  }
  notifyPrefs(): Observable<{ prefs: NotifyPrefs; events: { key: string; label: string }[] }> {
    return this.http.get<{ prefs: NotifyPrefs; events: { key: string; label: string }[] }>(
      '/api/account/notifications');
  }
  setNotifyPrefs(prefs: NotifyPrefs): Observable<{ ok: boolean; prefs: NotifyPrefs }> {
    return this.http.put<{ ok: boolean; prefs: NotifyPrefs }>('/api/account/notifications', prefs);
  }
}
