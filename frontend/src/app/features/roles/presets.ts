/** Shared between the roles board (create) and the role page (edit). */
export const PRESETS: { label: string; icon: string; permissions: string[] }[] = [
  { label: 'Approver', icon: 'how_to_reg',
    permissions: ['queue.view', 'run.approve', 'run.callback.retry.own', 'delegation.use'] },
  { label: 'Queue operator', icon: 'build',
    permissions: ['queue.view', 'run.view_all', 'run.cancel', 'run.callback.retry',
                  'dashboard.view', 'audit.view'] },
  { label: 'Read-only auditor', icon: 'visibility',
    permissions: ['queue.view', 'run.view_all', 'dashboard.view', 'audit.view'] },
  { label: 'Policy author', icon: 'rule', permissions: ['policy.manage'] },
  { label: 'User administrator', icon: 'manage_accounts',
    permissions: ['user.manage', 'role.manage', 'group.manage'] },
];
