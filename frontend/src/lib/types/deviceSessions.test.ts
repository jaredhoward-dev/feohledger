import { describe, expect, it } from "vitest";
import {
  deviceSessionForm,
  deviceSessionFormError,
  deviceSessionPatch,
} from "./deviceSessions.ts";

const limits = { idle_days: 30, absolute_days: 90 };

describe("deviceSessionForm", () => {
  it("reads no block as on, with the platform limits", () => {
    expect(deviceSessionForm(undefined)).toEqual({
      enabled: true,
      idleDays: "",
      absoluteDays: "",
    });
    expect(deviceSessionForm({})).toEqual({
      enabled: true,
      idleDays: "",
      absoluteDays: "",
    });
  });

  it("reads a stored policy", () => {
    expect(
      deviceSessionForm({
        device_sessions: { enabled: true, idle_days: 7, absolute_days: null },
      }),
    ).toEqual({ enabled: true, idleDays: "7", absoluteDays: "" });
    expect(
      deviceSessionForm({ device_sessions: { enabled: false } }).enabled,
    ).toBe(false);
  });
});

describe("deviceSessionFormError", () => {
  it("accepts blank and in-range limits", () => {
    expect(
      deviceSessionFormError(
        { enabled: true, idleDays: "", absoluteDays: "" },
        limits,
      ),
    ).toBeNull();
    expect(
      deviceSessionFormError(
        { enabled: true, idleDays: "1", absoluteDays: "90" },
        limits,
      ),
    ).toBeNull();
  });

  it("refuses a limit longer than the platform, zero, or not a whole number", () => {
    expect(
      deviceSessionFormError(
        { enabled: true, idleDays: "31", absoluteDays: "" },
        limits,
      ),
    ).toBe("idleDays");
    expect(
      deviceSessionFormError(
        { enabled: true, idleDays: "", absoluteDays: "91" },
        limits,
      ),
    ).toBe("absoluteDays");
    expect(
      deviceSessionFormError(
        { enabled: true, idleDays: "0", absoluteDays: "" },
        limits,
      ),
    ).toBe("idleDays");
    expect(
      deviceSessionFormError(
        { enabled: true, idleDays: "2.5", absoluteDays: "" },
        limits,
      ),
    ).toBe("idleDays");
  });

  it("checks nothing when device sessions are off", () => {
    expect(
      deviceSessionFormError(
        { enabled: false, idleDays: "999", absoluteDays: "x" },
        limits,
      ),
    ).toBeNull();
  });
});

describe("deviceSessionPatch", () => {
  it("sends null for a blank limit", () => {
    expect(
      deviceSessionPatch({ enabled: true, idleDays: "7", absoluteDays: "" }),
    ).toEqual({
      enabled: true,
      idle_days: 7,
      absolute_days: null,
    });
  });

  it("sends no limits when off", () => {
    expect(
      deviceSessionPatch({ enabled: false, idleDays: "7", absoluteDays: "30" }),
    ).toEqual({
      enabled: false,
      idle_days: null,
      absolute_days: null,
    });
  });
});
