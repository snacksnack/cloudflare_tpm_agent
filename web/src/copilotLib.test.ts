import { describe, expect, it } from "vitest";
import {
  changeSetKeys,
  describePageContext,
  soleKey,
  wirePageContext,
} from "./copilotLib";

describe("changeSetKeys", () => {
  it("collects distinct keys across the four kinds in first-seen order", () => {
    expect(
      changeSetKeys({
        target_date_changes: { "M1": "2027-01-29" },
        finish_delays: { "PC-23": { working_days: 5 } },
        added_effort_minutes: { "PC-23": 960 },
        remaining_overrides: { "PC-24": 480 },
      }),
    ).toEqual(["M1", "PC-23", "PC-24"]);
  });

  it("handles empty and missing change sets", () => {
    expect(changeSetKeys({})).toEqual([]);
    expect(changeSetKeys(null)).toEqual([]);
    expect(changeSetKeys(undefined)).toEqual([]);
  });
});

describe("soleKey", () => {
  it("returns the single record, and never guesses between several", () => {
    expect(soleKey(["PC-23"])).toBe("PC-23");
    expect(soleKey([])).toBeNull();
    expect(soleKey(["PC-23", "PC-24"])).toBeNull();
  });
});

describe("wirePageContext", () => {
  it("strips the display label: only view and entity go to the server", () => {
    expect(
      wirePageContext({ view: "scenarios", label: 'the draft "x"', entity: "PC-23" }),
    ).toEqual({ view: "scenarios", entity: "PC-23" });
  });
});

describe("describePageContext", () => {
  it("names the view and the record that will ride along", () => {
    expect(
      describePageContext({ view: "board", label: "the Board", entity: null }),
    ).toBe("the Board");
    expect(
      describePageContext({
        view: "proposals",
        label: "the proposal PRP-6 (open)",
        entity: "PC-17",
      }),
    ).toBe("the proposal PRP-6 (open) · PC-17");
  });
});
