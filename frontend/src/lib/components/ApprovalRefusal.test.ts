import { render } from "svelte/server";
import { describe, expect, it, vi } from "vitest";

// The i18n store reads `$app/env`, which has no module outside SvelteKit;
// rendered on the server path, `m()` answers from the English catalogue.
vi.mock("$app/env", () => ({ browser: false }));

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
});
