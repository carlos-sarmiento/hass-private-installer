import { beforeEach, describe, expect, it, vi } from "vitest";

import "./private-installer-panel";
import type { HomeAssistant, InstallerState } from "./types";

const state: InstallerState = {
  domains: [
    {
      domain_id: "forgejo",
      provider: "forgejo",
      base_url: "https://forge.example",
      status: "ready",
      installed_count: 1,
    },
  ],
  packages: [
    {
      package_id: "one",
      display_name: "Signal Card",
      provider: "forgejo",
      base_url: "https://forge.example",
      repository_url: "https://forge.example/owner/signal-card",
      repository_path: "",
      package_type: "plugin",
      channel: "release",
      installed_version: "v1",
      latest_version: "v2",
      update_available: true,
      available: true,
      status: "ready",
      restart_required: false,
      resource_url: "/private_installerfiles/one/signal-card.js",
      release_url: null,
      last_error: null,
      last_checked: "2026-08-22T00:00:00Z",
    },
  ],
  restart_required: false,
};

function fakeHass(): HomeAssistant {
  return {
    language: "en",
    callWS: vi.fn(async (command: Record<string, unknown>) =>
      command.type === "private_installer/state" ? state : {},
    ) as HomeAssistant["callWS"],
    connection: {
      subscribeMessage: vi.fn(async () => () => undefined),
    },
  };
}

describe("private-installer-panel", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
  });

  it("renders managed packages and provider domains", async () => {
    const panel = document.createElement("private-installer-panel");
    panel.hass = fakeHass();
    document.body.append(panel);
    await panel.updateComplete;
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    await panel.updateComplete;
    expect(panel.shadowRoot?.textContent).toContain("Signal Card");
    expect(panel.shadowRoot?.textContent).toContain("forge.example");
    expect(panel.shadowRoot?.textContent).toContain("Update ready");
  });

  it("submits the explicit install contract", async () => {
    const hass = fakeHass();
    const panel = document.createElement("private-installer-panel");
    panel.hass = hass;
    document.body.append(panel);
    await panel.updateComplete;
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    await panel.updateComplete;
    const input = panel.shadowRoot?.querySelector<HTMLInputElement>('input[type="url"]');
    const form = panel.shadowRoot?.querySelector<HTMLFormElement>("form");
    expect(input).toBeTruthy();
    input!.value = "https://forge.example/owner/new-card";
    input!.dispatchEvent(new Event("input"));
    form!.dispatchEvent(new SubmitEvent("submit", { cancelable: true }));
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(hass.callWS).toHaveBeenCalledWith(
      expect.objectContaining({
        type: "private_installer/install",
        repository_url: "https://forge.example/owner/new-card",
        package_type: "integration",
        channel: "release",
      }),
    );
  });
});
