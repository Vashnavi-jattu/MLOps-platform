import { describe, expect, it } from "vitest";

import { exampleInstances, parseInstances } from "./DeploymentStatus";

describe("prediction payloads", () => {
  it("builds a template from the model inputs", () => {
    const text = exampleInstances([
      { name: "Age", type: "long" },
      { name: "Plan", type: "string" },
    ]);
    expect(JSON.parse(text)).toEqual([{ Age: 0, Plan: "" }]);
  });

  it("accepts a list or an instances object", () => {
    expect(parseInstances('[{"a": 1}]')).toEqual([{ a: 1 }]);
    expect(parseInstances('{"instances": [{"a": 1}]}')).toEqual([{ a: 1 }]);
  });

  it("rejects empty or malformed payloads", () => {
    expect(() => parseInstances("[]")).toThrow("non-empty");
    expect(() => parseInstances("[1]")).toThrow("JSON object");
    expect(() => parseInstances("{bad")).toThrow();
  });
});
