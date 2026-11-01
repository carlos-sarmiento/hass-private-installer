import { beforeEach, describe, expect, it, vi } from "vitest";

import "./private-installer-panel";
import type { AdoptionResult, HomeAssistant, InstallerState, OperationResult, ProgressEvent } from "./types";

const operationResult: OperationResult = {
  operation_id: "operation-one",
  package_id: "one",
  changed: true,
  installed_version: "v2",
  latest_version: "v2",
  restart_required: false,
  resource_url: "/private_installerfiles/one/signal-card.js",
};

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
      integration_domain: null,
      channel: "release",
      installed_version: "v1",
      latest_version: "v2",
      update_available: true,
      available: true,
      status: "ready",
      restart_required: false,
      can_remove: true,
      configured: false,
      config_entry_count: 0,
      resource_url: "/private_installerfiles/one/signal-card.js",
      release_url: null,
      last_error: null,
      last_checked: "2026-08-22T00:00:00Z",
    },
  ],
  restart_required: false,
};

const adoptResult: AdoptionResult = {
  operation_id: "operation-adopt-one",
  package_id: "one",
  changed: true,
  installed_version: "v2",
  latest_version: "v2",
  restart_required: true,
  resource_url: null,
  operation: "adopt",
  installed_sha: "9f8e7d6c5b4a39281706f5e4d3c2b1a09f8e7d6c",
  payload_sha256: "c81e728d9a4b6f30e5d2c9a8b7f6e5d4c3b2a1908f7e6d5c4b3a2918f7e6d5c4",
  adoption_archive: ".storage/private_installer/adoptions/operation-adopt-one/original",
};

function fakeHass(
  installerState: InstallerState = state,
  responses: Record<string, unknown> = {},
): HomeAssistant {
  return {
    language: "en",
    callWS: vi.fn(async (command: Record<string, unknown>) => {
      if (command.type === "private_installer/state") return installerState;
      return responses[String(command.type)] ??
        (command.type === "private_installer/refresh"
          ? { refreshed: ["one"], failed: [] }
          : operationResult);
    }) as HomeAssistant["callWS"],
    connection: {
      subscribeMessage: vi.fn(async () => () => undefined),
    },
  };
}

async function renderPanel(hass: HomeAssistant = fakeHass()) {
  const panel = document.createElement("private-installer-panel");
  panel.hass = hass;
  document.body.append(panel);
  await settle(panel);
  return panel;
}

async function settle(panel: HTMLElement & { updateComplete: Promise<boolean> }) {
  await panel.updateComplete;
  await new Promise((resolve) => window.setTimeout(resolve, 0));
  await panel.updateComplete;
  await new Promise((resolve) => window.setTimeout(resolve, 0));
  await panel.updateComplete;
}

function button(panel: HTMLElement, label: string): HTMLButtonElement | undefined {
  return [...(panel.shadowRoot?.querySelectorAll("button") ?? [])].find(
    (item) => item.textContent?.trim() === label,
  );
}

function adoptionForm(panel: HTMLElement): HTMLFormElement {
  const form = panel.shadowRoot?.querySelector<HTMLFormElement>('form[aria-label="Adopt integration"]');
  if (!form) throw new Error("Adoption form is not rendered");
  return form;
}

interface AdoptionFields {
  url?: string;
  domain?: string;
  channel?: string;
  path?: string;
  confirm?: boolean;
}

async function fillAdoption(panel: HTMLElement & { updateComplete: Promise<boolean> }, fields: AdoptionFields): Promise<void> {
  const form = adoptionForm(panel);
  const url = form.querySelector<HTMLInputElement>('input[type="url"]')!;
  const domain = form.querySelector<HTMLInputElement>("input[pattern]")!;
  const channel = form.querySelector<HTMLSelectElement>("select")!;
  const path = form.querySelector<HTMLInputElement>('input[placeholder="packages/my-card"]')!;
  const confirm = form.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
  if (fields.url !== undefined) {
    url.value = fields.url;
    url.dispatchEvent(new Event("input"));
  }
  if (fields.domain !== undefined) {
    domain.value = fields.domain;
    domain.dispatchEvent(new Event("input"));
  }
  if (fields.channel !== undefined) {
    channel.value = fields.channel;
    channel.dispatchEvent(new Event("change"));
  }
  if (fields.path !== undefined) {
    path.value = fields.path;
    path.dispatchEvent(new Event("input"));
  }
  if (fields.confirm !== undefined) {
    confirm.checked = fields.confirm;
    confirm.dispatchEvent(new Event("change"));
  }
  await panel.updateComplete;
}

