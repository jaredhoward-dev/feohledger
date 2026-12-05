import { render } from "svelte/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

// The i18n store reads `$app/env`, which has no module outside SvelteKit;
// rendered on the server path, `m()` answers from the English catalogue.
vi.mock("$app/env", () => ({ browser: false }));

// Who is reading: the links are offered only to a reader who can use them.
const reader = vi.hoisted(() => ({ admin: true, perms: [] as string[] }));
vi.mock("#lib/stores/auth.svelte.ts", () => ({
  auth: {
    get isAdmin() {
      return reader.admin;
    },
    can: (perm: string) => reader.perms.includes(perm),
  },
}));

import type { ActionRefusal } from "#lib/api/actionVerdicts.ts";
import ApprovalRefusal from "./ApprovalRefusal.svelte";

/**
 * The refusal under the approve button. A segregation refusal of the only
 * active user in the workspace (`params.sole_user`, decisions §672) links the
 * two ways out — invite someone (`/admin`), or turn segregation off in the
 * approval step (`/workflows`); every other refusal is its sentence alone.
 */

function html(refusal: ActionRefusal): string {
  return render(ApprovalRefusal, { props: { refusal } }).body;
}

const segregation = (params: Record<string, unknown> = {}): ActionRefusal => ({
  code: "approval_segregation",
  message:
    "Segregation of duties: a user involved in creating this invoice cannot also approve it.",
  params,
});

function hrefOf(body: string, testId: string): string | null {
  const tag = body.match(new RegExp(`<a\\b[^>]*data-testid="${testId}"[^>]*>`));
  return tag?.[0].match(/href="([^"]*)"/)?.[1] ?? null;
}

describe("ApprovalRefusal", () => {
  beforeEach(() => {
    reader.admin = true;
    reader.perms = [];
  });

  it("links the way out when the refused actor is the only user", () => {
    const body = html(segregation({ sole_user: true }));
    expect(body).toContain('data-testid="approve-refusal-sole-user"');
    expect(hrefOf(body, "approve-refusal-invite")).toBe("/admin");
    expect(hrefOf(body, "approve-refusal-workflows")).toBe("/workflows");
  });

  it.each([
    ["a segregation refusal in a workspace with others", segregation()],
    ["sole_user not exactly true", segregation({ sole_user: "true" })],
    [
      "another refusal flagged sole_user",
      {
        code: "approval_segregation_receiver",
        message: "You received these goods.",
        params: { sole_user: true },
      } satisfies ActionRefusal,
    ],
  ])("renders no links for %s", (_name, refusal) => {
    const body = html(refusal);
    expect(body).not.toContain("approve-refusal-sole-user");
    expect(body).not.toContain('href="/admin"');
    expect(body).not.toContain('href="/workflows"');
    expect(body.trim()).not.toBe("");
  });

  it("offers the invite link to a user manager but not the workflow editor", () => {
    reader.admin = false;
    reader.perms = ["user.manage"];
    const body = html(segregation({ sole_user: true }));
    expect(hrefOf(body, "approve-refusal-invite")).toBe("/admin");
    expect(body).not.toContain('href="/workflows"');
    expect(body).not.toContain("approve-refusal-ask-admin");
  });

  it("tells a reader who cannot invite to ask an administrator", () => {
    reader.admin = false;
    const body = html(segregation({ sole_user: true }));
    expect(body).not.toContain('href="/admin"');
    expect(body).not.toContain('href="/workflows"');
    expect(body).toContain('data-testid="approve-refusal-ask-admin"');
    expect(body).toContain("Ask an administrator to invite one.");
  });
});
