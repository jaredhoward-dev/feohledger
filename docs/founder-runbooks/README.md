# Founder runbooks — operator procedures for running the product

Everything in this directory is non-code work: procedures the operator
runs by hand, once at launch or each time a trigger fires. The launch
checklist and the business runbooks (entity, insurance, billing account,
payment rails, SOC 2 vendor, support and status page) are kept in the
private companion repo.

```
ONE-TIME
│
├── Production deployment     ← can't demo to a buyer without it
│     └── production-deployment.md
│
├── DPA template              ← offline copy, superseded by /legal/dpa
│     └── dpa-template.md
│
└── QuickBooks production app ← before the first real QuickBooks company connects
      └── quickbooks-production-app.md

PER TRIGGER
│
├── Custom domains            ← per-customer, only when one asks for a vanity host
│     └── custom-domain-provisioning.md
│
├── SSO break-glass           ← per-incident, when an SSO-only tenant's IdP breaks
│     └── sso-break-glass.md
│
├── Breach notification       ← per-incident; fill in its contacts before launch
│     └── breach-notification.md
│
├── Sub-processor notices     ← per-alert: a notice the sweep could not deliver (30-day clock)
│     └── subprocessor-notice-delivery.md
│
└── Closed workspaces         ← recurring: approve the backup-erasure workflow for every removed workspace
      └── workspace-closure.md
```

`workspace-closure.md` is recurring: an administrator can close an unused
workspace themselves (decisions §306), but its backup dumps are yours to
remove within the DPA's 60 days. Check the queue weekly.

`sso-break-glass.md` is per-incident too: the verified, audited way to
reopen password sign-in for a tenant whose required identity provider has
stopped working. Read it before the first tenant turns **Require SSO** on.

`breach-notification.md` is per-incident as well, but its § 0 contacts and
the § 3a connected-platform table must be filled in and re-checked **before**
anything happens: the shortest clocks in it are not GDPR's 72 hours but the
24-hour reports Xero, Intuit and Shopify require from the app's developer.

`custom-domain-provisioning.md` isn't a one-time launch step but a
**per-customer procedure**, run each time a white-label customer or
partner wants the app served on their own hostname
(`acme.acmecorp.com`). Read it before you promise one — the hostname has
to be chosen a particular way, and that choice is locked in when the
tenant is provisioned.
