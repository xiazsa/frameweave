import assert from "node:assert/strict";
import { test } from "node:test";
import { platformImageCount } from "../src/lib/platform-image-count.ts";

test("saved and plugin subscription models always submit one image", () => {
    for (const name of ["codex-image-v1", "codex-edit-v1"]) {
        for (const prefix of ["", "platform::"]) {
            assert.equal(platformImageCount(prefix + name, "15"), "1");
        }
    }
});

test("local and unrelated models retain their requested counts", () => {
    for (const name of ["platform::flux3-text-v1", "custom::codex-image-v1", undefined]) {
        assert.equal(platformImageCount(name, 4), "4");
    }
});
