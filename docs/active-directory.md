# Active Directory (LDAP) integration

The service authenticates through **Keycloak (OIDC)** or **local accounts**. To sign in
with **corporate Active Directory** credentials, the recommended and best-supported path is
to **federate AD into Keycloak** — the app then treats AD users like any other Keycloak
identity, with no code change. The `AD_*` settings below describe the directory for
documentation, the **Settings → Integrations** panel, and a future direct-bind path.

## Recommended: AD federated through Keycloak

1. In the Keycloak admin console, open the realm and go to **User Federation → Add provider →
   LDAP**.
2. Point it at your domain controllers:
   - **Connection URL**: `ldaps://dc01.corp.example.com:636` (LDAPS strongly preferred)
   - **Bind DN**: a read-only service account, e.g. `CN=svc-approval,OU=Service,DC=corp,DC=example,DC=com`
   - **Bind credential**: that account's password
   - **Users DN / base DN**: `DC=corp,DC=example,DC=com`
   - **Username LDAP attribute**: `sAMAccountName`
   - **Vendor**: *Active Directory*
3. Add a **group-ldap-mapper** so AD group membership flows into Keycloak groups, and make
   sure the client that this service uses has a **group-membership mapper** on its token
   (the app reads the `groups` claim, `OIDC_GROUPS_CLAIM`).
4. Run the service with `AUTH_MODE=keycloak` (SSO only) or `AUTH_MODE=hybrid` (AD via
   Keycloak **plus** local break-glass accounts).
5. In the app, attach **roles** to the synced groups (Groups screen). A synced AD group grants
   nothing until a role is attached — the service owns authorization, AD only supplies identity
   and membership.

That's it: AD users sign in with the Keycloak button, land in their AD-mirrored groups, and
get exactly the roles you've attached.

## Configuration reference (`AD_*`)

These describe the directory. They are surfaced (read-only) under **Settings → Integrations**
so an administrator can confirm what's wired without shell access. The bind password lives in
the environment only — never in the settings table or the API.

| Var | Example | Meaning |
|---|---|---|
| `AD_ENABLED` | `true` | Marks AD as in use (drives the Integrations panel). |
| `AD_HOST` | `dc01.corp.example.com` | Domain controller host. |
| `AD_PORT` | `636` | `389` for LDAP, `636` for LDAPS. |
| `AD_USE_SSL` | `true` | Use LDAPS. |
| `AD_BASE_DN` | `DC=corp,DC=example,DC=com` | Search base for users/groups. |
| `AD_BIND_DN` | `CN=svc-approval,OU=Service,DC=corp,…` | Read-only service account for lookups. |
| `AD_BIND_PASSWORD` | *(secret)* | Service-account password. **Environment only.** |
| `AD_USER_FILTER` | `(sAMAccountName={username})` | How a username maps to a directory entry. |
| `AD_GROUP_ATTR` | `memberOf` | Attribute/claim carrying group membership. |

> **Why federation over a direct bind?** Keycloak already handles LDAPS, connection pooling,
> failover across multiple DCs, Kerberos/NTLM, group sync, account-disabled checks and token
> issuance. Re-implementing that in the app would be less secure and less capable. The direct
> `AD_*` bind path is reserved for air-gapped deployments that cannot run Keycloak.