describe("private-installer-panel", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
    vi.restoreAllMocks();
  });

  it("renders native management state, identifiers, resource help, and timestamps", async () => {
    const hass = fakeHass();
    const panel = await renderPanel(hass);
    expect(panel.shadowRoot?.textContent).toContain("Signal Card");
    expect(panel.shadowRoot?.textContent).toContain("https://forge.example");
    expect(panel.shadowRoot?.textContent).toContain("Update available");
    expect(panel.shadowRoot?.textContent).toContain("Package IDone");
    expect(panel.shadowRoot?.textContent).toContain(
      "Frontend resource URL/private_installerfiles/one/signal-card.js",
    );
    expect(panel.shadowRoot?.textContent).toContain("Lovelace YAML mode");
    expect(panel.shadowRoot?.querySelector("time")?.getAttribute("datetime")).toBe(
      "2026-08-22T00:00:00Z",
    );
    expect(hass.connection.subscribeMessage).toHaveBeenCalledTimes(1);
  });

  it("submits the install contract and retains its copyable result", async () => {
    const hass = fakeHass();
    const panel = await renderPanel(hass);
    const input = panel.shadowRoot?.querySelector<HTMLInputElement>('input[type="url"]');
    const form = panel.shadowRoot?.querySelector<HTMLFormElement>("form");
    const type = form?.querySelector<HTMLSelectElement>("select");
    input!.value = "https://forge.example/owner/new-card";
    input!.dispatchEvent(new Event("input"));
    type!.value = "plugin";
    type!.dispatchEvent(new Event("change"));
    form!.dispatchEvent(new SubmitEvent("submit", { cancelable: true }));
    await settle(panel);

    expect(hass.callWS).toHaveBeenCalledWith({
      type: "private_installer/install",
      repository_url: "https://forge.example/owner/new-card",
      repository_path: "",
      package_type: "plugin",
      channel: "release",
    });
    const result = panel.shadowRoot?.querySelector(".install-result");
    expect(result?.textContent).toContain("Package installed");
    expect(result?.textContent).toContain("Package IDone");
    expect(result?.textContent).toContain("Frontend resource URL");
    expect(result?.textContent).toContain("Lovelace YAML mode");
  });

  it("copies package values and announces the outcome", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const panel = await renderPanel();
    panel.shadowRoot?.querySelector<HTMLButtonElement>('button[aria-label="Copy package id"]')?.click();
    await settle(panel);
    expect(writeText).toHaveBeenCalledWith("one");
    expect(panel.shadowRoot?.querySelector('.package-card [role="status"]')?.textContent).toContain(
      "Package ID copied to clipboard",
    );
  });

  it("switches an installed package channel in place", async () => {
    const hass = fakeHass();
    const panel = await renderPanel(hass);
    const channel = panel.shadowRoot?.querySelector<HTMLSelectElement>(
      'select[aria-label="Channel for Signal Card"]',
    );
    channel!.value = "main";
    channel!.dispatchEvent(new Event("change"));
    await panel.updateComplete;
    button(panel, "Change channel")?.click();
    await settle(panel);
    expect(hass.callWS).toHaveBeenCalledWith({
      type: "private_installer/change_channel",
      package_id: "one",
      channel: "main",
    });
  });

  it("keeps update-check feedback beside the package", async () => {
    const panel = await renderPanel();
    button(panel, "Check now")?.click();
    await settle(panel);
    const feedback = panel.shadowRoot?.querySelector('.package-card [role="status"]');
    expect(feedback?.textContent).toContain("Update check completed for 1 package");
    expect(feedback?.querySelector("time")).toBeTruthy();
    expect(panel.shadowRoot?.textContent).toContain("Last checked");
  });

  it("shows unhealthy credential domains and routes to credential management", async () => {
    const unhealthy: InstallerState = {
      ...state,
      domains: [{ ...state.domains[0]!, status: "authentication_error" }],
    };
    const pushState = vi.spyOn(history, "pushState").mockImplementation(() => undefined);
    const panel = await renderPanel(fakeHass(unhealthy));
    expect(panel.shadowRoot?.textContent).toContain("Needs attention");
    button(panel, "Review credential")?.click();
    expect(pushState).toHaveBeenCalledWith(
      null,
      "",
      "/config/integrations/integration/private_installer",
    );
  });

  it("routes restart guidance directly to Home Assistant repairs", async () => {
    const pushState = vi.spyOn(history, "pushState").mockImplementation(() => undefined);
    const panel = await renderPanel(fakeHass({ ...state, restart_required: true }));
    button(panel, "Open repairs")?.click();
    expect(pushState).toHaveBeenCalledWith(null, "", "/config/repairs");
  });

  it("warns about configured instances and confirms permanent removal", async () => {
    const configuredState: InstallerState = {
      ...state,
      packages: [{
        ...state.packages[0]!,
        package_type: "integration",
        integration_domain: "signal_card",
        configured: true,
        config_entry_count: 2,
      }],
    };
    const hass = fakeHass(configuredState);
    const panel = await renderPanel(hass);
    button(panel, "Remove")?.click();
    await panel.updateComplete;
    expect(panel.shadowRoot?.textContent).toContain("2 configured instances still use");
    expect(panel.shadowRoot?.textContent).toContain("Open integration settings");
    button(panel, "I understand, remove permanently")?.click();
    await settle(panel);
    expect(hass.callWS).toHaveBeenCalledWith({
      type: "private_installer/remove",
      package_id: "one",
      confirm: true,
    });
  });

  it("moves focus into the removal dialog, closes on Escape, and restores focus", async () => {
    const panel = await renderPanel();
    const remove = button(panel, "Remove")!;
    remove.focus();
    remove.click();
    await panel.updateComplete;
    expect(panel.shadowRoot?.activeElement?.textContent?.trim()).toBe("Cancel");
    const dialog = panel.shadowRoot?.querySelector<HTMLElement>('[role="dialog"]');
    dialog?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await settle(panel);
    expect(panel.shadowRoot?.querySelector('[role="dialog"]')).toBeNull();
    expect(panel.shadowRoot?.activeElement).toBe(remove);
  });

  it("does not offer self-removal for a protected package", async () => {
    const protectedState: InstallerState = {
      ...state,
      packages: [{ ...state.packages[0]!, can_remove: false }],
    };
    const panel = await renderPanel(fakeHass(protectedState));
    expect(button(panel, "Protected")?.disabled).toBe(true);
    expect(panel.shadowRoot?.querySelector('[role="dialog"]')).toBeNull();
  });

  it("renders the adoption section with permanent-consequence warnings", async () => {
    const panel = await renderPanel();
    const text = panel.shadowRoot?.textContent ?? "";
    expect(text).toContain("Adopt integration");
    expect(text).toContain("archived permanently");
    expect(text).toContain("persistent_directory");
    expect(text).toContain("Config entries and other integrations' storage are unchanged.");
    expect(text).toContain("A Home Assistant restart is required before the adopted integration runs.");
  });

  it("gates adoption on the repository, the typed domain, and confirmation", async () => {
    const panel = await renderPanel();
    const form = adoptionForm(panel);
    const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    expect(submit.disabled).toBe(true);
    await fillAdoption(panel, { url: "https://forge.example/owner/signal-card" });
    expect(submit.disabled).toBe(true);
    await fillAdoption(panel, { domain: "signal_card" });
    expect(submit.disabled).toBe(true);
    await fillAdoption(panel, { confirm: true });
    expect(submit.disabled).toBe(false);
  });

  it("ignores a dispatched submit without confirmation and never calls the WebSocket", async () => {
    const hass = fakeHass();
    const panel = await renderPanel(hass);
    await fillAdoption(panel, {
      url: "https://forge.example/owner/signal-card",
      domain: "signal_card",
    });
    adoptionForm(panel).dispatchEvent(new SubmitEvent("submit", { cancelable: true }));
    await settle(panel);
    const adoptCalls = vi
      .mocked(hass.callWS)
      .mock.calls.filter((call) => call[0]?.type === "private_installer/adopt");
    expect(adoptCalls).toHaveLength(0);
    expect(panel.shadowRoot?.querySelector(".adopt-card .operation-feedback")).toBeNull();
  });

  it("submits the explicit adoption contract with confirmation", async () => {
    const hass = fakeHass();
    const panel = await renderPanel(hass);
    await fillAdoption(panel, {
      url: "https://forge.example/owner/signal-card",
      channel: "main",
      domain: "signal_card",
      confirm: true,
    });
    adoptionForm(panel).dispatchEvent(new SubmitEvent("submit", { cancelable: true }));
    await settle(panel);
    expect(hass.callWS).toHaveBeenCalledWith({
      type: "private_installer/adopt",
      repository_url: "https://forge.example/owner/signal-card",
      package_type: "integration",
      channel: "main",
      repository_path: "",
      expected_domain: "signal_card",
      confirm: true,
    });
  });

  it("retains the adoption identity, archive path, digests, and restart guidance", async () => {
    const hass = fakeHass(state, { "private_installer/adopt": adoptResult });
    const panel = await renderPanel(hass);
    await fillAdoption(panel, {
      url: "https://forge.example/owner/signal-card",
      domain: "signal_card",
      confirm: true,
    });
    adoptionForm(panel).dispatchEvent(new SubmitEvent("submit", { cancelable: true }));
    await settle(panel);
    const result = panel.shadowRoot?.querySelector(".adopt-result");
    expect(result?.textContent).toContain("Integration adopted");
    expect(result?.textContent).toContain("Operation ID");
    expect(result?.textContent).toContain("operation-adopt-one");
    expect(result?.textContent).toContain("Installed version");
    expect(result?.textContent).toContain(".storage/private_installer/adoptions/operation-adopt-one/original");
    expect(result?.textContent).toContain("9f8e7d6c5b4a39281706f5e4d3c2b1a09f8e7d6c");
    expect(result?.textContent).toContain("c81e728d9a4b6f30e5d2c9a8b7f6e5d4c3b2a1908f7e6d5c4b3a2918f7e6d5c4");
    expect(result?.textContent).toContain(
      "Relative to the Home Assistant configuration directory",
    );
    expect(result?.textContent).toContain("Restart Home Assistant to activate the adopted integration.");
    const domain = adoptionForm(panel).querySelector<HTMLInputElement>("input[pattern]")!;
    expect(domain.value).toBe("");
  });

  it("routes adopt progress events beside the adoption form while pending", async () => {
    let progress: ((event: ProgressEvent) => void) | undefined;
    let resolveAdopt: ((result: AdoptionResult) => void) | undefined;
    const adoptInFlight = new Promise<AdoptionResult>((resolve) => {
      resolveAdopt = resolve;
    });
    const hass: HomeAssistant = {
      language: "en",
      callWS: vi.fn(async (command: Record<string, unknown>) => {
        if (command.type === "private_installer/state") return state;
        return command.type === "private_installer/adopt" ? adoptInFlight : operationResult;
      }) as HomeAssistant["callWS"],
      connection: {
        subscribeMessage: vi.fn(async (callback: (event: ProgressEvent) => void) => {
          progress = callback;
          return () => undefined;
        }) as HomeAssistant["connection"]["subscribeMessage"],
      },
    };
    const panel = await renderPanel(hass);
    await fillAdoption(panel, {
      url: "https://forge.example/owner/signal-card",
      domain: "signal_card",
      confirm: true,
    });
    adoptionForm(panel).dispatchEvent(new SubmitEvent("submit", { cancelable: true }));
    await panel.updateComplete;
    progress?.({
      operation_id: "operation-adopt-one",
      package_id: "one",
      operation: "adopt",
      phase: "resolving",
      progress: 40,
      message: "Archiving original tree",
    });
    await panel.updateComplete;
    const feedback = panel.shadowRoot?.querySelector(".adopt-card .operation-feedback");
    expect(feedback?.textContent).toContain("Archiving original tree");
    resolveAdopt?.(adoptResult);
    await settle(panel);
  });
});
